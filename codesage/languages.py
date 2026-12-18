"""Which source languages CodeSage can read, and where to find the grammar for each.

Python is read with the standard library's ``ast``. Everything else is read with tree-sitter, one small
grammar package per language. A grammar that is not installed just turns that language off.
"""
from __future__ import annotations

import importlib
from collections import Counter
from functools import lru_cache

# extension -> (grammar, name shown to people, tag for a markdown code fence)
_EXT: dict[str, tuple[str, str, str]] = {
    ".py": ("python", "Python", "python"),
    ".js": ("js", "JavaScript", "javascript"), ".jsx": ("js", "JavaScript", "javascript"),
    ".mjs": ("js", "JavaScript", "javascript"), ".cjs": ("js", "JavaScript", "javascript"),
    ".ts": ("ts", "TypeScript", "typescript"), ".mts": ("ts", "TypeScript", "typescript"),
    ".cts": ("ts", "TypeScript", "typescript"), ".tsx": ("tsx", "TypeScript", "tsx"),
    ".java": ("java", "Java", "java"),
    ".go": ("go", "Go", "go"),
    ".c": ("c", "C/C++", "c"),
    # a .h file may be C or C++; the C++ grammar reads both. People think of them as one family, so one name.
    ".h": ("cpp", "C/C++", "cpp"),
    ".cpp": ("cpp", "C/C++", "cpp"), ".cc": ("cpp", "C/C++", "cpp"), ".cxx": ("cpp", "C/C++", "cpp"),
    ".hpp": ("cpp", "C/C++", "cpp"), ".hh": ("cpp", "C/C++", "cpp"), ".hxx": ("cpp", "C/C++", "cpp"),
    ".rs": ("rust", "Rust", "rust"),
    ".cs": ("csharp", "C#", "csharp"),
    ".rb": ("ruby", "Ruby", "ruby"),
    ".php": ("php", "PHP", "php"),
}

# grammar -> (python package, function that returns its language)
_GRAMMARS: dict[str, tuple[str, str]] = {
    "js": ("tree_sitter_javascript", "language"),
    "ts": ("tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree_sitter_typescript", "language_tsx"),
    "java": ("tree_sitter_java", "language"),
    "go": ("tree_sitter_go", "language"),
    "c": ("tree_sitter_c", "language"),
    "cpp": ("tree_sitter_cpp", "language"),
    "rust": ("tree_sitter_rust", "language"),
    "csharp": ("tree_sitter_c_sharp", "language"),
    "ruby": ("tree_sitter_ruby", "language"),
    "php": ("tree_sitter_php", "language_php"),
}

# Files that are built or generated, not written by hand: reading them would only add noise.
_NOT_SOURCE = (".min.js", ".min.mjs", ".bundle.js", ".d.ts", ".d.mts", ".d.cts")


def _ext(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    i = name.rfind(".")
    return name[i:] if i > 0 else ""


@lru_cache(maxsize=None)
def _language(grammar: str):
    """The tree-sitter language for a grammar, or None when its package is not installed."""
    try:
        from tree_sitter import Language
        pkg, fn = _GRAMMARS[grammar]
        return Language(getattr(importlib.import_module(pkg), fn)())
    except Exception:  # not installed, or built for a different tree-sitter
        return None


def grammar(path: str) -> str | None:
    """The grammar that reads this file, or None when the file is not source code CodeSage reads."""
    low = path.lower()
    if low.endswith(_NOT_SOURCE):
        return None
    entry = _EXT.get(_ext(path))
    if entry is None:
        return None
    g = entry[0]
    return g if g == "python" or _language(g) is not None else None


def supported(path: str) -> bool:
    return grammar(path) is not None


def label(path: str) -> str:
    entry = _EXT.get(_ext(path))
    return entry[1] if entry else "Other"


def fence(path: str) -> str:
    """The tag that goes after the three backticks of a code block for this file."""
    entry = _EXT.get(_ext(path))
    return entry[2] if entry else ""


def parser_for(grammar_key: str):
    """A new tree-sitter parser (they are not shared between threads)."""
    from tree_sitter import Parser
    lang = _language(grammar_key)
    if lang is None:
        raise ValueError(f"no grammar installed for {grammar_key}")
    return Parser(lang)


def extensions() -> list[str]:
    """Every file extension that can be read right now, longest names last."""
    return sorted(e for e in _EXT if grammar("x" + e) is not None)


def names() -> list[str]:
    """The languages that can be read right now, in a stable order."""
    seen: list[str] = []
    for e in _EXT:
        if grammar("x" + e) is not None and _EXT[e][1] not in seen:
            seen.append(_EXT[e][1])
    return seen


def breakdown(files: list[str]) -> dict[str, int]:
    """How many files there are in each language, most common first."""
    return dict(Counter(label(f) for f in files).most_common())
