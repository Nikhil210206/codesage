"""Reading repos written in languages other than Python."""
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from codesage import config, languages, llm, server
from codesage.answer import parse_citations
from codesage.graph import build_graph, callees
from codesage.impact import analyze, is_test_file
from codesage.ingest import IngestError, safe_extract
from codesage.parser import parse_repo, parse_source

SAMPLES = {
    "app.js": '''import { a } from "./lib/util";
const fs = require("fs");
/** Adds two numbers. */
export const add = (a, b) => helper(a) + b;
export default function main() { return new Foo().run(); }
class Svc extends Base { run() { this.step(); } static make() { return 1; } }
const App = () => <Button onClick={add} />;
''',
    "shapes.ts": '''interface Shape { area(): number }
export class Box implements Shape { area(): number { return calc(1); } }
enum Color { Red }
function f(x: number): number { return x; }
''',
    "Svc.java": '''package a.b;
import java.util.List;
/** A service. */
public class Svc extends Base { public Svc() { init(); } public void run() { this.step(); helper.go(); new Foo(); } }
interface Shape { int area(); }
''',
    "srv/server.go": '''package srv
import ("fmt"; "x/y/store")
// Server serves.
type Server struct { n int }
type Doer interface { Do() }
// Handle handles.
func (s *Server) Handle() { s.step(); fmt.Println(store.Get()) }
func main() { helper() }
''',
    "util.c": '''#include "util.h"
struct P { int x; };
static int add(int a, int b) { return helper(a) + b; }
char *dup(const char *s) { return strdup(s); }
''',
    "a.cpp": '''#include "a.h"
namespace ns { class A { public: void run() { step(); this->go(); } int v; }; }
void A::step() { helper(); }
int main() { ns::A a; a.run(); }
''',
    "lib.rs": '''use crate::foo::bar::Baz;
use std::{io, fmt};
struct S { x: i32 }
trait T { fn t(&self); }
/// Runs.
impl S { fn run(&self) { self.step(); helper(); Foo::new(); } }
impl T for S { fn t(&self) { } }
fn main() { let s = S { x: 1 }; s.run(); println!("x"); }
''',
    "Svc.cs": '''using System;
namespace App { public class Svc { public Svc() { Init(); } public int X() => Calc(); public void Run() { Step(); helper.Go(); new Foo(); } } interface IX { void M(); } }
''',
    "svc.rb": '''require "json"
module M
  class Svc < Base
    def run; step; helper(1); obj.go; end
    def self.make; 1; end
  end
end
''',
    "svc.php": '''<?php
namespace App;
use Foo\\Bar;
function helper() { return 1; }
class Svc { public function run() { $this->step(); helper(); Foo::make(); new Bar(); } }
interface I { public function m(); }
''',
}


def by_name(path):
    return {c.name: c for c in parse_source(path, SAMPLES[path])}


@pytest.mark.parametrize("path,expected", [
    ("app.js", {"add", "main", "Svc", "Svc.run", "Svc.make", "App", "<module>"}),
    ("shapes.ts", {"Shape", "Box", "Box.area", "Color", "f"}),
    ("Svc.java", {"Svc", "Svc.Svc", "Svc.run", "Shape", "<module>"}),
    ("srv/server.go", {"Server", "Doer", "Server.Handle", "main", "<module>"}),
    ("util.c", {"P", "add", "dup", "<module>"}),
    ("a.cpp", {"A", "A.run", "A.step", "main", "<module>"}),
    ("lib.rs", {"S", "T", "impl S", "impl T for S", "S.run", "S.t", "main", "<module>"}),
    ("Svc.cs", {"Svc", "Svc.Svc", "Svc.X", "Svc.Run", "IX", "<module>"}),
    ("svc.rb", {"M", "M.Svc", "M.Svc.run", "M.Svc.make", "<module>"}),
    ("svc.php", {"helper", "Svc", "Svc.run", "I", "<module>"}),
])
def test_every_language_yields_its_functions_classes_and_methods(path, expected):
    assert set(by_name(path)) == expected


