import io
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

from codesage import config, llm, server
from codesage.answer import parse_citations, verify_citations
from codesage.parser import parse_repo, parse_source
from codesage.retrieve import Retrieved


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


# ---------- parser ----------
def test_duplicate_definitions_get_unique_ids():
    src = ("class A:\n    @property\n    def x(self):\n        return 1\n"
           "    @x.setter\n    def x(self, v):\n        pass\n\ndef f():\n    return 1\ndef f():\n    return 2\n")
    ids = [c.id for c in parse_source("a.py", src)]
    assert len(ids) == len(set(ids))
    assert "a.py::A.x" in ids and "a.py::A.x#2" in ids and "a.py::f#2" in ids


def test_parse_repo_reports_unreadable_files(tmp_path):
    (tmp_path / "bad.py").write_text("def (:\n")
    (tmp_path / "nul.py").write_bytes(b"x = 1\x00\n")
    (tmp_path / "ok.py").write_text("def f():\n    return 1\n")
    chunks, skipped = parse_repo(tmp_path, ["bad.py", "nul.py", "ok.py"])
    assert [c.id for c in chunks] == ["ok.py::f"]
    assert any("bad.py" in s and "syntax error line 1" in s for s in skipped)
    assert any("nul.py" in s and "None" not in s for s in skipped)


# ---------- citations ----------
@pytest.mark.parametrize("text,expected", [
    ("[codesage/a.py:3-5]", [("codesage/a.py", 3, 5)]),
    ("see `codesage/a.py:3-5`.", [("codesage/a.py", 3, 5)]),
    ("(codesage/a.py:3\u20135)", [("codesage/a.py", 3, 5)]),
    ("[codesage/a.py:L3-L5]", [("codesage/a.py", 3, 5)]),
    ("[./codesage/a.py:9]", [("codesage/a.py", 9, 9)]),
    ("[codesage/a.py:5-3]", [("codesage/a.py", 3, 5)]),
    ("[a.py:1-2] [b.py:3] [a.py:1-2]", [("a.py", 1, 2), ("b.py", 3, 3)]),
    ("version 3.10:5 or notes.txt:4", []),
])
def test_citation_variants(text, expected):
    assert [(c["file"], c["start"], c["end"]) for c in parse_citations(text)] == expected


def _retrieved(file, start, end):
    chunk = parse_source(file, "\n" * (start - 1) + "def f():\n" + "    pass\n" * (end - start))[0]
    chunk.start, chunk.end = start, end
    return Retrieved(chunk, 1.0, "seed")


def test_bare_filename_resolves_only_when_unambiguous():
    r = [_retrieved("codesage/server.py", 10, 20)]
    ok = verify_citations([{"file": "server.py", "start": 12, "end": 15}], r)[0]
    assert ok["verified"] and ok["file"] == "codesage/server.py"

    amb = [_retrieved("a/util.py", 1, 5), _retrieved("b/util.py", 1, 5)]
    assert verify_citations([{"file": "util.py", "start": 1, "end": 2}], amb)[0]["verified"] is False


# ---------- server ----------
@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    server._repos.clear()
    return TestClient(server.app)


def upload(client, files):
    return client.post("/api/upload", files={"file": ("r.zip", make_zip(files), "application/zip")})


def test_upload_with_nothing_indexable_is_rejected(client):
    assert upload(client, {"pkg/__init__.py": ""}).status_code == 400
    r = upload(client, {"a.py": "def (:\n"})
    assert r.status_code == 400 and "syntax error" in r.json()["detail"]
    assert upload(client, {"README.md": "hi"}).status_code == 400


def test_upload_stats_and_graph(client):
    r = upload(client, {"a.py": "def top():\n    return helper()\n\ndef helper():\n    return 1\n"})
    assert r.status_code == 200 and r.json()["chunks"] == 2 and r.json()["edges"] == 1
    g = client.get(f"/api/repos/{r.json()['repo_id']}/graph").json()
    assert len(g["nodes"]) == 2 and len(g["edges"]) == 1


def test_ask_validation(client):
    rid = upload(client, {"a.py": "def f():\n    return 1\n"}).json()["repo_id"]
    ask = lambda **kw: client.post("/api/ask", json={"repo_id": rid, "question": "q", **kw})
    assert ask(question="  ").status_code == 400
    assert ask(question="x" * 2001).status_code == 400
    assert ask(mode="weird").status_code == 400
    assert client.post("/api/ask", json={"repo_id": "../../x", "question": "q"}).status_code == 400
    assert client.post("/api/ask", json={"repo_id": "0123456789abcdef", "question": "q"}).status_code == 404


