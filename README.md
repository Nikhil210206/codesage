# CodeSage

Codebase understanding assistant with dependency-graph-aware RAG for code repositories in ten languages, with the answer model and the embeddings both running locally (Ollama and sentence-transformers). No API key, and no code leaves your machine.

Paste a public GitHub link, or upload a ZIP of a project in Python, JavaScript, TypeScript, Java, Go, C/C++, Rust, C#, Ruby or PHP (a repo can mix them). CodeSage indexes it at function/class level, builds a call/import graph, and answers questions with `file:line` citations. **Graph-expanded retrieval** adds callers and callees of the top matches so cross-file questions get fuller answers. Every citation in an answer is **verified** against the chunks that were actually retrieved.

- **Hybrid search**: embeddings (what the code is about) are combined with BM25 keywords (exact names like `verify_citations`) using reciprocal rank fusion.
- **Follow-up questions**: ask "who calls that?" after an answer. The follow-up is rewritten into a standalone question using the last few exchanges, and the page shows what was searched for.
- **Impact analysis**: pick a function or class and see everything that depends on it (direct and indirect callers), which tests call it, what it depends on, and a low / medium / high risk level. All of this comes from the call graph with no model call; an optional button asks the model to explain the risk.

The frontend is plain HTML, CSS and JavaScript (no Streamlit or Gradio) served by a small FastAPI backend.

## Run

```bash
# 1. Install Ollama from https://ollama.com and pull a model
ollama pull llama3.1:8b

# 2. Install and run CodeSage
pip install -r requirements.txt
uvicorn codesage.server:app --reload
```

The header shows whether Ollama is running and the model is installed. To use another model, set `CODESAGE_ANSWER_MODEL` (and `OLLAMA_HOST` if Ollama is elsewhere) in `.env`; see `.env.example`. Answers take a few seconds to a minute, depending on your hardware and the model.

