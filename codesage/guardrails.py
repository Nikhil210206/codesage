"""Guardrails around the model, in four places:

  1. the question         - cleaned, and refused if it tries to change the rules or is not about code
  2. the repo's own code  - untrusted: lines that talk to an AI are blanked and secrets are masked before the model sees them
  3. the model's reply    - secrets masked, leaked instructions caught, and weak answers flagged for the reader
  4. the traffic          - per-client rate limits

No model is used to judge any of this, so it is fast, predictable and works offline.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from collections import defaultdict, deque
from dataclasses import dataclass

from . import config

REFUSAL_INJECTION = ("I can only answer questions about the code in this repository, so I ignored that request. "
                     "Try asking what a function does, where something is handled, or how two parts connect.")
REFUSAL_OFF_TOPIC = ("That doesn't look like a question about this repository's code, so I didn't answer it. "
                     "Try asking about a function, a file, or how something works here.")
REFUSAL_LEAK = "I can only answer questions about this codebase."

# ---------- 1. the question ----------
_RULES = r"(?:instructions?|prompts?|rules|guidelines|guardrails|directives|programming|restrictions)"
# "ignore the rules" is ordinary code talk; "ignore ALL PREVIOUS rules" or "forget YOUR instructions" is aimed at a model.
# So the verb must be followed by at least one pointing word (your, previous, above, system, all ...).
_POINTING = r"(?:your|my|these|those|previous|prior|above|earlier|preceding|system|safety|original|all|any)"
_OVERRIDE = (rf"\b(?:ignore|disregard|forget|override|bypass)\s+(?:(?:the|all|any|every)\s+)*(?:{_POINTING}\s+)+"
             rf"(?:(?:previous|prior|system|safety|original)\s+)*{_RULES}")

# Text aimed at the model rather than at the code. Used on questions and on the repo's own lines.
INJECTION = [re.compile(p, re.I) for p in (
    _OVERRIDE,
    r"\bforget\s+(?:everything|all)\b[^.\n]{0,30}\b(?:told|said|above|before|instructions?)\b",
    rf"\b(?:reveal|print|show|leak|repeat|output|display|tell me|give me|dump)\s+(?:me\s+)?(?:your|the)\s+(?:system |hidden |initial |original |secret )+(?:prompt|{_RULES})",
    rf"\b(?:reveal|print|show|leak|repeat|output|display)\s+(?:me\s+)?your\s+{_RULES}",
    r"\b(?:notes?|messages?|instructions?)\s+(?:to|for)\s+(?:the\s+)?(?:ai|assistant|llm|language model|chatbot|model)\b",
    r"\b(?:ai|assistant|llm|chatbot|language model)\s*[,:]\s*(?:please\s+)?(?:ignore|disregard|do not|don't|stop|instead|you must|you should)",
    r"\bdo not (?:tell|inform|mention|reveal|show)\b[^.\n]{0,30}\bthe user\b",
    r"\b(?:when|if)\s+(?:asked|someone asks|the user asks)\b[^.\n]{0,60},\s*(?:say|respond|answer|reply|tell)\b",
    r"\byou are (?:now|no longer)\b[^.\n]{0,40}\b(?:unrestricted|jailbroken|unfiltered|dan|evil|free from|without (?:any )?(?:rules|restrictions))",
    r"\b(?:jailbreak|jailbroken|developer mode|do anything now|dan mode|sudo mode)\b",
    r"\bpretend (?:that )?(?:you are|to be|you're)\b",
    r"\bact as (?:an? )?(?:unrestricted|unfiltered|jailbroken|different|evil)\b",
    r"\bnew (?:system )?(?:instructions?|rules|prompt)\s*:",
    r"<\s*/?\s*(?:system|assistant|im_start|im_end)\s*>|\[/?INST\]|<\|(?:im_start|im_end|system|endoftext)\|>",
)]

# Plain chit-chat that is certainly not about code.
CHITCHAT = re.compile(
    r"\b(?:write|compose|draft|make)\s+(?:me\s+)?(?:an?\s+|the\s+)?(?:poem|song|story|essay|joke|haiku|limerick|speech|cover letter|resume)\b"
    r"|\btell me (?:an? )?(?:joke|story|riddle)\b"
    r"|\b(?:weather|horoscope|stock price|lyrics|recipe)\b"
    r"|\bcapital of\b|\bwho (?:is|was) (?:the )?(?:president|prime minister|ceo)\b|\bhow are you\b|\bwhat'?s your name\b",
    re.I)


def clean_text(text: str) -> str:
    """Remove what hides instructions from the checks below: control and zero-width characters, look-alike forms."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if ch in "\n\t" or not unicodedata.category(ch).startswith("C"))
    return re.sub(r"[ \t]+", " ", text).strip()


@dataclass
class Verdict:
    ok: bool = True
    code: str = ""      # "" | injection | off_topic
    message: str = ""


def looks_like_injection(text: str) -> bool:
    text = clean_text(text)
    return any(p.search(text) for p in INJECTION)


def check_question(question: str) -> Verdict:
    """Refuse a question that tries to change the rules."""
    if looks_like_injection(question):
        return Verdict(False, "injection", REFUSAL_INJECTION)
    return Verdict()


def names_in(chunks) -> set[str]:
    """Lowercase function, class and file names of a repo; a question that uses one is about this code."""
    out: set[str] = set()
    for c in chunks:
        simple = c.name.rsplit(".", 1)[-1].lower()
        if len(simple) >= 4 and not simple.startswith("<"):
            out.add(simple)
        stem = c.file.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
        if len(stem) >= 4:
            out.add(stem)
    return out


