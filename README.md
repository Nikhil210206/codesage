# CodeSage

Codebase understanding assistant with dependency-graph-aware RAG for Python repositories, with answers from the Groq API and embeddings that run locally.

Paste a public GitHub link, or upload a ZIP of a Python project. CodeSage indexes it at function/class level, builds a call/import graph, and answers questions with `file:line` citations. **Graph-expanded retrieval** adds callers and callees of the top matches so cross-file questions get fuller answers. Every citation in an answer is **verified** against the chunks that were actually retrieved.

The frontend is plain HTML, CSS and JavaScript (no Streamlit or Gradio) served by a small FastAPI backend.

## Run

```bash
pip install -r requirements.txt
copy .env.example .env      # then put your Groq key in .env (never commit it)
uvicorn codesage.server:app --reload
```

Open http://localhost:8000, paste a public GitHub link (or drop a `.zip`) of a Python repo, and ask a question. Toggle **Baseline** (top-5 chunks) vs **Graph** (top-5 plus 1-hop callers/callees, capped at 12).

## Architecture

```
browser (web/index.html, style.css, app.js)
   |  fetch JSON
FastAPI (codesage/server.py)  -- also serves /web
   |
ingest -> parser -> graph -> index -> retrieve -> answer (+ citation verification)
```

| Module | Role |
|---|---|
| `codesage/ingest.py` | Safe unzip: rejects `..`, absolute paths and symlinks; 50 MB / 2000 files / 1 MB-per-file limits; Python files only |
| `codesage/parser.py` | `ast` chunking into functions, methods, classes and module code |
| `codesage/graph.py` | networkx call/import graph (same file, then imports, then unique global name) |
| `codesage/index.py` | Local sentence-transformers embeddings cached as NumPy in `.cache/<id>/`, cosine search |
| `codesage/retrieve.py` | Baseline top-k or graph-expanded retrieval with a reason per chunk |
| `codesage/answer.py` | Prompt, Groq call, citation parsing and verification |
| `codesage/github.py` | Turns a github.com link into a zip from codeload.github.com (public repos only, 50 MB cap, no other hosts) |
| `codesage/server.py` | `/api/upload`, `/api/import`, `/api/ask`, `/api/repos/{id}/graph`, `/api/repos/{id}/file` |

## Tests and evaluation

```bash
python -m pytest            # no API key needed
python eval/run_eval.py     # needs GROQ_API_KEY (add --no-answer for retrieval-only, no key); writes eval/results.csv
```

`eval/questions.json` holds 20 questions about CodeSage's own source, each with gold `file::function` chunks. The runner compares Baseline and Graph on retrieval hit rate, gold recall, citation precision and latency.

## Author

Nikhil B

