"""FastAPI backend: JSON API + static HTML/CSS/JS frontend."""
from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, guardrails, languages, llm
from .answer import SYSTEM_SUMMARY, ModelError, answer_question, clean_history, normalize_text, rewrite_question
from .github import GithubError, fetch_repo_zip, parse_github_url
from .graph import build_graph, to_json
from .index import Index, build_or_load
from .impact import analyze, build_summary_prompt, find_symbols, popular_symbols
from .ingest import IngestError, safe_extract
from .parser import Chunk, parse_repo
from .retrieve import retrieve

app = FastAPI(title="CodeSage")
HEX_ID = re.compile(r"^[0-9a-f]{16}$")
limiters = {name: guardrails.RateLimiter(*cfg) for name, cfg in config.RATE_LIMITS.items()}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


def _rate(bucket: str, request: Request) -> None:
    """Refuse a client that is asking too often."""
    wait = limiters[bucket].hit(request.client.host if request.client else "unknown")
    if wait > 0:
        secs = max(1, math.ceil(wait))
        raise HTTPException(429, f"Too many requests. Try again in {secs} second{'s' if secs != 1 else ''}.",
                            headers={"Retry-After": str(secs)})


@dataclass
class Repo:
    repo_id: str
    root: Path
    files: list[str]
    chunks: list[Chunk]
    graph: object
    skipped: list[str] = field(default_factory=list)
    index: Index | None = None
    names: set[str] | None = None  # function, class and file names, for the off-topic check

    def stats(self) -> dict:
        return {"repo_id": self.repo_id, "files": len(self.files), "chunks": len(self.chunks),
                "languages": languages.breakdown(self.files),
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
    files = sorted(rel for rel in (str(p.relative_to(src)).replace("\\", "/") for p in src.rglob("*") if p.is_file())
                   if languages.supported(rel))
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
async def upload(request: Request, file: UploadFile = File(...)):
    _rate("load", request)
    return _ingest(await file.read(config.MAX_ZIP_BYTES + 1))


class ImportBody(BaseModel):
    url: str


@app.post("/api/import")
def import_github(body: ImportBody, request: Request):
    """Download a public GitHub repo by link and index it like an uploaded zip."""
    _rate("load", request)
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


def _blocked(verdict: guardrails.Verdict, mode: str) -> dict:
    """A refusal shaped like an answer, so the page can show it in place of one."""
    return {"answer": verdict.message, "citations": [], "retrieved": [], "mode": mode, "rewritten": None,
            "blocked": verdict.code, "warnings": []}


@app.post("/api/ask")
def ask(body: AskBody, request: Request):
    question = guardrails.clean_text(body.question)
    if not question:
        raise HTTPException(400, "question is empty")
    if len(question) > MAX_QUESTION_CHARS:
        raise HTTPException(400, f"question is too long (max {MAX_QUESTION_CHARS} characters)")
    if body.mode not in ("baseline", "graph"):
        raise HTTPException(400, "mode must be 'baseline' or 'graph'")
    repo = _load(body.repo_id)
    if not repo.chunks:
        raise HTTPException(400, "this repo has nothing indexed, upload a different zip")
    _rate("ask", request)

    verdict = guardrails.check_question(question)  # 1. a question that tries to change the rules gets no model call at all
    if not verdict.ok:
        return _blocked(verdict, body.mode)
    try:
        llm.require_ready()  # fail fast, before the slow first-time embedding
        with _index_lock:  # concurrent first questions must not embed the repo twice
            if repo.index is None:
                repo.index = build_or_load(repo.root, repo.chunks)
        standalone = rewrite_question(question, clean_history([t.model_dump() for t in body.history]))
        verdict = guardrails.check_question(standalone)  # the rewrite comes from the model, so it is checked too
        if verdict.ok:
            if repo.names is None:
                repo.names = guardrails.names_in(repo.chunks)
            verdict = guardrails.check_topic(standalone, repo.index.topic(standalone), repo.names)
        if not verdict.ok:
            return _blocked(verdict, body.mode)
        retrieved = retrieve(repo.index, repo.graph, standalone, body.mode)
        result = answer_question(standalone, retrieved)
    except ModelError as e:
        raise HTTPException(e.status, str(e))
    except Exception as e:  # surface failures to the UI instead of a bare 500
        raise HTTPException(500, f"unexpected error: {e.__class__.__name__}: {e}")
    result["retrieved"] = [r.to_dict() for r in retrieved]
    result["mode"] = body.mode
    result["rewritten"] = standalone if standalone != question else None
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
def impact(request: Request, repo_id: str, chunk_id: str = Query(..., alias="id", max_length=300), summary: bool = False):
    """What depends on one function: callers (direct and indirect), tests, what it calls, and a risk level."""
    repo = _load(repo_id)
    by_id = {c.id: c for c in repo.chunks}
    target = by_id.get(chunk_id)
    if target is None or target.kind == "module":
        raise HTTPException(404, "unknown function or class")
    result = analyze(repo.graph, by_id, chunk_id)
    if summary:
        _rate("ask", request)
        try:
            llm.require_ready()
            text = llm.generate(build_summary_prompt(result, target.code), system=SYSTEM_SUMMARY, max_tokens=300)
        except ModelError as e:
            raise HTTPException(e.status, str(e))
        result["summary"], result["warnings"] = guardrails.check_reply(normalize_text(text))
    return result


@app.get("/api/repos/{repo_id}/file")
def file_snippet(repo_id: str, path: str, start: int = 1, end: int = 0):
    repo = _load(repo_id)
    if path not in repo.files:
        raise HTTPException(404, "file not in repo")
    text = (repo.root / "src" / path).read_text(encoding="utf-8", errors="replace")
    # the same line numbering the parser used: Python's own, and plain newlines for the other languages
    lines = text.splitlines() if path.endswith(".py") else text.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    start = max(1, start)
    end = min(len(lines), end if end >= start else start + 40)
    return {"path": path, "start": start, "end": end,
            "lines": [{"n": i, "text": lines[i - 1]} for i in range(start, end + 1)]}


@app.get("/api/health")
def health():
    st = llm.ollama_status()
    return {"ok": True, "languages": languages.names(),
            "llm": {"running": st["running"], "ready": st["ready"], "model": st["model"], "message": st["message"]}}


@app.get("/")
def home():
    return FileResponse(config.WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=config.WEB_DIR), name="web")
