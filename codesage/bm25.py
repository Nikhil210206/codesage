"""BM25 keyword scoring over code chunks, used next to embeddings for hybrid search.

Embeddings find chunks that are about the same thing; keywords find chunks that contain the exact name
(``verify_citations``, ``MAX_ZIP_BYTES``). Combining both fixes the misses each one has alone.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

# question words and glue that say nothing about which code is meant
STOP = frozenset("""
a an the of to in on at for and or but with without from by as is are was were be been being do does did
how what which where when why who whom whose can could should would will shall may might must
this that these those it its i you we they them he she there here not no if then than so
get gets got use used uses using
""".split())


def _stem(t: str) -> str:
    """A crude stemmer so 'handled', 'handles' and 'handling' meet in the middle."""
    for suf in ("ing", "ed", "es", "s"):
        if t.endswith(suf) and len(t) - len(suf) >= 3:
            t = t[: -len(suf)]
            break
    if t.endswith("e") and len(t) > 3:
        t = t[:-1]
    return t


def tokenize(text: str) -> list[str]:
    """Words, plus the pieces of snake_case and camelCase names (the whole name is kept too)."""
    out: list[str] = []
    for word in _WORD.findall(text):
        parts = [p.lower() for p in _PART.findall(word.replace("_", " "))]
        pieces = parts if len(parts) > 1 else []
        for tok in ([word.lower()] if pieces else parts) + pieces:
            if len(tok) > 1 and tok not in STOP:
                out.append(_stem(tok))
    return out


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        counts = [Counter(tokenize(d)) for d in docs]
        self.length = [sum(c.values()) for c in counts]
        self.avg = (sum(self.length) / len(docs)) if docs else 0.0
        self.post: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for i, c in enumerate(counts):
            for term, f in c.items():
                self.post[term].append((i, f))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - len(p) + 0.5) / (len(p) + 0.5)) for t, p in self.post.items()}

    def scores(self, query: str) -> dict[int, float]:
        """Score of every document that shares at least one term with the query."""
        out: dict[int, float] = defaultdict(float)
        if not self.avg:
            return out
        for term in set(tokenize(query)):
            for i, f in self.post.get(term, ()):
                norm = f + self.k1 * (1 - self.b + self.b * self.length[i] / self.avg)
                out[i] += self.idf[term] * f * (self.k1 + 1) / norm
        return out
