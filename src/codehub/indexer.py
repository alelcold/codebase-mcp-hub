"""Incremental indexer: repo files -> chunks + symbols + FTS5 rows."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import textproc
from .chunker import chunk_file, detect_language
from .config import Config, RepoConfig
from .paths import any_match, is_secret, safe_join
from .flows import parse_flow
from .store import connect

log = logging.getLogger("codehub.indexer")


@dataclass
class RepoStats:
    repo: str
    scanned: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    skipped: int = 0
    chunks: int = 0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"[{self.repo}] scanned={self.scanned} added={self.added} updated={self.updated} "
                f"unchanged={self.unchanged} removed={self.removed} skipped={self.skipped} "
                f"chunks={self.chunks} time={self.seconds:.1f}s"
                + (f" errors={len(self.errors)}" if self.errors else ""))


def _git(root: Path, *args: str, timeout: int = 60) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, encoding='utf-8',
                           timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def list_candidate_files(repo: RepoConfig, exclude: list[str]) -> list[str]:
    """Repo-relative POSIX paths to consider. Uses git when available (honours .gitignore)."""
    root = repo.path
    rels: list[str]
    out = _git(root, "ls-files", "-co", "--exclude-standard", "-z") if (root / ".git").exists() else None
    if out is None and (root / ".git").exists():
        raise OSError("git ls-files failed")
    if out is not None:
        rels = [p for p in out.split("\0") if p]
    else:
        rels = []
        def raise_walk_error(exc):
            raise exc

        for dirpath, dirnames, filenames in os.walk(root, onerror=raise_walk_error):
            rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
            rel_dir = "" if rel_dir == "." else rel_dir + "/"
            # prune excluded directories early (big win for node_modules / Library)
            dirnames[:] = [d for d in dirnames
                           if not any_match(f"{rel_dir}{d}/_", exclude + repo.exclude)
                           and not d.startswith(".git")]
            rels.extend(rel_dir + f for f in filenames)

    result = []
    for rel in rels:
        if is_secret(rel):
            continue
        if not any_match(rel, repo.include):
            continue
        if any_match(rel, exclude) or any_match(rel, repo.exclude):
            continue
        if detect_language(rel) is None:
            continue
        result.append(rel)
    return sorted(result)


def decode(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return None  # binary
    for enc in ("utf-8-sig", "cp950"):  # cp950 = Big5 (legacy Traditional Chinese files)
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _delete_file_rows(conn: sqlite3.Connection, file_id: int) -> None:
    conn.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE file_id=?)", (file_id,))
    conn.execute("DELETE FROM chunks WHERE file_id=?", (file_id,))
    conn.execute("DELETE FROM symbols WHERE file_id=?", (file_id,))


def _index_text(conn: sqlite3.Connection, file_id: int, rel: str, lang: str, text: str,
                cfg: Config) -> int:
    flow = parse_flow(rel, text)
    conn.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?,?)",
                 (file_id, text, json.dumps(flow, ensure_ascii=False) if flow else None))
    chunks, symbols = chunk_file(text, lang, chunk_lines=cfg.index.chunk_lines,
                                 overlap=cfg.index.chunk_overlap, min_lines=0 if flow else 8)
    path_terms = textproc.term_string(rel)
    if flow:
        path_terms += " " + textproc.term_string(" ".join(flow.values()))
    for ch in chunks:
        cur = conn.execute(
            "INSERT INTO chunks(file_id, start_line, end_line, symbols, content) VALUES (?,?,?,?,?)",
            (file_id, ch.start_line, ch.end_line, "\t".join(ch.symbols), ch.content))
        conn.execute(
            "INSERT INTO chunks_fts(rowid, path_terms, symbol_terms, body_terms) VALUES (?,?,?,?)",
            (cur.lastrowid, path_terms, textproc.term_string(" ".join(ch.symbols)),
             textproc.term_string(ch.content)))
    conn.executemany(
        "INSERT INTO symbols(file_id, name, name_lower, kind, line, signature) VALUES (?,?,?,?,?,?)",
        [(file_id, s.name, s.name.lower(), s.kind, s.line, s.signature) for s in symbols])
    return len(chunks)


def _build_repo(conn: sqlite3.Connection, cfg: Config, repo: RepoConfig, *, full: bool = False) -> RepoStats:
    t0 = time.monotonic()
    st = RepoStats(repo=repo.name)
    if not repo.path.is_dir():
        st.errors.append(f"path not found: {repo.path}")
        return st

    if repo.git_pull and (repo.path / ".git").exists():
        if _git(repo.path, "pull", "--ff-only", "--quiet", timeout=180) is None:
            st.errors.append("git pull --ff-only failed (kept current working tree)")
            return st

    conn.execute("BEGIN IMMEDIATE")
    head_before = _git(repo.path, "rev-parse", "HEAD")
    dirty_before = not head_before or _git(repo.path, "status", "--porcelain", "-uall") != ""
    previous = conn.execute(
        "SELECT chunk_lines, overlap FROM versions WHERE repo=?", (repo.name,)
    ).fetchone()
    if previous is None or tuple(previous) != (cfg.index.chunk_lines, cfg.index.chunk_overlap):
        full = True

    existing = {row["path"]: row for row in conn.execute(
        "SELECT id, path, sha1 FROM files WHERE repo=?", (repo.name,))}
    if full:
        for row in existing.values():
            _delete_file_rows(conn, row["id"])
        conn.execute("DELETE FROM files WHERE repo=?", (repo.name,))
        existing = {}

    max_bytes = cfg.index.max_file_kb * 1024
    seen: set[str] = set()
    for rel in list_candidate_files(repo, cfg.index.exclude):
        st.scanned += 1
        abs_path, _ = safe_join(repo.path, rel)
        try:
            stat = abs_path.stat()
        except FileNotFoundError:
            continue
        if not abs_path.is_file() or stat.st_size > max_bytes:
            st.skipped += 1
            continue
        seen.add(rel)
        old = existing.get(rel)
        try:
            data = abs_path.read_bytes()
        except OSError as e:
            st.errors.append(f"{rel}: {e}")
            seen.discard(rel)
            continue
        sha1 = hashlib.sha1(data).hexdigest()
        if old is not None and old["sha1"] == sha1:
            conn.execute("UPDATE files SET mtime=?, size=? WHERE id=?", (stat.st_mtime, stat.st_size, old["id"]))
            st.unchanged += 1
            continue
        text = decode(data)
        if text is None:
            st.skipped += 1
            seen.discard(rel)
            continue
        lang = detect_language(rel) or "text"
        n_lines = text.count("\n") + (0 if text.endswith("\n") else 1)
        if old is not None:
            _delete_file_rows(conn, old["id"])
            conn.execute("UPDATE files SET lang=?, size=?, mtime=?, sha1=?, lines=? WHERE id=?",
                         (lang, stat.st_size, stat.st_mtime, sha1, n_lines, old["id"]))
            file_id = old["id"]
            st.updated += 1
        else:
            cur = conn.execute(
                "INSERT INTO files(repo, path, lang, size, mtime, sha1, lines) VALUES (?,?,?,?,?,?,?)",
                (repo.name, rel, lang, stat.st_size, stat.st_mtime, sha1, n_lines))
            file_id = cur.lastrowid
            st.added += 1
        st.chunks += _index_text(conn, file_id, rel, lang, text, cfg)

    for rel, row in existing.items():
        if rel not in seen:
            _delete_file_rows(conn, row["id"])
            conn.execute("DELETE FROM files WHERE id=?", (row["id"],))
            st.removed += 1

    head_after = _git(repo.path, "rev-parse", "HEAD")
    if head_after != head_before:
        raise ValueError("HEAD changed during indexing")
    head = (head_after or "").strip() or None
    dirty = dirty_before or _git(repo.path, "status", "--porcelain", "-uall") != ""
    branch = (_git(repo.path, "rev-parse", "--abbrev-ref", "HEAD") or "").strip() or None
    counts = conn.execute(
        "SELECT COUNT(DISTINCT f.id) AS files, COUNT(c.id) AS chunks FROM files f "
        "LEFT JOIN chunks c ON c.file_id=f.id WHERE f.repo=?", (repo.name,)).fetchone()
    conn.execute(
        "INSERT INTO repos(name, root, description, git_head, git_branch, indexed_at, file_count, chunk_count) "
        "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET root=excluded.root, "
        "description=excluded.description, git_head=excluded.git_head, git_branch=excluded.git_branch, "
        "indexed_at=excluded.indexed_at, file_count=excluded.file_count, chunk_count=excluded.chunk_count",
        (repo.name, str(repo.path), repo.description, head, branch,
         datetime.now(timezone.utc).isoformat(timespec="seconds"), counts["files"], counts["chunks"]))
    digest = hashlib.sha256()
    digest.update(json.dumps([repo.name, head, branch, dirty, cfg.index.chunk_lines, cfg.index.chunk_overlap]).encode())
    for row in conn.execute("SELECT path,sha1 FROM files WHERE repo=? ORDER BY path", (repo.name,)):
        digest.update(json.dumps(list(row)).encode())
    conn.execute("INSERT OR REPLACE INTO versions VALUES (?,?,?,?,?,0)",
                 (repo.name, digest.hexdigest(), dirty, cfg.index.chunk_lines, cfg.index.chunk_overlap))
    st.seconds = time.monotonic() - t0
    return st


def index_repo(conn: sqlite3.Connection, cfg: Config, repo: RepoConfig, *, full: bool = False) -> RepoStats:
    try:
        stats = _build_repo(conn, cfg, repo, full=full)
    except (OSError, ValueError, sqlite3.Error) as exc:
        stats = RepoStats(repo=repo.name, errors=[str(exc)])
    if stats.errors:
        conn.rollback()
        conn.execute("UPDATE versions SET failed=1 WHERE repo=?", (repo.name,))
    conn.commit()
    return stats


def prune_removed_repos(conn: sqlite3.Connection, cfg: Config) -> list[str]:
    configured = {r.name for r in cfg.repos}
    gone = [row["name"] for row in conn.execute("SELECT name FROM repos") if row["name"] not in configured]
    for name in gone:
        for row in conn.execute("SELECT id FROM files WHERE repo=?", (name,)).fetchall():
            _delete_file_rows(conn, row["id"])
        conn.execute("DELETE FROM files WHERE repo=?", (name,))
        conn.execute("DELETE FROM repos WHERE name=?", (name,))
    conn.commit()
    return gone


def index_all(cfg: Config, *, repo_name: str | None = None, full: bool = False) -> list[RepoStats]:
    conn = connect(cfg.db_path)
    try:
        repos = [cfg.repo(repo_name)] if repo_name else cfg.repos
        stats = [index_repo(conn, cfg, r, full=full) for r in repos]
        if not repo_name:
            prune_removed_repos(conn, cfg)
        conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")
        conn.commit()
        return stats
    finally:
        conn.close()
