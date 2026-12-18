"""Prompt building, Groq call, citation extraction and verification."""
from __future__ import annotations

import re
from typing import Callable

from . import config
from .index import MissingApiKey
from .retrieve import Retrieved

CITE_RE = re.compile(r"\[([\w./\\\-]+\.py):(\d+)(?:\s*-\s*(\d+))?\]")

GenerateFn = Callable[[str], str]


def build_prompt(question: str, retrieved: list[Retrieved]) -> str:
    blocks = []
    per_chunk = max(800, min(config.MAX_CHUNK_CHARS, config.MAX_PROMPT_CHARS // max(1, len(retrieved))))
    for r in retrieved:
        c = r.chunk
        code = c.code if len(c.code) <= per_chunk else c.code[:per_chunk] + "\n# ...truncated"
        blocks.append(f"### [{c.file}:{c.start}-{c.end}] {c.name} ({c.kind})\n```python\n{code}\n```")
    context = "\n\n".join(blocks)
    return (
        "You are CodeSage, an assistant that answers questions about a Python codebase.\n"
        "Use ONLY the code context below. If the context does not contain the answer, say so.\n"
        "Cite every claim with the exact label format [path/file.py:START-END] taken from the "
        "context headers. Never invent a file or line range.\n\n"
        f"## Context\n{context}\n\n## Question\n{question}\n\n## Answer"
    )


def groq_generate(prompt: str) -> str:
    key = config.api_key()
    if not key:
        raise MissingApiKey("GROQ_API_KEY is not set. Add it to .env and restart the server.")
    from groq import Groq

    client = Groq(api_key=key)
    res = client.chat.completions.create(
        model=config.ANSWER_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
    )
    return res.choices[0].message.content or ""


def parse_citations(text: str) -> list[dict]:
    seen, out = set(), []
    for m in CITE_RE.finditer(text):
        file = m.group(1).replace("\\", "/")
        start = int(m.group(2))
        end = int(m.group(3)) if m.group(3) else start
        key = (file, start, end)
        if key in seen:
            continue
        seen.add(key)
        out.append({"file": file, "start": start, "end": end, "label": m.group(0)})
    return out


def verify_citations(citations: list[dict], retrieved: list[Retrieved]) -> list[dict]:
    """A citation is verified only if its file was retrieved and its range lies inside a retrieved chunk."""
    for cit in citations:
        cit["verified"] = any(
            r.chunk.file == cit["file"] and r.chunk.start <= cit["start"] <= cit["end"] <= r.chunk.end
            for r in retrieved
        )
    return citations


def answer_question(question: str, retrieved: list[Retrieved],
                    generate: GenerateFn = groq_generate) -> dict:
    text = generate(build_prompt(question, retrieved))
    cites = verify_citations(parse_citations(text), retrieved)
    return {"answer": text, "citations": cites}