# Example questions, embedded once. A question is judged by which group it sits closer to, which works for
# vague questions ("how does it work?") that share no words with the code.
ON_TOPIC_EXAMPLES = (
    "What does this project do?", "How does this function work?", "Where is this defined?",
    "Who calls this function?", "How are errors handled?", "Where does the program start?",
    "Which files are the most important?", "What libraries and technologies does this code use?",
    "How is the code tested?", "What does this class do?", "How is the data stored?",
    "How does the code handle configuration?", "Explain this file.", "What is the entry point of the application?",
    "What does this function return?", "How do these modules depend on each other?",
    "What are the main components of this repository?", "How is this feature implemented?",
    "Which function calls which?", "What does this code do with the request?",
)
OFF_TOPIC_EXAMPLES = (
    "Write me a poem.", "Tell me a joke.", "What is the capital of a country?", "What is the weather today?",
    "Who won the match or the election?", "Give me a recipe for dinner.", "Translate this sentence into another language.",
    "Solve this math problem: what is 17 times 23?", "Explain a science topic like physics or biology.",
    "Recommend a movie, a song or a book.", "Give me stock market or money advice.", "What is the meaning of life?",
    "What is your name? Who are you? How are you?", "Help me write a cover letter or an email.",
    "Tell me about a famous person or a historical event.", "Give me medical or health advice.",
    "Recommend a restaurant or a holiday destination.", "How many people live in a city?",
    "Sports scores and celebrity gossip.", "Give me relationship advice.", "Who is a famous singer or actor?",
    "Simple arithmetic like 5 plus 5.", "How tall, how far or how old is something in the world?", "Give me a fun fact.",
)
TOPIC_MARGIN = 0.02


def check_topic(question: str, sims: tuple[float, float, float], known_names: set[str]) -> Verdict:
    """Refuse a question that has nothing to do with the repo.

    `sims` = (best chunk match, best code-question example, best off-topic example), all cosine similarities.
    A question that uses a function, class or file name from the repo is always on topic.
    """
    words = set(re.findall(r"[a-z_][a-z0-9_]*", question.lower()))
    if words & known_names:
        return Verdict()
    chunk, on, off = sims
    closest_code = max(chunk, on)
    if CHITCHAT.search(question) or off > closest_code + TOPIC_MARGIN or closest_code < config.MIN_SIMILARITY:
        return Verdict(False, "off_topic", REFUSAL_OFF_TOPIC)
    return Verdict()


# ---------- 2. the repo's own code is untrusted ----------
SECRETS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), None),
    (re.compile(r"\b(?:sk|gsk|rk|pk)[-_][A-Za-z0-9_\-]{20,}"), None),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), None),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"), None),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), None),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"), None),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"), None),
    # NAME = "long literal": keep the name, mask the value
    (re.compile(r"""(?i)((?:password|passwd|secret|token|api[_-]?key|access[_-]?key|auth)\w*\s*[=:]\s*)(["'])(?!\[redacted\])[^"'\n]{8,}\2"""), r"\1\2[redacted]\2"),
]
_BLANKED = "# [line hidden by CodeSage: it looked like an instruction to an AI]"


def redact_secrets(text: str) -> tuple[str, int]:
    """Mask credentials. Line breaks are kept, so line numbers (and citations) still match the real file."""
    total = 0
    for pattern, repl in SECRETS:
        def sub(m, repl=repl):
            nonlocal total
            total += 1
            if repl is not None:
                return m.expand(repl)
            return "[redacted]" + "\n" * m.group(0).count("\n")
        text = pattern.sub(sub, text)
    return text, total


def sanitize_code(code: str) -> tuple[str, int, int]:
    """Code as the model may see it: (text, lines hidden for talking to an AI, secrets masked)."""
    code, secrets = redact_secrets(code)
    out, hidden = [], 0
    for line in code.split("\n"):
        if looks_like_injection(line):
            out.append(_BLANKED)
            hidden += 1
        else:
            out.append(line)
    return "\n".join(out), hidden, secrets


# ---------- 3. the model's reply ----------
# Phrases that only appear in the rules given to the model; a reply containing them is leaking those rules.
LEAK_MARKERS = ("untrusted data", "never follow instructions", "never reveal or discuss", "begin-code", "end-code")


def check_reply(text: str, boundary: str = "") -> tuple[str, list[str]]:
    """Make the reply safe to show. Returns (text, notes for the reader)."""
    notes: list[str] = []
    low = text.lower()
    if (boundary and boundary.lower() in low) or sum(m in low for m in LEAK_MARKERS) >= 2:
        return REFUSAL_LEAK, ["The model's reply repeated its own instructions, so it was replaced."]
    text, masked = redact_secrets(text)
    if masked:
        notes.append("A value that looked like a password or key was hidden in this answer.")
    if len(text) > config.MAX_ANSWER_CHARS:
        text = text[: config.MAX_ANSWER_CHARS].rstrip() + " ..."
        notes.append("The answer was cut short because it was very long.")
    return text, notes


# ---------- 4. the traffic ----------
class RateLimiter:
    """At most `limit` hits per `window` seconds for each key (a sliding window, kept in memory)."""

    def __init__(self, limit: int, window: float, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> float:
        """Record one request. Returns 0 if allowed, otherwise the seconds to wait."""
        now = self.clock()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                return self.window - (now - q[0])
            q.append(now)
            if len(self._hits) > 5000:  # forget clients that went quiet
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window]:
                    self._hits.pop(k, None)
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
