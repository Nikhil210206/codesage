"""Chunk source files in every language except Python, using tree-sitter.

The result has the same shape as the Python parser's (function / method / class / module chunks with
the names they call and the modules they import), so retrieval, the graph, citations and impact analysis
work on any language without knowing which one it is.
"""
from __future__ import annotations

import re

from . import config, languages
from .parser import Chunk

JS_LIKE = {"js", "ts", "tsx"}

# Node types that are a function with a body, and node types that hold members (classes and their kin).
FUNCTIONS = {
    "js": {"function_declaration", "generator_function_declaration", "method_definition"},
    "java": {"method_declaration", "constructor_declaration"},
    "go": {"function_declaration", "method_declaration"},
    "c": {"function_definition"},
    "cpp": {"function_definition"},
    "rust": {"function_item"},
    "csharp": {"method_declaration", "constructor_declaration", "destructor_declaration",
               "local_function_statement", "operator_declaration"},
    "ruby": {"method", "singleton_method"},
    "php": {"function_definition", "method_declaration"},
}
FUNCTIONS["ts"] = FUNCTIONS["tsx"] = FUNCTIONS["js"]

CLASSES = {
    "js": {"class_declaration"},
    "ts": {"class_declaration", "abstract_class_declaration", "interface_declaration", "enum_declaration"},
    "java": {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration",
             "annotation_type_declaration"},
    "go": {"type_spec"},
    "c": {"struct_specifier", "union_specifier", "enum_specifier"},
    "cpp": {"class_specifier", "struct_specifier", "union_specifier", "enum_specifier"},
    "rust": {"struct_item", "enum_item", "trait_item", "impl_item", "union_item"},
    "csharp": {"class_declaration", "interface_declaration", "struct_declaration", "enum_declaration",
               "record_declaration", "record_struct_declaration"},
    "ruby": {"class", "module"},
    "php": {"class_declaration", "interface_declaration", "trait_declaration", "enum_declaration"},
}
CLASSES["tsx"] = CLASSES["ts"]

CALLS = {
    "js": {"call_expression", "new_expression", "jsx_self_closing_element", "jsx_opening_element"},
    "java": {"method_invocation", "object_creation_expression"},
    "go": {"call_expression"},
    "c": {"call_expression"},
    "cpp": {"call_expression"},
    "rust": {"call_expression"},
    "csharp": {"invocation_expression", "object_creation_expression"},
    "ruby": {"call"},
    "php": {"function_call_expression", "member_call_expression", "scoped_call_expression",
            "object_creation_expression"},
}
CALLS["ts"] = CALLS["tsx"] = CALLS["js"]

FUNCTION_VALUES = {"arrow_function", "function_expression", "function", "generator_function"}

# Wrappers that belong to the thing they wrap: `export class X`, `const f = () => {}`, `template<...> void f()`.
WRAPPERS = {"export_statement", "lexical_declaration", "variable_declaration", "template_declaration"}

IDENT = {"identifier", "type_identifier", "property_identifier", "field_identifier", "name", "constant",
         "namespace_identifier", "private_property_identifier", "this", "self", "super", "variable_name",
         "shorthand_property_identifier"}
MEMBER_NAME = ("property", "field", "name", "attribute")
MEMBER_OWNER = ("object", "operand", "argument", "value", "expression", "path", "scope", "receiver")

IMPORT_EXT = re.compile(r"\.(?:jsx?|tsx?|mjs|cjs|mts|cts|h|hpp|hh|hxx|c|cc|cpp|cxx|rb|php)$")
LICENSE = re.compile(r"copyright|licen[sc]e|all rights reserved", re.I)


def _text(node, data: bytes) -> str:
    return data[node.start_byte:node.end_byte].decode("utf-8", "replace")


def _clip(code: str) -> str:
    return code if len(code) <= config.MAX_CHUNK_CHARS else code[: config.MAX_CHUNK_CHARS] + "\n// ...truncated"


