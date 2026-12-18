import io
import zipfile

import numpy as np
import pytest

from codesage import config
from codesage.answer import parse_citations, verify_citations, answer_question
from codesage.graph import build_graph, callees, callers
from codesage.index import Index
from codesage.ingest import IngestError, safe_extract
from codesage.parser import parse_source
from codesage.retrieve import retrieve

SRC_A = '''"""mod a"""
import b

def top():
    """entry"""
    helper()
    b.util()

def helper():
    return 1

class Svc:
    """service"""
    def run(self):
        self.step()

    def step(self):
        helper()
'''
SRC_B = '''def util():
    return 2
'''


def make_zip(entries: dict[str, bytes], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (0o120777 << 16)
            z.writestr(info, "target")
    return buf.getvalue()


# ---------- parser ----------
def test_parser_chunks_and_qualified_names():
    chunks = {c.id: c for c in parse_source("a.py", SRC_A)}
    assert set(chunks) >= {"a.py::top", "a.py::helper", "a.py::Svc", "a.py::Svc.run", "a.py::Svc.step"}
    assert chunks["a.py::Svc.run"].kind == "method"
    assert chunks["a.py::top"].docstring == "entry"
    top = chunks["a.py::top"]
    assert SRC_A.splitlines()[top.start - 1].startswith("def top")
    assert "b.util" in top.calls and "helper" in top.calls


def test_parser_syntax_error_raises():
    with pytest.raises(SyntaxError):
        parse_source("bad.py", "def (:")


# ---------- graph ----------
def _graph():
    chunks = parse_source("a.py", SRC_A) + parse_source("b.py", SRC_B)
    return chunks, build_graph(chunks)


def test_graph_call_resolution():
    _, g = _graph()
    assert "a.py::helper" in callees(g, "a.py::top")
    assert "b.py::util" in callees(g, "a.py::top")          # via import
    assert "a.py::Svc.step" in callees(g, "a.py::Svc.run")  # self.step -> same class
    assert set(callers(g, "a.py::helper")) == {"a.py::top", "a.py::Svc.step"}


class StubIndex(Index):
    def __init__(self, chunks, pick):
        super().__init__(chunks, np.eye(len(chunks)), lambda t, k: np.eye(len(chunks))[[pick]])


def test_graph_expansion_and_cap():
    chunks, g = _graph()
    pos = {c.id: i for i, c in enumerate(chunks)}
    idx = StubIndex(chunks, pos["a.py::top"])
    base = retrieve(idx, g, "q", "baseline", top_k=1)
    assert [r.chunk.id for r in base] == ["a.py::top"]
    exp = retrieve(idx, g, "q", "graph", top_k=1)
    ids = {r.chunk.id: r.reason for r in exp}
    assert ids["a.py::top"] == "seed"
    assert ids["a.py::helper"] == "callee" and ids["b.py::util"] == "callee"
    capped = retrieve(idx, g, "q", "graph", top_k=1, cap=2)
    assert len(capped) == 2


def test_graph_expansion_adds_callers():
    chunks, g = _graph()
    idx = StubIndex(chunks, {c.id: i for i, c in enumerate(chunks)}["a.py::helper"])
    exp = retrieve(idx, g, "q", "graph", top_k=1)
    assert {r.chunk.id for r in exp if r.reason == "caller"} == {"a.py::top", "a.py::Svc.step"}


# ---------- ingest ----------
def test_ingest_extracts_python_only(tmp_path):
    z = make_zip({"p/a.py": b"x=1", "p/readme.md": b"hi", "p/venv/x.py": b"y=1", "p/__pycache__/a.py": b"1"})
    res = safe_extract(z, tmp_path)
    assert res.files == ["a.py"]  # the single wrapper folder "p/" is stripped
    assert (tmp_path / res.repo_id / "src" / "a.py").exists()


def test_ingest_keeps_folders_when_there_are_several_roots(tmp_path):
    res = safe_extract(make_zip({"pkg/a.py": b"x=1", "tests/b.py": b"y=1"}), tmp_path)
    assert res.files == ["pkg/a.py", "tests/b.py"]


@pytest.mark.parametrize("name", ["../evil.py", "a/../../evil.py", "/abs/evil.py", "C:/evil.py"])
def test_ingest_rejects_traversal_and_absolute(tmp_path, name):
    with pytest.raises(IngestError):
        safe_extract(make_zip({name: b"x=1"}), tmp_path)
    assert not list(tmp_path.rglob("evil.py"))


def test_ingest_rejects_symlink(tmp_path):
    with pytest.raises(IngestError):
        safe_extract(make_zip({"a.py": b"x=1"}, symlink="link.py"), tmp_path)


def test_ingest_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_FILES", 2)
    with pytest.raises(IngestError):
        safe_extract(make_zip({f"f{i}.py": b"x" for i in range(3)}), tmp_path)
    monkeypatch.setattr(config, "MAX_FILES", 2000)
    monkeypatch.setattr(config, "MAX_FILE_BYTES", 5)
    res = safe_extract(make_zip({"big.py": b"x" * 50, "ok.py": b"x=1"}), tmp_path)
    assert res.files == ["ok.py"] and "big.py (over 1 MB)" in res.skipped
    monkeypatch.setattr(config, "MAX_ZIP_BYTES", 10)
    with pytest.raises(IngestError):
        safe_extract(make_zip({"a.py": b"x=1"}), tmp_path)


def test_ingest_rejects_non_zip(tmp_path):
    with pytest.raises(IngestError):
        safe_extract(b"not a zip", tmp_path)


# ---------- citations ----------
def test_parse_citations_dedup_and_forms():
    t = "See [a.py:3-5] and [pkg/b.py:10] and again [a.py:3-5]."
    cites = parse_citations(t)
    assert [(c["file"], c["start"], c["end"]) for c in cites] == [("a.py", 3, 5), ("pkg/b.py", 10, 10)]


def test_verify_citations_requires_range_inside_retrieved_chunk():
    chunks, g = _graph()
    pos = {c.id: i for i, c in enumerate(chunks)}
    idx = StubIndex(chunks, pos["a.py::top"])
    r = retrieve(idx, g, "q", "baseline", top_k=1)
    top = r[0].chunk
    cites = [
        {"file": "a.py", "start": top.start, "end": top.end},       # exact -> ok
        {"file": "a.py", "start": top.start, "end": top.end + 50},  # exceeds chunk
        {"file": "zzz.py", "start": 1, "end": 2},                   # unknown file
        {"file": "b.py", "start": 1, "end": 2},                     # file not retrieved
    ]
    assert [c["verified"] for c in verify_citations(cites, r)] == [True, False, False, False]


def test_answer_question_with_fake_model():
    chunks, g = _graph()
    idx = StubIndex(chunks, {c.id: i for i, c in enumerate(chunks)}["a.py::top"])
    r = retrieve(idx, g, "q", "baseline", top_k=1)
    c = r[0].chunk
    out = answer_question("q", r, generate=lambda p: f"It calls helper [a.py:{c.start}-{c.end}] and [a.py:900-901].")
    assert [x["verified"] for x in out["citations"]] == [True, False]
