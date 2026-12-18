"""Central configuration for CodeSage."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

CACHE_DIR = ROOT / ".cache"
WEB_DIR = ROOT / "web"

# Answers come from a local Ollama model (no API key, nothing leaves this machine); embeddings also run locally.
def _ollama_host() -> str:
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").strip().rstrip("/")
    if "://" not in host:
        host = "http://" + host
    return host.replace("//0.0.0.0", "//localhost")  # 0.0.0.0 is a listen address, not somewhere to connect


OLLAMA_HOST = _ollama_host()
ANSWER_MODEL = os.environ.get("CODESAGE_ANSWER_MODEL", "llama3.1:8b")
OLLAMA_TIMEOUT = 240      # seconds to wait for one generation (CPU-only machines are slow)
NUM_CTX = 8192            # context window asked of the model; Ollama's default is smaller and silently cuts the prompt
EMBED_MODEL = os.environ.get("CODESAGE_EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
EMBED_BATCH = 32

TOP_K = 5
EXPANSION_CAP = 12

MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_FILES = 2000
MAX_FILE_BYTES = 1024 * 1024
MAX_CHUNK_CHARS = 6000  # truncate very large chunks before embedding / prompting
MAX_PROMPT_CHARS = 16000  # about 5k tokens of code, which leaves room in NUM_CTX for the rules, question and answer

SKIP_DIRS = {
    ".git", ".hg", ".svn", "venv", ".venv", "env", "__pycache__",
    "node_modules", ".tox", ".mypy_cache", ".pytest_cache", "site-packages",
    "build", "dist", ".idea", ".vscode",
}


# Guardrails
MIN_SIMILARITY = 0.12     # below this (and no known name in the question) a question is treated as off-topic
RATE_LIMITS = {           # bucket -> (requests, per seconds), per client address
    "ask": (20, 60),      # questions and risk explanations
    "load": (10, 60),     # uploads and GitHub imports
}
MAX_ANSWER_CHARS = 3000
