# CodeSage

Codebase understanding assistant with dependency-graph-aware RAG for Python repositories, powered by the Gemini API.

Upload a ZIP of a Python project; CodeSage indexes it at function/class level, builds a call/import graph, and answers questions with `file:line` citations. Graph-expanded retrieval adds callers and callees of the top matches so cross-file questions get fuller answers.

## Setup

```bash
pip install -r requirements.txt
export GEMINI_API_KEY=your_key   # never commit this
streamlit run codesage/app.py
```

## Layout

- `codesage/ingest.py` – safe unzip + file filter
- `codesage/parser.py` – AST chunking + fallback
- `codesage/graph.py` – call/import graph
- `codesage/index.py` – embeddings + cache
- `codesage/retrieve.py` – top-k + graph expansion
- `codesage/answer.py` – prompt, Gemini call, citation check
- `eval/` – evaluation questions and runner

## Author

Nikhil B
