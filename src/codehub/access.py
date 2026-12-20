"""Exact-match grep and bounded file reading.

Policy: *what is indexed is what is exposed*. A file that is excluded by config,
too large, binary or matches the secret patterns is not in the index, and
therefore can be neither read nor grepped through the MCP server.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .indexer import decode
from .paths import UnsafePath, glob_match, safe_join

log = logging.getLogger("codehub.access")


PER_FILE_LIMIT = 20


class _RgCannotRun(Exception):
    """ripgrep stopped before searching (e.g. a Python regex it cannot parse)."""


@dataclass
class GrepHit:
    repo: str
    path: str
    line: int
    text: str


def _indexed_paths(conn: sqlite3.Connection, repo: str) -> set[str]:
    return {r["path"] for r in conn.execute("SELECT path FROM files WHERE repo=?", (repo,))}


def _rg_available() -> bool:
    return shutil.which("rg") is not None


def grep(conn: sqlite3.Connection, cfg: Config, pattern: str, *, repo: str | None = None,
         path_glob: str | None = None, regex: bool = False, case_sensitive: bool = False,
         max_results: int = 50, timeout: float = 15.0) -> tuple[list[GrepHit], bool]:
    """Return (hits, truncated)."""
    if not pattern or len(pattern) > 300:
        raise ValueError("pattern must be 1..300 characters")
    if regex:
        re.compile(pattern)  # validate early, raises re.error
    repos = [cfg.repo(repo)] if repo else cfg.repos
    hits: list[GrepHit] = []
    truncated = False
    for r in repos:
        allowed = _indexed_paths(conn, r.name)
        if not allowed:
            continue
        remaining = max_results - len(hits)
        if remaining <= 0:
            truncated = True
            break
        found = None
        if _rg_available():
            try:
                found, trunc = _grep_rg(r.name, r.path, pattern, allowed, path_glob, regex,
                                        case_sensitive, remaining, timeout)
            except _RgCannotRun:
                # The pattern already compiled with Python's re (validated above), so the
                # Python scan gives the semantics the caller asked for (e.g. look-ahead).
                found = None
        if found is None:
            found, trunc = _grep_py(r.name, r.path, pattern, allowed, path_glob, regex,
                                    case_sensitive, remaining)
        hits.extend(found)
        truncated = truncated or trunc
    return hits, truncated


def _grep_rg(repo: str, root: Path, pattern: str, allowed: set[str], path_glob: str | None,
             regex: bool, case_sensitive: bool, limit: int, timeout: float) -> tuple[list[GrepHit], bool]:
    cmd = ["rg", "--json", "--no-config", "--line-number", "--max-columns", "400",
           "--max-count", str(PER_FILE_LIMIT + 1), "--max-filesize", "2M"]
    cmd.append("--case-sensitive" if case_sensitive else "--ignore-case")
    if not regex:
        cmd.append("--fixed-strings")
    cmd += ["-e", pattern, "--", "."]
    try:
        proc = subprocess.run(cmd, cwd=root, capture_output=True, encoding="utf-8", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return [], True
    hits: list[GrepHit] = []
    truncated = False
    completed = False  # rg emits a "summary" event once the whole search has run
    hits_per_file: dict[str, int] = {}
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "summary":
            completed = True
        if ev.get("type") != "match":
            continue
        data = ev["data"]
        rel = data["path"].get("text", "")
        rel = Path(rel).as_posix()
        if rel not in allowed or (path_glob and not glob_match(rel, path_glob)):
            continue
        if hits_per_file.get(rel, 0) >= PER_FILE_LIMIT:
            truncated = True
            continue
        hits_per_file[rel] = hits_per_file.get(rel, 0) + 1
        text = data["lines"].get("text", "").rstrip("\n")
        hits.append(GrepHit(repo, rel, data["line_number"], text[:400]))
        if len(hits) >= limit:
            return hits, True
    if proc.returncode not in (0, 1):
        # Exit code 2 means "an error happened". When the search still finished (summary
        # event), the errors were per-file (e.g. permission denied): keep what was found.
        detail = (proc.stderr or "").strip().splitlines()[:1]
        if completed:
            log.warning("ripgrep skipped some files")
        elif regex:
            raise _RgCannotRun(detail[0] if detail else "ripgrep failed")
        else:
            raise ValueError("ripgrep could not complete the search")
    hits.sort(key=lambda h: (h.path, h.line))
    return hits, truncated


def _grep_py(repo: str, root: Path, pattern: str, allowed: set[str], path_glob: str | None,
             regex: bool, case_sensitive: bool, limit: int) -> tuple[list[GrepHit], bool]:
    flags = 0 if case_sensitive else re.IGNORECASE
    rx = re.compile(pattern if regex else re.escape(pattern), flags)
    hits: list[GrepHit] = []
    truncated = False
    for rel in sorted(allowed):
        if path_glob and not glob_match(rel, path_glob):
            continue
        try:
            path, _ = safe_join(root, rel)
            text = decode(path.read_bytes())
        except OSError:
            continue
        if text is None:
            continue
        count = 0
        for i, line in enumerate(text.splitlines(), start=1):
            if rx.search(line):
                if count == PER_FILE_LIMIT:
                    truncated = True
                    break
                count += 1
                hits.append(GrepHit(repo, rel, i, line[:400]))
                if len(hits) >= limit:
                    return hits, True
    return hits, truncated


def read_file(conn: sqlite3.Connection, cfg: Config, repo: str, path: str, *,
              start_line: int = 1, end_line: int | None = None) -> dict:
    r = cfg.repo(repo)
    _, rel = safe_join(r.path, path)
    row = conn.execute("SELECT s.body FROM files f LEFT JOIN snapshots s ON s.file_id=f.id "
                       "WHERE f.repo=? AND f.path=?", (repo, rel)).fetchone()
    if row is None:
        raise UnsafePath(f"{rel} is not in the index (excluded, binary, too large or does not exist)")
    text = row["body"]
    if text is None:
        raise ValueError("snapshot unavailable: run codehub index")
    lines = text.splitlines()
    total = len(lines)
    start = max(1, start_line)
    limit = cfg.server.max_read_lines
    end = min(total, end_line if end_line else start + limit - 1, start + limit - 1)
    sel = lines[start - 1 : end]
    width = len(str(end))
    numbered = "\n".join(f"{str(start + i).rjust(width)}| {l}" for i, l in enumerate(sel))
    return {"repo": repo, "path": rel, "start_line": start, "end_line": end,
            "total_lines": total, "truncated": end < total and (end_line is None or end < end_line),
            "content": numbered}


def list_files(conn: sqlite3.Connection, repo: str, *, prefix: str = "", path_glob: str | None = None,
               limit: int = 300) -> tuple[list[sqlite3.Row], int]:
    prefix = prefix.strip("/").replace("\\", "/")
    like = (prefix + "/%") if prefix else "%"
    rows = conn.execute(
        "SELECT path, lang, lines FROM files WHERE repo=? AND path LIKE ? ORDER BY path",
        (repo, like)).fetchall()
    if path_glob:
        rows = [r for r in rows if glob_match(r["path"], path_glob)]
    return rows[:limit], len(rows)