# ---------- names ----------
def _simple(node, data: bytes) -> str:
    """The plain name an expression stands for, or '' when it is something more complex than a name."""
    if node is None:
        return ""
    if node.type in IDENT:
        return _text(node, data).lstrip("$")
    if node.type in ("generic_type", "generic_name", "template_type", "template_function", "generic_function"):
        inner = node.child_by_field_name("name") or node.child_by_field_name("function")
        if inner is not None:
            return _simple(inner, data)
        return next((_simple(c, data) for c in node.named_children if c.type in IDENT), "")
    if node.type in ("qualified_name", "scoped_identifier", "qualified_identifier", "scoped_type_identifier",
                     "member_expression", "member_access_expression"):
        return _simple(node.child_by_field_name("name") or node.child_by_field_name("property"), data)
    return ""


def _declarator_name(node, data: bytes) -> str:
    """The name of a C or C++ function: it is buried inside the (pointer / reference / function) declarator."""
    cur = node.child_by_field_name("declarator")
    while cur is not None:
        if cur.type in ("identifier", "field_identifier", "qualified_identifier", "destructor_name",
                        "operator_name", "type_identifier", "namespace_identifier"):
            parts = _text(cur, data).replace("::", ".").split(".")
            return ".".join(parts[-2:])
        nxt = cur.child_by_field_name("declarator")
        if nxt is None and cur.named_children:
            nxt = cur.named_children[0]  # parenthesised declarator
        cur = nxt
    return ""


def _first_type(node, data: bytes) -> str:
    """The first type name inside a node, e.g. `Server` in `(s *Server)` or `Foo` in `Foo<T>`."""
    stack = [node]
    while stack:
        n = stack.pop()
        if n.type == "type_identifier":
            return _text(n, data)
        stack.extend(reversed(n.named_children))
    return ""


def _name(node, data: bytes, grammar: str) -> str:
    t = node.type
    if grammar in ("c", "cpp") and t == "function_definition":
        return _declarator_name(node, data)
    if grammar == "go" and t == "method_declaration":
        recv = node.child_by_field_name("receiver")
        nm = node.child_by_field_name("name")
        if nm is None:
            return ""
        owner = _first_type(recv, data) if recv is not None else ""
        return f"{owner}.{_text(nm, data)}" if owner else _text(nm, data)
    if t == "impl_item":
        return _first_type(node.child_by_field_name("type") or node, data)
    nm = node.child_by_field_name("name")
    return _text(nm, data).replace("::", ".").strip() if nm is not None else ""


# ---------- calls and imports ----------
def _callee(node, data: bytes, grammar: str) -> str:
    """The name a call expression calls, as `name` or `owner.name`, or '' when it cannot be told."""
    t = node.type
    if t in ("new_expression", "object_creation_expression"):
        target = node.child_by_field_name("constructor") or node.child_by_field_name("type")
        if target is None:  # PHP: the class is the first name child
            target = next((c for c in node.named_children if c.type in ("name", "qualified_name")), None)
        return _simple(target, data)
    if t in ("jsx_self_closing_element", "jsx_opening_element"):
        name = _simple(node.child_by_field_name("name"), data)
        return name if name[:1].isupper() else ""  # <Button /> is a call to Button; <div /> is not
    name_node = node.child_by_field_name("name") or node.child_by_field_name("method")
    owner_node = next((node.child_by_field_name(f) for f in ("object", "scope", "receiver")
                       if node.child_by_field_name(f) is not None), None)
    if name_node is None:
        fn = node.child_by_field_name("function")
        while fn is not None and fn.type in ("generic_function", "template_function"):
            fn = fn.child_by_field_name("function") or fn.child_by_field_name("name")
        if fn is None:
            return ""
        if fn.type in IDENT or fn.type in ("qualified_name", "generic_name"):
            return _simple(fn, data)
        name_node = next((fn.child_by_field_name(f) for f in MEMBER_NAME if fn.child_by_field_name(f) is not None), None)
        owner_node = next((fn.child_by_field_name(f) for f in MEMBER_OWNER if fn.child_by_field_name(f) is not None), None)
    name = _simple(name_node, data)
    if not name:
        return ""
    owner = _simple(owner_node, data) if owner_node is not None else ""
    return f"{owner}.{name}" if owner else name


