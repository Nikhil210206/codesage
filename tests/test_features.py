"""Hybrid search, follow-up rewriting and impact analysis."""
import io
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

from codesage import config, llm, server
from codesage.answer import clean_history, needs_rewrite, rewrite_question
from codesage.bm25 import BM25, tokenize
from codesage.graph import build_graph
from codesage.impact import analyze, find_symbols, is_test_file, popular_symbols, risk_level
from codesage.index import Index
from codesage.parser import parse_source

SRC = '''def helper():
    return 1

def top():
    return helper()

def entry():
    return top()

def verify_citations():
    return 2
'''
TESTS = '''from app import helper

def test_helper():
    assert helper() == 1
'''


# ---------- hybrid search ----------
def test_tokenize_splits_names_and_drops_question_words():
    toks = tokenize("How does verify_citations handle parseRepo errors?")
    assert "verify_citation" in toks and "verify" in toks and "citation" in toks
    assert "pars" in toks and "repo" in toks
    assert "how" not in toks and "does" not in toks
    assert tokenize("handled") == tokenize("handles") == tokenize("handling")


def test_bm25_ranks_the_exact_name_first():
    docs = ["def verify_citations(): check each citation", "def build_prompt(): make the prompt", "def other(): pass"]
    scores = BM25(docs).scores("where is verify_citations used")
    assert max(scores, key=scores.get) == 0
    assert 2 not in scores  # shares no term with the query
    assert BM25([]).scores("anything") == {}


def _index(pick):
    chunks = parse_source("a.py", SRC)
    eye = np.eye(len(chunks))
    return chunks, Index(chunks, eye, lambda texts, kind: eye[[pick]])


def test_hybrid_finds_the_named_function_when_embeddings_point_elsewhere():
    chunks, idx = _index(pick=0)  # embeddings think "helper" is the best match
    idx.hybrid = False
    assert idx.search("verify_citations", 1)[0][0].id == "a.py::helper"
    idx.hybrid = True
    assert idx.search("verify_citations", 1)[0][0].id == "a.py::verify_citations"
    top = idx.search("verify_citations", 3)
    assert top[0][1] == 1.0 and all(0 < s <= 1.0 for _, s in top)
    assert len(chunks) == 4


def test_hybrid_with_no_keyword_hits_matches_embedding_order():
    chunks, idx = _index(pick=2)
    assert idx.search("zzz qqq", 1)[0][0].id == chunks[2].id


# ---------- follow-up questions ----------
def test_clean_history_keeps_three_and_strips_citation_labels():
    hist = [{"q": f"q{i}", "a": f"answer {i} [a.py:1-2]"} for i in range(5)]
    out = clean_history(hist)
    assert [h["q"] for h in out] == ["q2", "q3", "q4"]
    assert "a.py" not in out[0]["a"]
    assert clean_history([{"q": "  ", "a": "x"}]) == []
    assert len(clean_history([{"q": "x" * 999, "a": "y" * 999}])[0]["q"]) == 400


@pytest.mark.parametrize("q,expected", [
    ("who calls that?", True),
    ("what about the other one", True),
    ("How does verify_citations work?", False),   # names something, points at nothing
    ("Where is ingest.py used?", False),
    ("and errors?", True),                        # names nothing
])
def test_needs_rewrite(q, expected):
    assert needs_rewrite(q, [{"q": "x", "a": "y"}]) is expected
    assert needs_rewrite(q, []) is False


def test_rewrite_uses_history_and_cleans_the_output():
    seen = []

    def fake(prompt):
        seen.append(prompt)
        return 'Standalone question: "Who calls `api_key`?"\nExtra line'

    out = rewrite_question("who calls that?", [{"q": "where is the key read?", "a": "In `api_key` [config.py:3-5]."}], fake)
    assert out == "Who calls `api_key`?"
    assert "where is the key read?" in seen[0] and "who calls that?" in seen[0] and "config.py" not in seen[0]


def test_rewrite_skips_the_model_without_history_or_on_empty_output():
    def boom(_):
        raise AssertionError("must not be called")

    assert rewrite_question("who calls that?", [], boom) == "who calls that?"
    assert rewrite_question("who calls that?", [{"q": "a", "a": "b"}], lambda p: "  ") == "who calls that?"


# ---------- impact analysis ----------
def _graph():
    chunks = parse_source("app.py", SRC) + parse_source("tests/test_app.py", TESTS)
    return chunks, build_graph(chunks), {c.id: c for c in chunks}


def test_analyze_finds_direct_and_indirect_callers_and_tests():
    _, g, by_id = _graph()
    res = analyze(g, by_id, "app.py::helper")
    got = {a["name"]: (a["depth"], a["via"], a["is_test"]) for a in res["callers"]}
    assert got["top"] == (1, None, False)
    assert got["entry"] == (2, "top", False)
    assert got["test_helper"][2] is True
    assert res["stats"] == {"direct": 1, "total": 2, "files": 1, "tests": 1, "max_depth": 4, "truncated": False}
    assert res["risk"]["level"] == "low" and "2 places in 1 file" in res["risk"]["reason"]
    assert res["callers"][-1]["is_test"] is True  # tests are listed after production code


def test_analyze_depends_on_and_unused_function():
    _, g, by_id = _graph()
    assert [d["name"] for d in analyze(g, by_id, "app.py::top")["depends_on"]] == ["helper"]
    res = analyze(g, by_id, "app.py::verify_citations")
    assert res["callers"] == [] and res["risk"]["level"] == "low" and "Nothing else" in res["risk"]["reason"]
    with pytest.raises(KeyError):
        analyze(g, by_id, "app.py::nope")


