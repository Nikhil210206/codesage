"""Impact analysis: what depends on a function. Pure graph work, so it is instant and needs no model."""
from __future__ import annotations

import re
from collections import deque

import networkx as nx

from . import languages
from .graph import callees
from .parser import Chunk

TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/"                        # a test folder
    r"|(^|/)test_[^/]*\.py$|_tests?\.(py|go|rs|c|cc|cpp|rb|php)$|(^|/)conftest\.py$"
    r"|\.(test|spec)\.[jt]sx?$"                                    # app.test.js, app.spec.ts
    r"|(^|/)[^/]*(Tests?|Spec)\.(java|cs|php|kt)$|_spec\.rb$"      # FooTest.java, FooTests.cs, foo_spec.rb
)


def is_test_file(path: str) -> bool:
    return bool(TEST_PATH.search(path))


def find_symbols(chunks: list[Chunk], query: str, limit: int = 10) -> list[Chunk]:
    """Functions, methods and classes whose name matches, best matches first."""
    q = query.strip().lower()
    if not q:
        return []
    found: list[tuple[int, int, str, Chunk]] = []
    for c in chunks:
        if c.kind == "module":
            continue
        name = c.name.lower()
        simple = name.rsplit(".", 1)[-1]
        if q in (c.id.lower(), name, simple):
            rank = 0
        elif simple.startswith(q) or name.startswith(q):
            rank = 1
        elif q in name:
            rank = 2
        else:
            continue
        found.append((rank, len(name), c.id, c))
    found.sort(key=lambda t: t[:3])
    return [t[3] for t in found[:limit]]


def popular_symbols(graph: nx.DiGraph, chunks: list[Chunk], limit: int = 5) -> list[Chunk]:
    """The functions the most other code calls: the interesting ones to check first. Tests are left out."""
    def fan_in(c: Chunk) -> int:
        return sum(1 for _, _, d in graph.in_edges(c.id, data=True) if d.get("type") == "calls")
    pool = [c for c in chunks if c.kind != "module" and not is_test_file(c.file) and c.id in graph]
    pool.sort(key=lambda c: (-fan_in(c), c.id))
    return [c for c in pool[:limit] if fan_in(c) > 0]


def _brief(c: Chunk) -> dict:
    return {"id": c.id, "name": c.name, "kind": c.kind, "file": c.file, "start": c.start, "end": c.end}


def risk_level(production: int, files: int) -> str:
    if production == 0 or (production <= 2 and files <= 1):
        return "low"
    if production <= 8 and files <= 3:
        return "medium"
    return "high"


def analyze(graph: nx.DiGraph, by_id: dict[str, Chunk], node: str, max_depth: int = 4, cap: int = 150) -> dict:
    """Everything that calls ``node``, directly or through other functions, plus what it calls itself."""
    if node not in graph:
        raise KeyError(node)
    depth, via = {node: 0}, {}
    queue, truncated = deque([node]), False
    while queue:
        cur = queue.popleft()
        if depth[cur] >= max_depth:
            continue
        for src, _, data in graph.in_edges(cur, data=True):
            if data.get("type") != "calls" or src in depth:
                continue
            if len(depth) - 1 >= cap:
                truncated = True
                continue
            depth[src], via[src] = depth[cur] + 1, cur
            queue.append(src)

    callers = []
    for nid, d in depth.items():
        if nid == node or nid not in by_id:
            continue
        c = by_id[nid]
        callers.append({**_brief(c), "depth": d, "via": by_id[via[nid]].name if d > 1 else None,
                        "is_test": is_test_file(c.file)})
    callers.sort(key=lambda a: (a["is_test"], a["depth"], a["file"], a["start"]))

    production = [a for a in callers if not a["is_test"]]
    tests = [a for a in callers if a["is_test"]]
    files = {a["file"] for a in production}
    level = risk_level(len(production), len(files))
    direct = sum(1 for a in production if a["depth"] == 1)
    if not production:
        reason = "Nothing else in this repo calls it. It may be an entry point, or unused."
    else:
        reason = (f"{len(production)} place{'s' if len(production) != 1 else ''} in "
                  f"{len(files)} file{'s' if len(files) != 1 else ''} depend on it, {direct} directly.")

    return {
        "target": _brief(by_id[node]),
        "risk": {"level": level, "reason": reason},
        "stats": {"direct": direct, "total": len(production), "files": len(files),
                  "tests": len(tests), "max_depth": max_depth, "truncated": truncated},
        "callers": callers,
        "depends_on": [_brief(by_id[t]) for t in callees(graph, node) if t in by_id],
    }


def build_summary_prompt(impact: dict, code: str) -> str:
    """The facts for the risk summary. The rules are in answer.SYSTEM_SUMMARY; the code is hidden from nothing but secrets."""
    from .guardrails import sanitize_code

    t = impact["target"]
    prod = [a for a in impact["callers"] if not a["is_test"]][:15]
    tests = [a for a in impact["callers"] if a["is_test"]][:6]
    lines = "\n".join(f"- `{a['name']}` in {a['file']} ({'calls it directly' if a['depth'] == 1 else 'indirect, through ' + str(a['via'])})"
                      for a in prod) or "- none"
    covered = ", ".join(f"`{a['name']}`" for a in tests) if tests else "no tests call it"
    safe_code = sanitize_code(code)[0][:2500]
    return (
        f"## Function\n`{t['name']}` in {t['file']} (lines {t['start']}-{t['end']})\n```{languages.fence(t['file'])}\n{safe_code}\n```\n\n"
        f"## Code that depends on it ({impact['stats']['total']} total)\n{lines}\n\n"
        f"## Tests\n{covered}\n\n## Risk summary"
    )
