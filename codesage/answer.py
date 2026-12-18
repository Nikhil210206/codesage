"""Prompt building, Groq call, citation extraction and verification."""
from __future__ import annotations

import re
from typing import Callable

from . import config
from .index import MissingApiKey
from .retrieve import Retrieved

# path/to/file.py:12-20 anywhere: in [brackets], `backticks`, (parens) or bare. Allows L12-L20 and en dashes.
CITE_RE = re.compile(
    r"(?<![\w/\\.\-])((?:[\w.\-]+[/\\])*[\w.\-]+\.py)\s*:\s*L?(\d+)(?:\s*[-–—]\s*L?(\d+))?"
)

GenerateFn = Callable[[str], str]

# Models sometimes emit look-alike characters (non-breaking hyphens, full-width brackets,
# zero-width spaces). Normalise them so citations parse and display correctly.
_TRANSLATE = {**{c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"},
              "\u2044": "/", "\u2215": "/", "\u3010": "[", "\uff3b": "[", "\u3011": "]", "\uff3d": "]",
              "\u202f": " ", "\u00a0": " ", **{c: None for c in "\u200b\u200c\u200d\u2060\ufeff"}}


def normalize_text(text: str) -> str:
    return text.translate({ord(k): v for k, v in _TRANSLATE.items()})


class ModelError(RuntimeError):
    """A model-provider failure with a user-friendly message and an HTTP status to surface."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def build_prompt(question: str, retrieved: list[Retrieved]) -> str:
    blocks = []
    per_chunk = max(800, min(config.MAX_CHUNK_CHARS, config.MAX_PROMPT_CHARS // max(1, len(retrieved))))
    for r in retrieved:
        c = r.chunk
        code = c.code if len(c.code) <= per_chunk else c.code[:per_chunk] + "\n# ...truncated"
        blocks.append(f"### [{c.file}:{c.start}-{c.end}] {c.name} ({c.kind})\n```python\n{code}\n```")
    context = "\n\n".join(blocks)
    return (
        "You are CodeSage. You answer questions about a Python codebase, using ONLY the code context below.\n\n"
        "Style rules (important):\n"
        "- Answer the question directly. The first sentence IS the answer. No intro, no recap, no closing summary.\n"
        "- Be short: usually 1 to 4 sentences, under about 80 words. Only if the question asks how something works "
        "or for steps, use at most 5 short bullet points.\n"
        "- No headings, no bold labels, no code blocks unless the user asks for code.\n"
        "- Put function, class and file names in `backticks`.\n"
        "- After each claim add a citation in exactly this form: [path/file.py:START-END], copied from the context "
        "headers. Use at most 3 citations in total. Never invent a file or a line range.\n"
        "- If the context does not contain the answer, say so in one sentence.\n\n"
        f"## Context\n{context}\n\n## Question\n{question}\n\n## Answer"
    )


def groq_generate(prompt: str) -> str:
    key = config.api_key()
    if not key:
        raise MissingApiKey("GROQ_API_KEY is not set. Add it to .env and restart the server.")
    import groq

    client = groq.Groq(api_key=key, max_retries=3, timeout=60)
    try:
        res = client.chat.completions.create(
            model=config.ANSWER_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_completion_tokens=1500,
            reasoning_effort="low",  # short, fast answers; the style rules do the rest
        )
    except groq.AuthenticationError:
        raise ModelError("Groq rejected the API key. Check GROQ_API_KEY in .env.", 401)
    except groq.NotFoundError:
        raise ModelError(f"Model '{config.ANSWER_MODEL}' is not available to this key. "
                         "Set CODESAGE_ANSWER_MODEL in .env to a model your Groq account can use.", 502)
    except groq.RateLimitError:
        raise ModelError("Groq rate limit reached. Wait a few seconds and ask again.", 429)
    except groq.APIConnectionError:
        raise ModelError("Could not reach Groq. Check your internet connection.", 503)
    except groq.APIStatusError as e:
        raise ModelError(f"Groq returned an error ({e.status_code}). Try again.", 502)
    return normalize_text(res.choices[0].message.content or "")


def parse_citations(text: str) -> list[dict]:
    seen, out = set(), []
    for m in CITE_RE.finditer(text):
        file = m.group(1).replace("\\", "/")
        while file.startswith("./"):
            file = file[2:]
        a = int(m.group(2))
        b = int(m.group(3)) if m.group(3) else a
        start, end = min(a, b), max(a, b)
        key = (file, start, end)
        if key in seen:
            continue
        seen.add(key)
        out.append({"file": file, "start": start, "end": end, "label": m.group(0)})
    return out


def verify_citations(citations: list[dict], retrieved: list[Retrieved]) -> list[dict]:
    """A citation is verified only if its file was retrieved and its range lies inside a retrieved chunk.

    A bare file name (``server.py``) is resolved to the retrieved path only when that is unambiguous.
    """
    files = {r.chunk.file for r in retrieved}
    for cit in citations:
        f = cit["file"]
        if f not in files:
            matches = {p for p in files if p.endswith("/" + f)}
            if len(matches) == 1:
                cit["file"] = f = matches.pop()
        cit["verified"] = any(
            r.chunk.file == f and r.chunk.start <= cit["start"] <= cit["end"] <= r.chunk.end
            for r in retrieved
        )
    return citations


def answer_question(question: str, retrieved: list[Retrieved],
                    generate: GenerateFn = groq_generate) -> dict:
    text = normalize_text(generate(build_prompt(question, retrieved)))
    cites = verify_citations(parse_citations(text), retrieved)
    return {"answer": text, "citations": cites}