@pytest.mark.parametrize("path,owner,expected", [
    ("app.js", "add", {"helper"}),
    ("app.js", "Svc.run", {"this.step"}),
    ("app.js", "App", {"Button"}),            # <Button /> is a call to Button; <div /> would not be
    ("Svc.java", "Svc.run", {"this.step", "helper.go", "Foo"}),
    ("srv/server.go", "Server.Handle", {"s.step", "fmt.Println", "store.Get"}),
    ("util.c", "add", {"helper"}),
    ("a.cpp", "A.step", {"helper"}),
    ("lib.rs", "S.run", {"self.step", "helper", "Foo.new"}),
    ("Svc.cs", "Svc.Run", {"Step", "helper.Go", "Foo"}),
    ("svc.rb", "M.Svc.run", {"step", "helper", "obj.go"}),
    ("svc.php", "Svc.run", {"this.step", "helper", "Foo.make", "Bar"}),
])
def test_calls_are_found_with_their_owner(path, owner, expected):
    assert set(by_name(path)[owner].calls) == expected


@pytest.mark.parametrize("path,expected", [
    ("app.js", {"lib.util", "fs"}),
    ("Svc.java", {"java.util.List"}),
    ("srv/server.go", {"fmt", "x.y.store"}),
    ("util.c", {"util"}),
    ("lib.rs", {"foo.bar.Baz", "std", "std.io", "std.fmt"}),
    ("Svc.cs", {"System"}),
    ("svc.rb", {"json"}),
    ("svc.php", {"Foo.Bar"}),
])
def test_imports_become_dotted_module_names(path, expected):
    assert set(by_name(path)["<module>"].imports) == expected


def test_doc_comments_become_docstrings_and_stay_inside_the_chunk_range():
    js = by_name("app.js")
    assert js["add"].docstring == "Adds two numbers."
    assert js["add"].start == 3 and "Adds two numbers" in js["add"].code   # the comment is part of what is cited
    assert by_name("Svc.java")["Svc"].docstring == "A service."
    assert by_name("srv/server.go")["Server.Handle"].docstring == "Handle handles."
    assert by_name("lib.rs")["impl S"].docstring == "Runs."


def test_chunks_point_at_the_right_lines():
    src = "// top\n\nfunction a() {\n  return 1;\n}\n\nfunction b() {\n  return a();\n}\n"
    got = {c.name: (c.start, c.end) for c in parse_source("x.js", src)}
    assert got["a"] == (3, 5) and got["b"] == (7, 9)
    chunks = {c.name: c for c in parse_source("x.js", src)}
    assert chunks["b"].code == "function b() {\n  return a();\n}"


def test_a_class_with_methods_keeps_only_its_header_and_one_without_keeps_everything():
    java = by_name("Svc.java")
    assert "run()" not in java["Svc"].code.split("\n")[0] or java["Svc"].code.count("\n") == 0
    shape = by_name("shapes.ts")["Shape"]
    assert "area(): number" in shape.code                       # an interface has no bodies: shown whole
    go = by_name("srv/server.go")
    assert "n int" in go["Server"].code and "Do()" in go["Doer"].code


def test_crlf_files_and_a_byte_order_mark_do_not_shift_line_numbers():
    src = "﻿const a = 1;\r\n\r\nfunction f() {\r\n  return a;\r\n}\r\n"
    chunk = {c.name: c for c in parse_source("x.js", src)}["f"]
    assert (chunk.start, chunk.end) == (3, 5) and "\r" not in chunk.code


def test_the_same_name_twice_gets_distinct_ids():
    src = "function f() { return 1; }\nfunction f() { return 2; }\n"
    ids = [c.id for c in parse_source("x.js", src) if c.name == "f"]
    assert ids == ["x.js::f", "x.js::f#2"]


def test_a_broken_file_still_gives_what_can_be_read_and_a_hopeless_one_is_reported(tmp_path):
    chunks = parse_source("x.js", "function ok() { return 1; }\nfunction broken( {\n")
    assert any(c.name == "ok" for c in chunks)
    (tmp_path / "junk.go").write_text("}}}} ((( %%%")
    (tmp_path / "ok.go").write_text("package p\nfunc F() int { return 1 }\n")
    chunks, skipped = parse_repo(tmp_path, ["junk.go", "ok.go"])
    assert any(c.name == "F" for c in chunks) and any("junk.go" in s for s in skipped)


