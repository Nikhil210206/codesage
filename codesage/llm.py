"""The answer model, run locally through Ollama. No API key, and nothing leaves this machine."""
from __future__ import annotations

import re
import threading

import httpx

from . import config


class ModelError(RuntimeError):
    """A model failure with a message fit for the user and the HTTP status to report it with."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


# A local model is not built for parallel use, so generations take turns instead of piling up and timing out.
_turn = threading.Semaphore(1)
_QUEUE_WAIT = 120  # seconds a request will wait for its turn
_THINK = re.compile(r"<think>.*?</think>", re.S)


def ollama_status() -> dict:
    """Is Ollama running, and is the chosen model installed? Cheap enough to call on every request."""
    out = {"running": False, "ready": False, "model": config.ANSWER_MODEL, "installed": [], "message": ""}
    try:
        r = httpx.get(f"{config.OLLAMA_HOST}/api/tags", timeout=httpx.Timeout(3.0))
        r.raise_for_status()
        names = sorted(m.get("name", "") for m in r.json().get("models", []))
    except (httpx.HTTPError, ValueError):
        out["message"] = "Ollama is not running. Open the Ollama app, or run `ollama serve`, then try again."
        return out
    want = config.ANSWER_MODEL
    out.update(running=True, installed=names, ready=want in names or (":" not in want and f"{want}:latest" in names))
    if not out["ready"]:
        out["message"] = (f"The model '{want}' is not installed. Run `ollama pull {want}`, "
                          "or set CODESAGE_ANSWER_MODEL in .env to a model you already have.")
    return out


def require_ready() -> None:
    """Fail fast, with a clear message, before any slow work."""
    st = ollama_status()
    if not st["ready"]:
        raise ModelError(st["message"], 503)


def generate(prompt: str, system: str | None = None, max_tokens: int = 700, temperature: float = 0.1) -> str:
    """One reply from the local model. `system` holds the rules; `prompt` holds the data and the question."""
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {"model": config.ANSWER_MODEL, "messages": messages, "stream": False, "keep_alive": "15m",
            "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": config.NUM_CTX}}
    if not _turn.acquire(timeout=_QUEUE_WAIT):
        raise ModelError("The model is busy with other questions. Try again in a moment.", 503)
    try:
        res = httpx.post(f"{config.OLLAMA_HOST}/api/chat", json=body,
                         timeout=httpx.Timeout(config.OLLAMA_TIMEOUT, connect=3.0))
    except httpx.ConnectError:
        raise ModelError("Ollama is not running. Open the Ollama app, or run `ollama serve`, then try again.", 503)
    except httpx.TimeoutException:
        raise ModelError("The model took too long to answer. Try a smaller model, or ask again.", 504)
    except httpx.HTTPError as e:
        raise ModelError(f"Could not talk to Ollama ({e.__class__.__name__}).", 503)
    finally:
        _turn.release()
    if res.status_code == 404:
        raise ModelError(f"The model '{config.ANSWER_MODEL}' is not installed. Run `ollama pull {config.ANSWER_MODEL}`.", 503)
    if res.status_code != 200:
        raise ModelError(f"Ollama returned an error ({res.status_code}). Try again.", 502)
    try:
        text = res.json()["message"]["content"]
    except (ValueError, KeyError, TypeError):
        raise ModelError("Ollama sent a reply CodeSage could not read.", 502)
    return _THINK.sub("", text or "").strip()