def test_analyze_depth_limit_and_cap():
    _, g, by_id = _graph()
    assert [a["name"] for a in analyze(g, by_id, "app.py::helper", max_depth=1)["callers"] if not a["is_test"]] == ["top"]
    capped = analyze(g, by_id, "app.py::helper", cap=1)
    assert capped["stats"]["truncated"] is True and len(capped["callers"]) == 1


@pytest.mark.parametrize("n,files,level", [(0, 0, "low"), (2, 1, "low"), (3, 1, "medium"), (8, 3, "medium"), (9, 2, "high"), (4, 4, "high")])
def test_risk_levels(n, files, level):
    assert risk_level(n, files) == level


def test_is_test_file():
    for p in ("tests/test_a.py", "pkg/tests/x.py", "test_a.py", "a_test.py", "conftest.py"):
        assert is_test_file(p), p
    for p in ("app.py", "latest.py", "pkg/contest.py"):
        assert not is_test_file(p), p


def test_find_symbols_orders_exact_then_prefix_then_substring_and_skips_modules():
    chunks, _, _ = _graph()
    assert [c.name for c in find_symbols(chunks, "top")] == ["top"]
    assert [c.name for c in find_symbols(chunks, "TOP")] == ["top"]
    names = [c.name for c in find_symbols(chunks, "verify")]
    assert names == ["verify_citations"]
    assert find_symbols(chunks, "") == [] and find_symbols(chunks, "zzz") == []
    assert all(c.kind != "module" for c in find_symbols(chunks, "a"))
    assert len(find_symbols(chunks, "e", limit=2)) == 2


def test_popular_symbols_are_the_most_called_and_skip_tests():
    chunks, g, _ = _graph()
    assert [c.name for c in popular_symbols(g, chunks)][0] == "helper"   # called by top and by the test
    assert "test_helper" not in [c.name for c in popular_symbols(g, chunks, limit=10)]
    assert popular_symbols(g, chunks, limit=1)[0].id == "app.py::helper"
    assert popular_symbols(build_graph([]), []) == []


# ---------- API ----------
def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    server._repos.clear()
    return TestClient(server.app)


def _upload(client):
    r = client.post("/api/upload", files={"file": ("r.zip", make_zip({"app.py": SRC, "tests/test_app.py": TESTS}), "application/zip")})
    return r.json()["repo_id"]


def test_symbols_and_impact_endpoints(client):
    rid = _upload(client)
    syms = client.get(f"/api/repos/{rid}/symbols", params={"q": "help"}).json()["symbols"]
    assert [s["id"] for s in syms] == ["app.py::helper", "tests/test_app.py::test_helper"]  # exact prefix first
    assert client.get(f"/api/repos/{rid}/symbols", params={"q": "x" * 101}).status_code == 422
    popular = client.get(f"/api/repos/{rid}/symbols").json()["symbols"]
    assert popular and popular[0]["id"] == "app.py::helper"

    res = client.get(f"/api/repos/{rid}/impact", params={"id": "app.py::helper"}).json()
    assert res["target"]["name"] == "helper" and res["stats"]["total"] == 2 and "summary" not in res
    assert client.get(f"/api/repos/{rid}/impact", params={"id": "app.py::nope"}).status_code == 404
    assert client.get(f"/api/repos/{rid}/impact", params={"id": "app.py::<module>"}).status_code == 404
    assert client.get(f"/api/repos/{rid}/impact").status_code == 422


def test_impact_summary_needs_a_key_and_uses_the_model(client, monkeypatch):
    rid = _upload(client)
    monkeypatch.setattr(llm, "ollama_status", lambda: {"running": False, "ready": False, "model": "m", "installed": [],
                                                       "message": "Ollama is not running."})
    r = client.get(f"/api/repos/{rid}/impact", params={"id": "app.py::helper", "summary": True})
    assert r.status_code == 503 and "Ollama" in r.json()["detail"]

    monkeypatch.setattr(llm, "require_ready", lambda: None)
    prompts = []
    monkeypatch.setattr(llm, "generate", lambda p, system=None, **kw: prompts.append(p) or "It is called by `top`.")
    r = client.get(f"/api/repos/{rid}/impact", params={"id": "app.py::helper", "summary": True}).json()
    assert r["summary"] == "It is called by `top`." and "`top`" in prompts[0] and "test_helper" in prompts[0]


def test_ask_rewrites_follow_ups_with_history(client, monkeypatch):
    class Stub:
        def __init__(self, chunks):
            self.chunks = chunks

        def search(self, q, k):
            return [(c, 1.0) for c in self.chunks[:k]]

        def topic(self, q):
            return 1.0, 0.0, 0.0

    monkeypatch.setattr(llm, "require_ready", lambda: None)
    monkeypatch.setattr(server, "build_or_load", lambda root, chunks: Stub(chunks))
    seen = {}
    monkeypatch.setattr(server, "rewrite_question", lambda q, h: seen.update(q=q, h=h) or "Who calls `helper`?")
    real = server.answer_question
    monkeypatch.setattr(server, "answer_question", lambda q, r: seen.update(asked=q) or real(q, r, generate=lambda p: "ok"))
    rid = _upload(client)

    body = {"repo_id": rid, "question": "who calls that?", "history": [{"q": "what is helper?", "a": "A function."}]}
    r = client.post("/api/ask", json=body)
    assert r.status_code == 200
    assert r.json()["rewritten"] == "Who calls `helper`?" and seen["asked"] == "Who calls `helper`?"
    assert seen["h"] == [{"q": "what is helper?", "a": "A function."}]

    monkeypatch.setattr(server, "rewrite_question", lambda q, h: q)  # standalone question: nothing to report
    assert client.post("/api/ask", json={"repo_id": rid, "question": "what is helper?"}).json()["rewritten"] is None