def _calls_in(node, data: bytes, grammar: str) -> list[str]:
    kinds = CALLS[grammar]
    seen: list[str] = []
    stack = [node]
    while stack:
        n = stack.pop()
        name = ""
        if n.type in kinds:
            name = _callee(n, data, grammar)
        elif grammar == "ruby" and n.type == "identifier" and n.parent is not None and n.parent.type == "body_statement":
            name = _text(n, data)  # a bare `step` in Ruby is a call
        if name and name not in seen:
            seen.append(name)
        stack.extend(reversed(n.children))
    return seen


def _clean_import(raw: str, grammar: str) -> str:
    """Turn what a file imports into dotted module names the graph can match against file paths."""
    s = raw.strip().strip("\"'`<> ").replace("\\", ".")
    if not s:
        return ""
    path_like = "/" in s or s.startswith(".")
    # `./util.js` and `#include "util.h"` name a file; in Java, C# and Rust the last dot is just a package separator
    s = IMPORT_EXT.sub("", s) if path_like or grammar in ("c", "cpp", "js", "ts", "tsx", "ruby", "php") else s
    s = s.replace("::", ".")
    s = re.sub(r"^(?:\.{1,2}/)+", "", s) if "/" in s else s.lstrip(".")
    s = s.replace("/", ".").strip(".@ ")
    s = re.sub(r"^(?:crate|self|super)\.", "", s)
    return s


def _file_imports(root, data: bytes, grammar: str) -> list[str]:
    out: list[str] = []

    def add(raw: str) -> None:
        mod = _clean_import(raw, grammar)
        if mod and mod not in out:
            out.append(mod)

    stack = [root]
    while stack:
        n = stack.pop()
        t = n.type
        if grammar in JS_LIKE:
            if t in ("import_statement", "export_statement") and n.child_by_field_name("source") is not None:
                add(_text(n.child_by_field_name("source"), data))
            elif t == "call_expression":
                fn, args = n.child_by_field_name("function"), n.child_by_field_name("arguments")
                if fn is not None and fn.type in ("identifier", "import") and _text(fn, data) in ("require", "import") \
                        and args is not None and args.named_children and args.named_children[0].type == "string":
                    add(_text(args.named_children[0], data))
        elif grammar == "java" and t == "import_declaration":
            m = re.search(r"import\s+(?:static\s+)?([\w.]+)", _text(n, data))
            if m:
                add(m.group(1))
        elif grammar == "go" and t == "import_spec":
            if n.child_by_field_name("path") is not None:
                add(_text(n.child_by_field_name("path"), data))
        elif grammar in ("c", "cpp") and t == "preproc_include":
            if n.child_by_field_name("path") is not None:
                add(_text(n.child_by_field_name("path"), data))
        elif grammar == "rust":
            if t == "use_declaration" and n.child_by_field_name("argument") is not None:
                arg = _text(n.child_by_field_name("argument"), data)
                if "::{" in arg:
                    base, rest = arg.split("::{", 1)
                    add(base)
                    for item in rest.rstrip("}").split(","):
                        item = item.strip()
                        if item and "{" not in item:
                            add(f"{base}::{item}")
                else:
                    add(arg)
            elif t == "mod_item" and n.child_by_field_name("body") is None and n.child_by_field_name("name") is not None:
                add(_text(n.child_by_field_name("name"), data))  # `mod foo;` loads foo.rs
        elif grammar == "csharp" and t == "using_directive":
            m = re.search(r"using\s+(?:static\s+)?(?:\w+\s*=\s*)?([\w.]+)", _text(n, data))
            if m:
                add(m.group(1))
        elif grammar == "ruby" and t == "call":
            meth = n.child_by_field_name("method")
            args = n.child_by_field_name("arguments")
            if meth is not None and _text(meth, data) in ("require", "require_relative", "load", "autoload") \
                    and args is not None and args.named_children and args.named_children[0].type == "string":
                add(_text(args.named_children[0], data))
        elif grammar == "php":
            if t == "namespace_use_clause":
                q = next((c for c in n.named_children if c.type in ("qualified_name", "name")), None)
                if q is not None:
                    add(_text(q, data))
            elif t in ("include_expression", "include_once_expression", "require_expression", "require_once_expression"):
                s = next((c for c in n.named_children if "string" in c.type), None)
                if s is not None:
                    add(_text(s, data))
        stack.extend(n.children)
    return out


