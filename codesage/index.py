"""Embedding index: Gemini embeddings cached as NumPy, cosine-similarity search."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import numpy as np

from . import config
from .parser import Chunk

EmbedFn = Callable[[list[str], str], np.ndarray]  # (texts, task_type) -> (n, d)


class MissingApiKey(RuntimeError):
    pass


def gemini_embed(texts: list[str], task_type: str) -> np.ndarray:
    key = config.api_key()
    if not key:
        raise MissingApiKey("GEMINI_API_KEY is not set. Add it to .env and restart the server.")
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=key)
    out: list[list[float]] = []
    for i in range(0, len(texts), config.EMBED_BATCH):
        batch = texts[i:i + config.EMBED_BATCH]
        res = client.models.embed_content(
            model=config.EMBED_MODEL,
            contents=batch,
            config=types.EmbedContentConfig(task_type=task_type),
        )
        out.extend(e.values for e in res.embeddings)
    return np.asarray(out, dtype=np.float32)


def chunk_text(c: Chunk) -> str:
    doc = f"\n{c.docstring}" if c.docstring else ""
    return f"# {c.file} :: {c.name} ({c.kind}){doc}\n{c.code}"


def _normalize(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return m / n


class Index:
    def __init__(self, chunks: list[Chunk], emb: np.ndarray, embed_fn: EmbedFn):
        self.chunks = chunks
        self.emb = _normalize(emb.astype(np.float32))
        self.embed_fn = embed_fn
        self.pos = {c.id: i for i, c in enumerate(chunks)}

    def search(self, query: str, k: int) -> list[tuple[Chunk, float]]:
        q = _normalize(self.embed_fn([query], "RETRIEVAL_QUERY"))[0]
        scores = self.emb @ q
        order = np.argsort(-scores)[:k]
        return [(self.chunks[i], float(scores[i])) for i in order]


def build_or_load(repo_dir: Path, chunks: list[Chunk], embed_fn: EmbedFn = gemini_embed) -> Index:
    """Embed chunks (batched) or load the cache for the same zip, so re-uploads cost nothing."""
    emb_path = repo_dir / "emb.npy"
    ids_path = repo_dir / "chunks.json"
    ids = [c.id for c in chunks]
    if emb_path.exists() and ids_path.exists():
        try:
            cached = json.loads(ids_path.read_text(encoding="utf-8"))
            if cached == ids:
                return Index(chunks, np.load(emb_path), embed_fn)
        except (OSError, ValueError):
            pass
    emb = embed_fn([chunk_text(c) for c in chunks], "RETRIEVAL_DOCUMENT")
    repo_dir.mkdir(parents=True, exist_ok=True)
    np.save(emb_path, emb)
    ids_path.write_text(json.dumps(ids), encoding="utf-8")
    return Index(chunks, emb, embed_fn)
