"""Call / import graph over chunks."""
from __future__ import annotations

from collections import defaultdict

import networkx as nx

from .parser import Chunk


def _module_name(file: str) -> str:
    p = file[:-3] if file.endswith(".py") else file
    parts = p.split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def build_graph(chunks: list[Chunk]) -> nx.DiGraph:
    g = nx.DiGraph()
    by_id = {c.id: c for c in chunks}
    for c in chunks:
        g.add_node(c.id, file=c.file, kind=c.kind, name=c.name)

    by_file: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    by_simple: dict[str, list[str]] = defaultdict(list)
    for c in chunks:
        if c.kind == "module":
            continue
        by_file[c.file][c.name].append(c.id)
        by_simple[c.name.split(".")[-1]].append(c.id)

    mod_to_file = {_module_name(c.file): c.file for c in chunks}

    def imported_files(c: Chunk) -> set[str]:
        out: set[str] = set()
        for imp in c.imports:
            imp = imp.lstrip(".")
            for mod, f in mod_to_file.items():
                if mod == imp or mod.endswith("." + imp) or imp.endswith("." + mod.split(".")[-1]) \
                        or imp.startswith(mod + "."):
                    out.add(f)
        return out

    for c in chunks:
        # imports edges: this chunk's file -> module chunks of imported files (module level only)
        if c.kind == "module":
            for f in imported_files(c):
                tgt = f"{f}::<module>"
                if tgt in by_id and tgt != c.id:
                    g.add_edge(c.id, tgt, type="imports")

        imp_files = imported_files(c)
        for call in c.calls:
            simple = call.split(".")[-1]
            target = None
            # 1) same file (method call via self.x / bare name)
            same = by_file[c.file]
            owner = c.name.rsplit(".", 1)[0] + "." if "." in c.name else ""
            for cand in (owner + simple, simple):
                if cand in same and same[cand][0] != c.id:
                    target = same[cand][0]
                    break
            # 2) imported modules
            if target is None:
                for f in imp_files:
                    if simple in by_file[f]:
                        target = by_file[f][simple][0]
                        break
            # 3) globally unique name
            if target is None and len(by_simple.get(simple, [])) == 1:
                cand = by_simple[simple][0]
                if cand != c.id:
                    target = cand
            if target:
                g.add_edge(c.id, target, type="calls")
    return g


def callees(g: nx.DiGraph, node: str) -> list[str]:
    return [t for _, t, d in g.out_edges(node, data=True) if d.get("type") == "calls"]


def callers(g: nx.DiGraph, node: str) -> list[str]:
    return [s for s, _, d in g.in_edges(node, data=True) if d.get("type") == "calls"]


def to_json(g: nx.DiGraph) -> dict:
    return {
        "nodes": [{"id": n, **d} for n, d in g.nodes(data=True)],
        "edges": [{"from": a, "to": b, "type": d.get("type", "calls")} for a, b, d in g.edges(data=True)],
    }
