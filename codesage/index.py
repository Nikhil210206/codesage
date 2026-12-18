"""Embedding index: local sentence-transformers embeddings cached as NumPy, cosine search."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np

from . import config
from .parser import Chunk

EmbedFn = Callable[[list[str], str], np.ndarray]  # (texts, kind) -> (n, d); kind = "document" | "query"


class MissingApiKey(RuntimeError):
    """Raised when the Groq key needed for answer generation is missing."""


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(config.EMBED_MODEL)


def local_embed(texts: list[str], kind: str = "document") -> np.ndarray:
    """Embed on this machine; no API key and no network after the first model download."""
    vecs = _model().encode(texts, batch_size=config.EMBED_BATCH, show_progress_bar=False,
                           convert_to_numpy=True, normalize_embeddings=True)
    return np.asarray(vecs, dtype=np.float32)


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
        q = _normalize(self.embed_fn([query], "query"))[0]
        scores = self.emb @ q
        order = np.argsort(-scores)[:k]
        return [(self.chunks[i], float(scores[i])) for i in order]


def build_or_load(repo_dir: Path, chunks: list[Chunk], embed_fn: EmbedFn = local_embed) -> Index:
    """Embed chunks or load the cache for the same zip + model, so re-uploads are instant."""
    emb_path = repo_dir / "emb.npy"
    meta_path = repo_dir / "chunks.json"
    meta = {"model": config.EMBED_MODEL, "ids": [c.id for c in chunks]}
    if emb_path.exists() and meta_path.exists():
        try:
            if json.loads(meta_path.read_text(encoding="utf-8")) == meta:
                return Index(chunks, np.load(emb_path), embed_fn)
        except (OSError, ValueError):
            pass
    emb = embed_fn([chunk_text(c) for c in chunks], "document")
    repo_dir.mkdir(parents=True, exist_ok=True)
    np.save(emb_path, emb)
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return Index(chunks, emb, embed_fn)
