"""FastAPI backend: JSON API + static HTML/CSS/JS frontend."""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .answer import ModelError, answer_question, clean_history, groq_generate, normalize_text, rewrite_question
from .github import GithubError, fetch_repo_zip, parse_github_url
from .graph import build_graph, to_json
from .index import Index, MissingApiKey, build_or_load
from .impact import analyze, build_summary_prompt, find_symbols, popular_symbols
from .ingest import IngestError, safe_extract
from .parser import Chunk, parse_repo
from .retrieve import retrieve

app = FastAPI(title="CodeSage")
HEX_ID = re.compile(r"^[0-9a-f]{16}$")


@dataclass
class Repo:
    repo_id: str
    root: Path
    files: list[str]
    chunks: list[Chunk]
    graph: object
    skipped: list[str] = field(default_factory=list)
    index: Index | None = None

    def stats(self) -> dict:
        return {"repo_id": self.repo_id, "files": len(self.files), "chunks": len(self.chunks),
                "edges": self.graph.number_of_edges(), "skipped": self.skipped}


_repos: dict[str, Repo] = {}
_index_lock = threading.Lock()
MAX_QUESTION_CHARS = 2000


def _load(repo_id: str) -> Repo:
    if repo_id in _repos:
        return _repos[repo_id]
    if not HEX_ID.match(repo_id):
        raise HTTPException(400, "invalid repo id")
    root = config.CACHE_DIR / repo_id
    src = root / "src"
    if not src.is_dir():
        raise HTTPException(404, "unknown repo, upload it again")
    files = sorted(str(p.relative_to(src)).replace("\\", "/") for p in src.rglob("*.py"))
    chunks, skipped = parse_repo(src, files)
    repo = Repo(repo_id, root, files, chunks, build_graph(chunks), skipped)
    _repos[repo_id] = repo
    return repo


def _ingest(data: bytes) -> dict:
    try:
        res = safe_extract(data)
    except IngestError as e:
        raise HTTPException(400, str(e))
    _repos.pop(res.repo_id, None)
    repo = _load(res.repo_id)
    repo.skipped = res.skipped + repo.skipped
    if not repo.chunks:
        _repos.pop(res.repo_id, None)
        why = "; ".join(repo.skipped[:3]) or "the files are empty"
        raise HTTPException(400, f"Nothing to index: no functions, classes or code found ({why}).")
    return repo.stats()


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    return _ingest(await file.read(config.MAX_ZIP_BYTES + 1))


class ImportBody(BaseModel):
    url: str


@app.post("/api/import")
def import_github(body: ImportBody):
    """Download a public GitHub repo by link and index it like an uploaded zip."""
    try:
        owner, repo, ref = parse_github_url(body.url)
        data = fetch_repo_zip(owner, repo, ref)
    except GithubError as e:
        raise HTTPException(e.status, str(e))
    stats = _ingest(data)
    stats["source"] = f"{owner}/{repo}" + (f"@{ref}" if ref else "")
    return stats


class Turn(BaseModel):
    q: str
    a: str = ""


class AskBody(BaseModel):
    repo_id: str
    question: str
    mode: str = "graph"
    history: list[Turn] = []  # earlier questions and answers, so follow-ups like "who calls it?" work


@app.post("/api/ask")
def ask(body: AskBody):
    if not body.question.strip():
        raise HTTPException(400, "question is empty")
    if len(body.question) > MAX_QUESTION_CHARS:
        raise HTTPException(400, f"question is too long (max {MAX_QUESTION_CHARS} characters)")
    if body.mode not in ("baseline", "graph"):
        raise HTTPException(400, "mode must be 'baseline' or 'graph'")
    repo = _load(body.repo_id)
    if not repo.chunks:
        raise HTTPException(400, "this repo has nothing indexed, upload a different zip")
    if not config.api_key():  # fail fast, before the slow first-time embedding
        raise HTTPException(503, "GROQ_API_KEY is not set. Add it to .env and restart the server.")
    try:
        with _index_lock:  # concurrent first questions must not embed the repo twice
            if repo.index is None:
                repo.index = build_or_load(repo.root, repo.chunks)
        question = rewrite_question(body.question, clean_history([t.model_dump() for t in body.history]))
        retrieved = retrieve(repo.index, repo.graph, question, body.mode)
        result = answer_question(question, retrieved)
    except MissingApiKey as e:
        raise HTTPException(503, str(e))
    except ModelError as e:
        raise HTTPException(e.status, str(e))
    except Exception as e:  # surface API failures to the UI instead of a bare 500
        raise HTTPException(500, f"unexpected error: {e.__class__.__name__}: {e}")
    result["retrieved"] = [r.to_dict() for r in retrieved]
    result["mode"] = body.mode
    result["rewritten"] = question if question != body.question else None
    return result


@app.get("/api/repos/{repo_id}/graph")
def graph(repo_id: str):
    return to_json(_load(repo_id).graph)


def _symbol(c: Chunk) -> dict:
    return {"id": c.id, "name": c.name, "kind": c.kind, "file": c.file, "start": c.start, "end": c.end}


@app.get("/api/repos/{repo_id}/symbols")
def symbols(repo_id: str, q: str = Query("", max_length=100)):
    """Functions and classes whose name matches, for the impact search box. No query: the most-called ones."""
    repo = _load(repo_id)
    found = find_symbols(repo.chunks, q) if q.strip() else popular_symbols(repo.graph, repo.chunks)
    return {"symbols": [_symbol(c) for c in found]}


@app.get("/api/repos/{repo_id}/impact")
def impact(repo_id: str, chunk_id: str = Query(..., alias="id", max_length=300), summary: bool = False):
    """What depends on one function: callers (direct and indirect), tests, what it calls, and a risk level."""
    repo = _load(repo_id)
    by_id = {c.id: c for c in repo.chunks}
    target = by_id.get(chunk_id)
    if target is None or target.kind == "module":
        raise HTTPException(404, "unknown function or class")
    result = analyze(repo.graph, by_id, chunk_id)
    if summary:
        if not config.api_key():
            raise HTTPException(503, "GROQ_API_KEY is not set. Add it to .env and restart the server.")
        try:
            result["summary"] = normalize_text(groq_generate(build_summary_prompt(result, target.code), max_tokens=700)).strip()
        except ModelError as e:
            raise HTTPException(e.status, str(e))
    return result


@app.get("/api/repos/{repo_id}/file")
def file_snippet(repo_id: str, path: str, start: int = 1, end: int = 0):
    repo = _load(repo_id)
    if path not in repo.files:
        raise HTTPException(404, "file not in repo")
    lines = (repo.root / "src" / path).read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, start)
    end = min(len(lines), end if end >= start else start + 40)
    return {"path": path, "start": start, "end": end,
            "lines": [{"n": i, "text": lines[i - 1]} for i in range(start, end + 1)]}


@app.get("/api/health")
def health():
    return {"ok": True, "api_key": bool(config.api_key())}


@app.get("/")
def home():
    return FileResponse(config.WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=config.WEB_DIR), name="web")