# ---------- comments (the nearest thing these languages have to a docstring) ----------
def _clean_comment(text: str) -> str:
    lines = []
    for line in text.split("\n"):
        s = line.strip()
        s = re.sub(r"^(?:/\*+!?|\*+/|\*+|//+[/!]?|#+|--|<!--)\s?", "", s)
        s = re.sub(r"\s*(?:\*+/|-->)\s*$", "", s)
        lines.append(s.strip())
    return "\n".join(x for x in lines if x).strip()[:600]


def _leading(span, data: bytes) -> tuple[str, int]:
    """The comment right above a node, and the row it starts on (attributes and decorators count as part of the node)."""
    start = span.start_point[0]
    texts: list[str] = []
    prev = span.prev_sibling
    while prev is not None and prev.end_point[0] >= start - 1:
        if "comment" in prev.type:
            texts.insert(0, _text(prev, data))
        elif prev.type not in ("attribute_item", "attribute", "attribute_list", "decorator", "annotation",
                               "marker_annotation"):
            break
        start = min(start, prev.start_point[0])
        prev = prev.prev_sibling
    doc = _clean_comment("\n".join(texts))
    return ("" if LICENSE.search(doc[:200]) else doc), start


def _span(node):
    """The whole declaration for a node: `export class X {}` rather than just `class X {}`."""
    cur = node
    while cur.parent is not None:
        p = cur.parent
        if p.type in ("lexical_declaration", "variable_declaration"):
            if sum(1 for c in p.named_children if c.type == "variable_declarator") > 1:
                break
        elif p.type == "type_declaration":
            if sum(1 for c in p.named_children if c.type == "type_spec") > 1:
                break
        elif p.type not in WRAPPERS:
            break
        cur = p
    return cur


def _top_level(root):
    """The statements at the top of a file, looking inside namespaces and modules."""
    for child in root.children:
        if child.type in ("namespace_definition", "namespace_declaration", "mod_item"):
            body = child.child_by_field_name("body")
            if body is not None:
                yield from _top_level(body)
                continue
        yield child


# ---------- the parser ----------
def _function_of(node, grammar: str):
    """If this node is a function, return (name node, the node holding its calls); otherwise None."""
    t = node.type
    if t in FUNCTIONS[grammar]:
        if grammar != "ruby" and node.child_by_field_name("body") is None:
            return None  # a declaration without a body: interface and abstract members stay part of their class
        return node, node
    if grammar in JS_LIKE:
        if t == "variable_declarator":
            value = node.child_by_field_name("value")
            if value is not None and value.type in FUNCTION_VALUES and node.child_by_field_name("name") is not None \
                    and node.child_by_field_name("name").type == "identifier":
                return node, value
        elif t in ("pair", "field_definition", "public_field_definition"):
            value = node.child_by_field_name("value")
            key = node.child_by_field_name("key") or node.child_by_field_name("property") or node.child_by_field_name("name")
            if value is not None and value.type in FUNCTION_VALUES and key is not None \
                    and key.type in ("property_identifier", "identifier", "private_property_identifier"):
                return node, value
    return None


def _function_name(node, data: bytes, grammar: str) -> str:
    if node.type in ("pair", "field_definition", "public_field_definition"):
        key = node.child_by_field_name("key") or node.child_by_field_name("property") or node.child_by_field_name("name")
        return _text(key, data) if key is not None else ""
    return _name(node, data, grammar)


def _is_class(node, grammar: str) -> bool:
    if node.type not in CLASSES[grammar]:
        return False
    if grammar == "go":
        kind = node.child_by_field_name("type")
        return kind is not None and kind.type in ("struct_type", "interface_type")
    if grammar in ("c", "cpp"):  # `struct P *p` only mentions a type; `struct P { ... }` defines it
        return node.child_by_field_name("body") is not None and node.child_by_field_name("name") is not None
    return True