def test_minified_files_are_skipped(tmp_path):
    (tmp_path / "bundle.js").write_text("var a=" + "1+" * 3000 + "1;")
    (tmp_path / "ok.js").write_text("function f() { return 1; }\n")
    chunks, skipped = parse_repo(tmp_path, ["bundle.js", "ok.js"])
    assert [c.name for c in chunks] == ["f"] and any("minified" in s for s in skipped)


# ---------- the graph across languages ----------
def test_calls_between_files_are_linked_in_javascript():
    files = {
        "src/main.js": 'import { helper } from "./lib/util";\nexport function run() { return helper(); }\n',
        "src/lib/util.js": "export const VERSION = 1;\nexport function helper() { return 1; }\n",
        "src/lib/other.js": "export function helper2() { return 2; }\n",
    }
    chunks = [c for p, s in files.items() for c in parse_source(p, s)]
    g = build_graph(chunks)
    assert "src/lib/util.js::helper" in callees(g, "src/main.js::run")
    assert g.has_edge("src/main.js::<module>", "src/lib/util.js::<module>")


def test_index_files_stand_for_their_folder():
    files = {"src/main.js": 'import { x } from "./lib";\nexport function run() { return x(); }\n',
             "src/lib/index.js": "export function x() { return 1; }\n",
             "src/other/index.js": "export function x() { return 2; }\n"}
    chunks = [c for p, s in files.items() for c in parse_source(p, s)]
    assert callees(build_graph(chunks), "src/main.js::run") == ["src/lib/index.js::x"]


def test_files_in_one_go_package_see_each_other_and_methods_resolve_to_their_type():
    files = {"srv/a.go": "package srv\nfunc (s *S) Handle() { s.step(); shared() }\nfunc (s *S) step() {}\n",
             "srv/b.go": "package srv\nfunc shared() {}\n",
             "other/c.go": "package other\nfunc shared() {}\n"}
    chunks = [c for p, s in files.items() for c in parse_source(p, s)]
    out = callees(build_graph(chunks), "srv/a.go::S.Handle")
    assert set(out) == {"srv/a.go::S.step", "srv/b.go::shared"}


def test_rust_use_paths_point_at_the_module_file():
    files = {"src/main.rs": "use crate::net::server::start;\nfn main() { start(); }\n",
             "src/net/server.rs": "pub fn start() {}\n", "src/other/server.rs": "pub fn start() {}\n"}
    chunks = [c for p, s in files.items() for c in parse_source(p, s)]
    assert callees(build_graph(chunks), "src/main.rs::main") == ["src/net/server.rs::start"]


def test_java_calls_across_packages_use_the_import():
    files = {"a/Main.java": "package a;\nimport b.Util;\nclass Main { void go() { helper(); } }\n",
             "b/Util.java": "package b;\nclass Util { void helper() {} }\n",
             "c/Util2.java": "package c;\nclass Util2 { void helper() {} }\n"}
    chunks = [c for p, s in files.items() for c in parse_source(p, s)]
    assert callees(build_graph(chunks), "a/Main.java::Main.go") == ["b/Util.java::Util.helper"]


def test_impact_analysis_works_on_any_language_and_finds_its_tests():
    files = {"src/math.ts": "export function add(a: number, b: number) { return a + b; }\n",
             "src/calc.ts": 'import { add } from "./math";\nexport function total() { return add(1, 2); }\n',
             "src/calc.test.ts": 'import { total } from "./calc";\nexport function checks() { return total(); }\n'}
    chunks = [c for p, s in files.items() for c in parse_source(p, s)]
    res = analyze(build_graph(chunks), {c.id: c for c in chunks}, "src/math.ts::add")
    names = {a["name"]: a for a in res["callers"]}
    assert set(names) == {"total", "checks"} and names["checks"]["is_test"] and not names["total"]["is_test"]


@pytest.mark.parametrize("path,is_test", [
    ("src/app.test.js", True), ("src/app.spec.tsx", True), ("pkg/server_test.go", True), ("tests/a.rb", True),
    ("src/test/java/FooTest.java", True), ("Foo/FooTests.cs", True), ("spec/foo_spec.rb", True),
    ("src/app.js", False), ("src/contest.go", False), ("pkg/server.go", False), ("src/Latest.java", False),
])
def test_test_files_are_recognised_in_each_language(path, is_test):
    assert is_test_file(path) is is_test


