"""Chunking of source code into function / method / class / module chunks.

Python is read with ``ast``; every other language goes through ``treesitter_parser``."""
from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import config, languages


@dataclass
class Chunk:
    id: str                 # "path/to/file.py::Qual.name"
    kind: str               # function | method | class | module
    file: str
    name: str
    start: int
    end: int
    code: str
    docstring: str = ""
    calls: list[str] = field(default_factory=list)    # simple names / dotted names called
    imports: list[str] = field(default_factory=list)  # module names imported (file-level)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Chunk":
        return Chunk(**d)


def _call_name(node: ast.Call) -> str | None:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        parts = [f.attr]
        cur = f.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def _calls_in(node: ast.AST) -> list[str]:
    seen: list[str] = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            name = _call_name(n)
            if name and name not in seen:
                seen.append(name)
    return seen


def _file_imports(tree: ast.Module) -> list[str]:
    mods: list[str] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = "." * (n.level or 0) + (n.module or "")
            if base:
                mods.append(base)
            for a in n.names:
                if n.module is None or n.level:
                    mods.append(base + a.name if base.endswith(".") else f"{base}.{a.name}")
    return sorted(set(mods))


MAX_LINE_CHARS = 3000  # a source file with a line this long is minified or generated, not written by hand


def _clip(code: str) -> str:
    return code if len(code) <= config.MAX_CHUNK_CHARS else code[: config.MAX_CHUNK_CHARS] + "\n# ...truncated"


def parse_source(rel_path: str, source: str) -> list[Chunk]:
    """Parse one file in any supported language. Raises SyntaxError when it cannot be read."""
    if languages.grammar(rel_path) not in (None, "python"):
        from . import treesitter_parser  # imported here: it needs Chunk from this module
        return unique_ids(treesitter_parser.parse_source(rel_path, source))
    return _parse_python(rel_path, source)


def unique_ids(chunks: list[Chunk]) -> list[Chunk]:
    """A name can be defined twice (overloads, property setters, redefinitions). Keep ids unique."""
    seen: dict[str, int] = {}
    for c in chunks:
        n = seen.get(c.id, 0) + 1
        seen[c.id] = n
        if n > 1:
            c.id = f"{c.id}#{n}"
    return chunks


def _parse_python(rel_path: str, source: str) -> list[Chunk]:
    tree = ast.parse(source)
    lines = source.splitlines()
    imports = _file_imports(tree)
    chunks: list[Chunk] = []

    def seg(node) -> tuple[int, int, str]:
        start = node.lineno
        if getattr(node, "decorator_list", None):
            start = min(d.lineno for d in node.decorator_list)
        end = node.end_lineno or node.lineno
        return start, end, "\n".join(lines[start - 1:end])

    def visit(body, prefix: str, in_class: bool):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f"{prefix}{node.name}"
                s, e, code = seg(node)
                chunks.append(Chunk(
                    id=f"{rel_path}::{qual}",
                    kind="method" if in_class else "function",
                    file=rel_path, name=qual, start=s, end=e, code=_clip(code),
                    docstring=ast.get_docstring(node) or "",
                    calls=_calls_in(node), imports=imports,
                ))
            elif isinstance(node, ast.ClassDef):
                qual = f"{prefix}{node.name}"
                s, e, code = seg(node)
                # class chunk = header + docstring + attribute lines, not method bodies
                header_end = node.body[0].lineno - 1 if node.body else e
                header = "\n".join(lines[s - 1:max(header_end, s)])
                chunks.append(Chunk(
                    id=f"{rel_path}::{qual}", kind="class", file=rel_path, name=qual,
                    start=s, end=e, code=_clip(header or code),
                    docstring=ast.get_docstring(node) or "",
                    calls=[], imports=imports,
                ))
                visit(node.body, qual + ".", True)

    visit(tree.body, "", False)

    # module-level chunk: statements that are not defs/classes (imports, constants, scripts)
    top = [n for n in tree.body if not isinstance(
        n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    if top:
        code = "\n".join(lines[top[0].lineno - 1:(top[-1].end_lineno or top[-1].lineno)])
        if code.strip():
            chunks.append(Chunk(
                id=f"{rel_path}::<module>", kind="module", file=rel_path, name="<module>",
                start=top[0].lineno, end=top[-1].end_lineno or top[-1].lineno,
                code=_clip(code), docstring=ast.get_docstring(tree) or "",
                calls=[c for n in top for c in _calls_in(n)], imports=imports,
            ))
    return unique_ids(chunks)


def parse_repo(src_dir: str | Path, files: list[str]) -> tuple[list[Chunk], list[str]]:
    """Parse every file; return (chunks, skipped-with-reason)."""
    src = Path(src_dir)
    chunks: list[Chunk] = []
    skipped: list[str] = []
    for rel in files:
        try:
            text = (src / rel).read_text(encoding="utf-8", errors="replace")
            if not rel.endswith(".py") and max(map(len, text.split("\n")), default=0) > MAX_LINE_CHARS:
                skipped.append(f"{rel} (minified or generated)")
                continue
            chunks.extend(parse_source(rel, text))
        except SyntaxError as e:
            where = f" line {e.lineno}" if e.lineno else ""
            skipped.append(f"{rel} (syntax error{where})")
        except RecursionError:
            skipped.append(f"{rel} (too deeply nested to parse)")
        except (OSError, ValueError, MemoryError) as e:
            skipped.append(f"{rel} (unreadable: {e.__class__.__name__})")
    return chunks, skipped
