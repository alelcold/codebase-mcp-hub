"""Glob matching and path-safety helpers."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path, PurePosixPath

from .config import SECRET_PATTERNS


@lru_cache(maxsize=1024)
def _glob_regex(pattern: str, ignore_case: bool) -> re.Pattern[str]:
    """Translate a gitignore-ish glob (``**``, ``*``, ``?``, ``[..]``) to a regex.

    Patterns are matched against the *repo-relative* POSIX path. A pattern with
    no ``/`` matches the basename at any depth (``*.ts`` == ``**/*.ts``).
    """
    pat = pattern.strip().lstrip("/")
    if "/" not in pat:
        pat = "**/" + pat
    i, out = 0, []
    while i < len(pat):
        c = pat[i]
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = pat.find("]", i + 1)
            if j == -1:
                out.append(re.escape(c))
                i += 1
            else:
                body = pat[i + 1 : j].replace("\\", "\\\\")
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append(f"[{body}]")
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    flags = re.IGNORECASE if ignore_case else 0
    return re.compile("^" + "".join(out) + "$", flags)


def glob_match(path: str, pattern: str, *, ignore_case: bool = False) -> bool:
    return bool(_glob_regex(pattern, ignore_case).match(path))


def any_match(path: str, patterns: list[str], *, ignore_case: bool = False) -> bool:
    return any(glob_match(path, p, ignore_case=ignore_case) for p in patterns)


def is_secret(rel_path: str) -> bool:
    # Case-insensitive: macOS file systems are case-insensitive by default.
    return any_match(rel_path, SECRET_PATTERNS, ignore_case=True)


class UnsafePath(ValueError):
    pass


def safe_join(root: Path, rel_path: str) -> tuple[Path, str]:
    """Resolve ``rel_path`` under ``root``; reject traversal, absolute paths and secrets.

    Returns (absolute path, normalised repo-relative POSIX path).
    """
    if not rel_path or "\x00" in rel_path:
        raise UnsafePath("empty or invalid path")
    rel = rel_path.replace("\\", "/").strip()
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        raise UnsafePath("absolute paths are not allowed; use a repo-relative path")
    parts = PurePosixPath(rel).parts
    if any(p == ".." for p in parts):
        raise UnsafePath("'..' is not allowed")
    norm = "/".join(p for p in parts if p not in ("", "."))
    if is_secret(norm):
        raise UnsafePath("this file is blocked by the secret-file policy")
    root_resolved = root.resolve()
    target = (root_resolved / norm).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as e:  # symlink escaping the repo
        raise UnsafePath("path resolves outside the repository") from e
    return target, norm
