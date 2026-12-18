"""Retrieval: baseline top-k, or graph-expanded top-k with callers/callees."""
from __future__ import annotations

from dataclasses import dataclass

import networkx as nx

from . import config
from .graph import callees, callers
from .index import Index
from .parser import Chunk


@dataclass
class Retrieved:
    chunk: Chunk
    score: float
    reason: str          # seed | caller | callee
    via: str | None = None  # seed chunk id that pulled this one in

    def to_dict(self) -> dict:
        c = self.chunk
        return {"id": c.id, "file": c.file, "name": c.name, "kind": c.kind,
                "start": c.start, "end": c.end, "score": round(self.score, 4),
                "reason": self.reason, "via": self.via}


def retrieve(index: Index, graph: nx.DiGraph, question: str, mode: str = "graph",
             top_k: int = config.TOP_K, cap: int = config.EXPANSION_CAP) -> list[Retrieved]:
    seeds = index.search(question, top_k)
    results = [Retrieved(c, s, "seed") for c, s in seeds]
    if mode != "graph":
        return results

    taken = {r.chunk.id for r in results}
    extra: list[Retrieved] = []
    by_id = {c.id: c for c in index.chunks}
    for chunk, score in seeds:  # seeds are already ordered best-first
        for reason, ids in (("callee", callees(graph, chunk.id)), ("caller", callers(graph, chunk.id))):
            for nid in ids:
                if nid in taken or nid not in by_id:
                    continue
                taken.add(nid)
                extra.append(Retrieved(by_id[nid], score * 0.9, reason, via=chunk.id))
    extra.sort(key=lambda r: -r.score)
    return results + extra[: max(0, cap - len(results))]