def parse_source(rel_path: str, source: str) -> list[Chunk]:
    """Chunk one non-Python source file. Raises SyntaxError when nothing usable can be read from it."""
    grammar = languages.grammar(rel_path)
    if grammar is None or grammar == "python":
        raise ValueError(f"not a tree-sitter language: {rel_path}")
    text = source.replace("\r\n", "\n").lstrip("﻿")
    data = text.encode("utf-8")
    lines = text.split("\n")
    tree = languages.parser_for(grammar).parse(data)
    root = tree.root_node
    imports = _file_imports(root, data, grammar)

    chunks: list[Chunk] = []
    containers: list[dict] = []
    spans: set[tuple[int, int]] = set()      # byte ranges of everything that became a chunk

    def rows(start_row: int, end_row: int) -> str:
        return "\n".join(lines[start_row:end_row + 1])

    stack = [(root, "", None)]  # (node, name prefix, the class it sits in)
    while stack:
        node, prefix, owner = stack.pop()
        for child in reversed(node.children):
            if not child.is_named or child.child_count == 0 and child.type not in FUNCTIONS[grammar]:
                continue
            fn = _function_of(child, grammar)
            if fn is not None:
                name = _function_name(child, data, grammar)
                if name:
                    span = _span(child)
                    doc, start_row = _leading(span, data)
                    qual = f"{prefix}{name}"
                    if owner is not None:
                        owner["has_members"] = True
                    chunks.append(Chunk(
                        id=f"{rel_path}::{qual}", kind="method" if "." in qual else "function", file=rel_path,
                        name=qual, start=start_row + 1, end=span.end_point[0] + 1,
                        code=_clip(rows(start_row, span.end_point[0])), docstring=doc,
                        calls=_calls_in(fn[1], data, grammar), imports=imports))
                    spans.add((span.start_byte, span.end_byte))
                    continue
            if _is_class(child, grammar):
                name = _name(child, data, grammar)
                if name:
                    span = _span(child)
                    doc, start_row = _leading(span, data)
                    qual = f"{prefix}{name}"
                    shown = qual
                    if child.type == "impl_item":
                        trait = child.child_by_field_name("trait")
                        shown = f"impl {_text(trait, data)} for {name}" if trait is not None else f"impl {name}"
                    rec = {"node": child, "span": span, "start_row": start_row, "name": shown, "qual": qual,
                           "doc": doc, "has_members": False}
                    containers.append(rec)
                    spans.add((span.start_byte, span.end_byte))
                    stack.append((child, qual + ".", rec))
                    continue
            stack.append((child, prefix, owner))

    for rec in containers:
        node, span, start_row = rec["node"], rec["span"], rec["start_row"]
        end_row = span.end_point[0]
        code = rows(start_row, end_row)
        if rec["has_members"]:
            body = node.child_by_field_name("body")
            if body is not None:
                body_row = body.start_point[0]
                opens_here = data[body.start_byte:body.start_byte + 1] in (b"{", b":")
                last = body_row if (body_row == node.start_point[0] or opens_here) else body_row - 1
                code = rows(start_row, max(last, node.start_point[0]))
        chunks.append(Chunk(
            id=f"{rel_path}::{rec['qual']}", kind="class", file=rel_path, name=rec["name"],
            start=start_row + 1, end=end_row + 1, code=_clip(code), docstring=rec["doc"], calls=[], imports=imports))

    # module chunk: whatever sits at the top of the file outside any function or class (imports, constants, setup)
    top = [n for n in _top_level(root)
           if n.is_named and "comment" not in n.type and n.type != "ERROR" and (n.start_byte, n.end_byte) not in spans]
    if top:
        code = "\n".join(_text(n, data) for n in top)
        if code.strip():
            chunks.append(Chunk(
                id=f"{rel_path}::<module>", kind="module", file=rel_path, name="<module>",
                start=top[0].start_point[0] + 1, end=top[-1].end_point[0] + 1, code=_clip(code), docstring="",
                calls=[c for n in top for c in _calls_in(n, data, grammar)], imports=imports))

    if not chunks and root.has_error:
        err = _first_error(root)
        raise SyntaxError("could not read this file", ("", err.start_point[0] + 1 if err else 0, 0, ""))
    chunks.sort(key=lambda c: (c.start, -c.end))
    return chunks


def _first_error(root):
    stack = [root]
    while stack:
        n = stack.pop()
        if n.type == "ERROR" or n.is_missing:
            return n
        stack.extend(reversed(n.children))
    return None
