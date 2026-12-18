"""Safe zip extraction: reject path traversal / symlinks, enforce size limits."""
from __future__ import annotations

import hashlib
import io
import shutil
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from . import config, languages


class IngestError(ValueError):
    """Raised when an uploaded archive is unsafe or too large."""


@dataclass
class IngestResult:
    repo_id: str
    src_dir: str
    files: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _language_list() -> str:
    names = languages.names()
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def repo_id_for(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _check_name(name: str) -> PurePosixPath:
    norm = name.replace("\\", "/")
    p = PurePosixPath(norm)
    if norm.startswith("/") or (len(norm) > 1 and norm[1] == ":"):
        raise IngestError(f"absolute path in archive: {name!r}")
    if ".." in p.parts:
        raise IngestError(f"path traversal in archive: {name!r}")
    return p


def safe_extract(data: bytes, cache_dir=None) -> IngestResult:
    """Validate and extract the source files (any supported language) from a zip into .cache/<id>/src/."""
    cache_dir = cache_dir or config.CACHE_DIR
    if len(data) > config.MAX_ZIP_BYTES:
        raise IngestError("zip exceeds 50 MB limit")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise IngestError("not a valid zip file") from e

    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > config.MAX_FILES:
        raise IngestError(f"archive has more than {config.MAX_FILES} files")

    # Validate everything first so a bad archive writes nothing.
    wanted: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
    skipped: list[str] = []
    # A zip with a single top-level folder (GitHub's "repo-main/" wrapper) is shown without it.
    all_parts = [_check_name(i.filename).parts for i in infos]
    strip_root = bool(all_parts) and len({parts[0] for parts in all_parts}) == 1 and all(len(parts) > 1 for parts in all_parts)
    for info in infos:
        p = _check_name(info.filename)
        if strip_root:
            p = PurePosixPath(*p.parts[1:])
        if _is_symlink(info):
            raise IngestError(f"symlink in archive: {info.filename!r}")
        if any(part in config.SKIP_DIRS for part in p.parts[:-1]):
            continue
        if not languages.supported(str(p)):
            continue
        if info.file_size > config.MAX_FILE_BYTES:
            skipped.append(f"{p} (over 1 MB)")
            continue
        wanted.append((info, p))

    rid = repo_id_for(data)
    root = cache_dir / rid
    src = root / "src"
    if src.exists():
        shutil.rmtree(src)
    src.mkdir(parents=True)

    files: list[str] = []
    total = 0
    for info, p in wanted:
        total += info.file_size
        if total > config.MAX_ZIP_BYTES * 2:
            raise IngestError("uncompressed content too large")
        dest = (src / p).resolve()
        if src.resolve() not in dest.parents:
            raise IngestError(f"unsafe destination for {info.filename!r}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as fh:
            dest.write_bytes(fh.read(config.MAX_FILE_BYTES + 1)[: config.MAX_FILE_BYTES])
        files.append(str(p))

    if not files:
        raise IngestError(f"no source files found in the archive. CodeSage reads {_language_list()}.")
    return IngestResult(repo_id=rid, src_dir=str(src), files=sorted(files), skipped=skipped)