def test_ask_fails_fast_when_ollama_is_down(client, monkeypatch):
    down = {"running": False, "ready": False, "model": "m", "installed": [],
            "message": "Ollama is not running. Open the Ollama app, or run `ollama serve`, then try again."}
    monkeypatch.setattr(llm, "ollama_status", lambda: down)
    rid = upload(client, {"a.py": "def f():\n    return 1\n"}).json()["repo_id"]
    r = client.post("/api/ask", json={"repo_id": rid, "question": "what does f do?"})
    assert r.status_code == 503 and "Ollama is not running" in r.json()["detail"]


def test_ask_end_to_end_with_stubs(client, monkeypatch):
    monkeypatch.setattr(llm, "require_ready", lambda: None)
    monkeypatch.setattr(server, "build_or_load", lambda root, chunks: _StubIdx(chunks))
    real = server.answer_question
    monkeypatch.setattr(server, "answer_question", lambda q, r: real(
        q, r, generate=lambda p: "f returns 1 [a.py:1-2] and [a.py:99-100]"))
    rid = upload(client, {"a.py": "def f():\n    return 1\n"}).json()["repo_id"]
    r = client.post("/api/ask", json={"repo_id": rid, "question": "what does f do?", "mode": "graph"})
    assert r.status_code == 200
    body = r.json()
    assert [c["verified"] for c in body["citations"]] == [True, False]
    assert body["retrieved"][0]["reason"] == "seed"


def test_model_errors_become_clean_http_errors(client, monkeypatch):
    from codesage.answer import ModelError
    monkeypatch.setattr(llm, "require_ready", lambda: None)
    monkeypatch.setattr(server, "build_or_load", lambda root, chunks: _StubIdx(chunks))

    def boom(q, r):
        raise ModelError("The model is busy with other questions. Try again in a moment.", 503)
    monkeypatch.setattr(server, "answer_question", boom)
    rid = upload(client, {"a.py": "def f():\n    return 1\n"}).json()["repo_id"]
    r = client.post("/api/ask", json={"repo_id": rid, "question": "q"})
    assert r.status_code == 503 and "busy" in r.json()["detail"]


def test_file_endpoint_edges(client):
    rid = upload(client, {"a.py": "x = 1\ndef f():\n    return 1\n"}).json()["repo_id"]
    get = lambda **p: client.get(f"/api/repos/{rid}/file", params=p)
    assert get(path="../a.py").status_code == 404
    assert get(path="nope.py").status_code == 404
    assert get(path="a.py", start=1, end=999999).json()["end"] == 3
    assert get(path="a.py", start=0).json()["start"] == 1
    assert get(path="a.py", start="x").status_code == 422


class _StubIdx:
    def __init__(self, chunks):
        self.chunks = chunks

    def search(self, q, k):
        return [(c, 1.0 - i * 0.1) for i, c in enumerate(self.chunks[:k])]

    def topic(self, q):
        return 1.0, 0.0, 0.0  # (best chunk, best code example, best off-topic example): clearly on topic


# ---- GitHub link import ----
import pytest as _pytest
from codesage.github import GithubError, parse_github_url


@_pytest.mark.parametrize("text,expected", [
    ("https://github.com/Nikhil210206/codesage", ("Nikhil210206", "codesage", None)),
    ("github.com/a/b.git", ("a", "b", None)),
    ("a/b", ("a", "b", None)),
    ("https://github.com/a/b/tree/dev/src", ("a", "b", "dev")),
])
def test_parse_github_url_accepts(text, expected):
    assert parse_github_url(text) == expected


@_pytest.mark.parametrize("text", ["", "http://evil.com/a/b", "https://github.com.evil.com/a/b",
                                   "https://github.com/a", "http://169.254.169.254/latest", "file:///etc/passwd"])
def test_parse_github_url_rejects(text):
    with _pytest.raises(GithubError):
        parse_github_url(text)


def test_import_endpoint_rejects_non_github(tmp_path):
    from fastapi.testclient import TestClient
    from codesage.server import app
    r = TestClient(app).post("/api/import", json={"url": "http://169.254.169.254/latest"})
    assert r.status_code == 400 and "github.com" in r.json()["detail"]
