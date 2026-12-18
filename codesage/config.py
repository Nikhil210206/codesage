"""Central configuration for CodeSage."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

CACHE_DIR = ROOT / ".cache"
WEB_DIR = ROOT / "web"

# Answers come from Groq (needs GROQ_API_KEY); embeddings run locally (no key).
ANSWER_MODEL = os.environ.get("CODESAGE_ANSWER_MODEL", "llama-3.3-70b-versatile")
EMBED_MODEL = os.environ.get("CODESAGE_EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
EMBED_BATCH = 32

TOP_K = 5
EXPANSION_CAP = 12

MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_FILES = 2000
MAX_FILE_BYTES = 1024 * 1024
MAX_CHUNK_CHARS = 6000  # truncate very large chunks before embedding / prompting
MAX_PROMPT_CHARS = 24000  # keep the context well inside the model's request limits

SKIP_DIRS = {
    ".git", ".hg", ".svn", "venv", ".venv", "env", "__pycache__",
    "node_modules", ".tox", ".mypy_cache", ".pytest_cache", "site-packages",
    "build", "dist", ".idea", ".vscode",
}


def api_key() -> str | None:
    """The Groq key used for answer generation (embeddings need no key)."""
    key = os.environ.get("GROQ_API_KEY")
    return key.strip() if key else None