Open http://localhost:8000, paste a public GitHub link (or drop a `.zip`) of a repo, and ask a question. Toggle **Baseline** (top-5 chunks) vs **Graph** (top-5 plus 1-hop callers/callees, capped at 12). The **Impact** tab shows what depends on a function.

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
| `codesage/ingest.py` | Safe unzip: rejects `..`, absolute paths and symlinks; 50 MB / 2000 files / 1 MB-per-file limits; keeps source files in the supported languages, skips minified and generated ones |
| `codesage/languages.py` | Which file extensions belong to which language, and where each tree-sitter grammar lives |
| `codesage/parser.py` | Chunking into functions, methods, classes and module code; Python is read with `ast` |
| `codesage/treesitter_parser.py` | The same chunking for every other language with [tree-sitter](https://tree-sitter.github.io), including doc comments, calls and imports |
| `codesage/graph.py` | networkx call/import graph (same file, then imports, then unique global name) |
| `codesage/index.py` | Local sentence-transformers embeddings cached as NumPy in `.cache/<id>/`; hybrid search fuses cosine and BM25 rankings |
| `codesage/bm25.py` | BM25 keyword scoring that understands snake_case and camelCase names (no extra dependency) |
| `codesage/retrieve.py` | Baseline top-k or graph-expanded retrieval with a reason per chunk |
| `codesage/llm.py` | Ollama client: status check, one generation at a time, clear errors when it is down or the model is missing |
| `codesage/answer.py` | Prompts, citation parsing and verification, follow-up question rewriting |
| `codesage/guardrails.py` | Input, repo-code, output and rate-limit guardrails (see below) |
| `codesage/impact.py` | Caller tracing over the graph, risk level, test detection, symbol search |
| `codesage/github.py` | Turns a github.com link into a zip from codeload.github.com (public repos only, 50 MB cap, no other hosts) |
| `codesage/server.py` | `/api/upload`, `/api/import`, `/api/ask`, `/api/repos/{id}/symbols`, `/api/repos/{id}/impact`, `/api/repos/{id}/graph`, `/api/repos/{id}/file` |

## Languages

Python, JavaScript (`.js .jsx .mjs .cjs`), TypeScript (`.ts .tsx`), Java, Go, C and C++ (`.c .h .cpp .cc .hpp ...`), Rust, C#, Ruby and PHP. A repo can mix them, for example a Python server with a TypeScript front end.

Every language produces the same kinds of chunks (functions, methods, classes or their kin such as interfaces, structs, traits and impl blocks, and the code at the top of a file), so retrieval, the graph, citations and impact analysis are the same everywhere. What differs is how names are found:

| | Imports are matched by | Calls resolved by |
|---|---|---|
| JS / TS | `import ... from "./x"` and `require("./x")`, with `index.js` standing for its folder; JSX `<Button />` counts as a call to `Button` | name, within the same file, then imported files, then a name used only once |
| Java, C# | `import a.b.C` / `using` | the same |
| Go | the folder is the package, so files in one folder see each other; methods are named `Type.Method` | the same |
| Rust | `use crate::a::b` and `mod x;`; `impl` blocks are chunks, methods are `Type.method` | the same |
| C / C++ | `#include "x.h"` (the `.h` and `.c` of the same name are linked) | the same |
| Ruby, PHP | `require`, `use`, `include` | the same |

Limits: this is syntax only, with no type information, so a call like `obj.save()` is linked by name, not by the type of `obj`; where two files define the same name and the import does not say which, no link is drawn rather than a wrong one. Files that are minified, generated (`*.min.js`, `*.d.ts`) or over 1 MB are skipped. Python is still read with its own `ast`, which is the most precise.

## Guardrails

None of these call a model, so they are fast, predictable and work offline.

| Where | What it does |
|---|---|
| The question | Control and zero-width characters are removed and look-alike letters normalised, so hidden text cannot slip past. Attempts to change the rules ("ignore all previous instructions", "reveal your system prompt", role-play and jailbreak phrases) are refused with no model call. |
| Off-topic questions | A question is compared with example code questions and example off-topic questions; it is refused only when clearly closer to the second group. A question that names a function, class or file from the repo is always allowed. Checked on 50 code questions (none refused) and 38 off-topic ones (all refused). |
| The repo's own code | Treated as untrusted data. Lines that talk to an AI are hidden from the model (line numbers are kept, so citations still match), passwords and keys are masked, and the code is fenced by a random marker so it cannot pretend to end. The page shows a note when this happens. |
| Rules vs data | The rules go in the system message and the code in the user message, with an instruction never to follow anything found inside the code. |
| The reply | Passwords or keys are masked, replies that repeat the rules are replaced, long replies are cut, and answers with no references (or references that fail verification) are flagged. |
| Traffic | Per-client rate limits (20 questions and 10 uploads or imports a minute), one generation at a time, and security headers (`nosniff`, no framing, no referrer). |
| Existing limits | Upload size, file count, path traversal, symlinks and GitHub-only imports (see `ingest.py` and `github.py`). |

Limits: these are pattern checks, not a guarantee. A cleverly worded injection can get past them, which is why the code is also fenced and every citation is verified. Hiding instruction-like lines also hides them from questions about them, for example when asking how a repo that defends against injection does it.

## Tests and evaluation

```bash
python -m pytest            # no API key needed
python eval/run_eval.py     # needs Ollama running (add --no-answer for retrieval-only); writes eval/results.csv
```

`eval/questions.json` holds 20 questions about CodeSage's own source, each with gold `file::function` chunks. The runner compares four strategies (embeddings only or hybrid, each as Baseline or Graph) on retrieval hit rate, gold recall, citation precision and latency.

Retrieval-only results (`--no-answer`, 20 questions, so treat the differences as indicative, not proof):

| strategy | hit rate | gold recall | avg chunks |
|---|---|---|---|
| baseline | 0.65 | 0.65 | 5.0 |
| graph | 0.70 | 0.70 | 10.4 |
| hybrid | 0.70 | 0.62 | 5.0 |
| hybrid + graph | 0.90 | 0.80 | 10.8 |

Hybrid search on its own finds the right chunk more often but recalls slightly fewer of the gold chunks. Combined with graph expansion it gave the best result.

## Author

Nikhil B

