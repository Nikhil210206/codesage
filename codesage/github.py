"""Fetch a public GitHub repository as a zip, so a link can be used instead of an upload.

Only github.com links are accepted and only codeload.github.com is contacted, so a link
cannot be used to make the server fetch an arbitrary address.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

import httpx

from . import config

NAME = r"[A-Za-z0-9_.-]{1,100}"
_SHORT = re.compile(rf"^({NAME})/({NAME})$")
CODELOAD = "https://codeload.github.com"


class GithubError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def parse_github_url(text: str) -> tuple[str, str, str | None]:
    """Return (owner, repo, ref). Accepts https://github.com/o/r, .git, /tree/<branch>, or o/r."""
    text = (text or "").strip()
    if not text:
        raise GithubError("Paste a GitHub link, like https://github.com/owner/repo")
    m = _SHORT.match(text)
    if m:
        owner, repo, ref = m.group(1), m.group(2), None
    else:
        if "://" not in text:
            text = "https://" + text
        u = urlparse(text)
        if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in ("github.com", "www.github.com"):
            raise GithubError("Only github.com links are supported.")
        parts = [p for p in u.path.split("/") if p]
        if len(parts) < 2:
            raise GithubError("That link has no repository in it. Use https://github.com/owner/repo")
        owner, repo, ref = parts[0], parts[1], None
        if len(parts) >= 4 and parts[2] == "tree":
            ref = parts[3]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not re.fullmatch(NAME, owner) or not re.fullmatch(NAME, repo) or repo in (".", ".."):
        raise GithubError("That does not look like a valid GitHub repository link.")
    if ref is not None and not re.fullmatch(r"[A-Za-z0-9_.\-]{1,200}", ref):
        raise GithubError("That branch name is not supported. Use the default branch or a simple branch name.")
    return owner, repo, ref


def fetch_repo_zip(owner: str, repo: str, ref: str | None = None) -> bytes:
    url = f"{CODELOAD}/{owner}/{repo}/zip/{ref or 'HEAD'}"
    data = bytearray()
    try:
        with httpx.stream("GET", url, follow_redirects=False, timeout=30.0) as r:
            if r.status_code == 404:
                raise GithubError(f"Could not find {owner}/{repo}" + (f" at '{ref}'" if ref else "")
                                  + ". It may be private or misspelled; only public repos work.", 404)
            if r.status_code != 200:
                raise GithubError(f"GitHub returned an error ({r.status_code}). Try again in a moment.", 502)
            for part in r.iter_bytes():
                data += part
                if len(data) > config.MAX_ZIP_BYTES:
                    raise GithubError(f"{owner}/{repo} is larger than {config.MAX_ZIP_BYTES // (1024 * 1024)} MB.", 413)
    except httpx.HTTPError as e:
        raise GithubError(f"Could not reach GitHub ({e.__class__.__name__}).", 503)
    return bytes(data)