# ---------- languages, uploads and citations ----------
def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_the_language_table_knows_files_and_what_to_call_them():
    assert languages.label("a/b.tsx") == "TypeScript" and languages.fence("a/b.tsx") == "tsx"
    assert languages.label("x.h") == "C/C++" and languages.label("README.md") == "Other"
    assert languages.supported("A.JAVA") and not languages.supported("notes.txt")
    assert not languages.supported("dist/app.min.js") and not languages.supported("types/x.d.ts")
    assert languages.breakdown(["a.py", "b.py", "c.go"]) == {"Python": 2, "Go": 1}
    assert {"Python", "JavaScript", "TypeScript", "Java", "Go", "Rust", "PHP"} <= set(languages.names())


def test_ingest_keeps_every_supported_language_and_drops_the_rest(tmp_path):
    data = make_zip({"r/a.py": "x=1", "r/b.js": "var x;", "r/c.go": "package p", "r/readme.md": "hi",
                     "r/app.min.js": "x", "r/node_modules/z/i.js": "x", "r/img.png": "x"})
    res = safe_extract(data, tmp_path)
    assert res.files == ["a.py", "b.js", "c.go"]


def test_a_repo_with_no_source_files_says_what_it_reads(tmp_path):
    with pytest.raises(IngestError, match="Python, .*and PHP"):
        safe_extract(make_zip({"r/readme.md": "hi"}), tmp_path)


@pytest.mark.parametrize("text,expected", [
    ("[src/app.js:3-9]", [("src/app.js", 3, 9)]),
    ("see `pkg/server.go:12`.", [("pkg/server.go", 12, 12)]),
    ("(a/b/Svc.java:5–7)", [("a/b/Svc.java", 5, 7)]),
    ("[lib.rs:1-2] and [util.cpp:4-5]", [("lib.rs", 1, 2), ("util.cpp", 4, 5)]),
    ("[app.test.ts:8-9]", [("app.test.ts", 8, 9)]),
])
def test_references_in_other_languages_are_parsed(text, expected):
    assert [(c["file"], c["start"], c["end"]) for c in parse_citations(text)] == expected


@pytest.mark.parametrize("text", ["see config.json:3", "version 1.2:30", "[data.csv:1-2]", "note: x.y:3"])
def test_things_that_only_look_like_references_are_not(text):
    assert parse_citations(text) == []


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(llm, "require_ready", lambda: None)
    server._repos.clear()
    return TestClient(server.app)


class Stub:
    def __init__(self, chunks):
        self.chunks = chunks

    def search(self, q, k):
        return [(c, 1.0) for c in self.chunks[:k]]

    def topic(self, q):
        return 1.0, 0.0, 0.0


def test_the_api_loads_a_mixed_repo_and_cites_lines_in_it(client, monkeypatch):
    files = {"repo/server.go": "package main\n// Start starts it.\nfunc Start() int {\n\treturn 1\n}\n",
             "repo/web/app.js": "export function render() { return start(); }\n",
             "repo/tool.py": "def run():\n    return 1\n"}
    r = client.post("/api/upload", files={"file": ("r.zip", make_zip(files), "application/zip")})
    body = r.json()
    assert r.status_code == 200 and body["languages"] == {"Go": 1, "JavaScript": 1, "Python": 1}
    rid = body["repo_id"]

    monkeypatch.setattr(server, "build_or_load", lambda root, chunks: Stub(chunks))
    seen = []
    real = server.answer_question
    monkeypatch.setattr(server, "answer_question",
                        lambda q, r: real(q, r, generate=lambda p: seen.append(p) or "It returns 1 [server.go:2-5]."))
    ans = client.post("/api/ask", json={"repo_id": rid, "question": "what does Start return?"}).json()
    assert ans["citations"][0]["verified"] and ans["citations"][0]["file"] == "server.go"
    assert "```go\n" in seen[0] and "```javascript\n" in seen[0] and "```python\n" in seen[0]   # each file is fenced as its own language

    snip = client.get(f"/api/repos/{rid}/file", params={"path": "server.go", "start": 3, "end": 4}).json()
    assert [l["text"] for l in snip["lines"]] == ["func Start() int {", "\treturn 1"]


def test_health_lists_the_languages(client):
    assert "TypeScript" in client.get("/api/health").json()["languages"]
