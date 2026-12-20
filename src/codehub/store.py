"""SQLite storage: metadata tables + an FTS5 table for BM25 retrieval."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS repos (
    name        TEXT PRIMARY KEY,
    root        TEXT NOT NULL,
    description TEXT DEFAULT '',
    git_head    TEXT,
    git_branch  TEXT,
    indexed_at  TEXT,
    file_count  INTEGER DEFAULT 0,
    chunk_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS files (
    id      INTEGER PRIMARY KEY,
    repo    TEXT NOT NULL,
    path    TEXT NOT NULL,
    lang    TEXT,
    size    INTEGER,
    mtime   REAL,
    sha1    TEXT,
    lines   INTEGER,
    UNIQUE (repo, path)
);
CREATE INDEX IF NOT EXISTS files_repo ON files(repo);

CREATE TABLE IF NOT EXISTS snapshots (
    file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    flow TEXT
);
CREATE TABLE IF NOT EXISTS versions (
    repo TEXT PRIMARY KEY REFERENCES repos(name) ON DELETE CASCADE,
    generation TEXT NOT NULL,
    dirty INTEGER NOT NULL,
    chunk_lines INTEGER NOT NULL,
    overlap INTEGER NOT NULL,
    failed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS chunks (
    id         INTEGER PRIMARY KEY,
    file_id    INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    start_line INTEGER NOT NULL,
    end_line   INTEGER NOT NULL,
    symbols    TEXT DEFAULT '',
    content    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_file ON chunks(file_id);

CREATE TABLE IF NOT EXISTS symbols (
    id         INTEGER PRIMARY KEY,
    file_id    INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    name_lower TEXT NOT NULL,
    kind       TEXT,
    line       INTEGER,
    signature  TEXT
);
CREATE INDEX IF NOT EXISTS symbols_name ON symbols(name_lower);
CREATE INDEX IF NOT EXISTS symbols_file ON symbols(file_id);

-- rowid == chunks.id. Columns are pre-processed term strings (see textproc.py).
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    path_terms, symbol_terms, body_terms,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""


def connect(db_path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if readonly and db_path.exists():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False, timeout=30)
    else:
        conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")  # readers (server) never block the indexer
        conn.executescript(SCHEMA)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        conn.commit()
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn
