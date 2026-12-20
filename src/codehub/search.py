"""Retrieval: FTS5 BM25 candidates + light, explainable re-ranking.

Score pipeline (all lexical, no embeddings):
  1. FTS5 ``bm25()`` with column weights (path, symbols, body)
  2. bonus for an identifier typed in the query that is *defined* in the chunk
  3. bonus for query-term coverage (how many distinct query terms the chunk has)
  4. bonus for query terms in the file path (``streamable_http_manager.py``)
  5. diversity: at most ``per_file`` chunks from one file
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from . import textproc
from .paths import glob_match

# bm25 column weights: path_terms, symbol_terms, body_terms
BM25_WEIGHTS = (2.0, 6.0, 1.0)


@dataclass
class Hit:
    chunk_id: int
    repo: str
    path: str
    lang: str
    start_line: int
    end_line: int
    symbols: list[str]
    content: str
    score: float
    matched_terms: list[str]

    def snippet(self, query_terms: list[str], max_lines: int = 60) -> tuple[int, str]:
        """Return (first line number, numbered snippet) focused on the densest match area."""
        lines = self.content.splitlines()
        if len(lines) <= max_lines:
            start = 0
        else:
            qt = set(query_terms)
            scores = [len(qt.intersection(textproc.terms(l))) for l in lines]
            window = max_lines
            run = sum(scores[:window])
            best, best_i = run, 0
            for i in range(1, len(lines) - window + 1):
                run += scores[i + window - 1] - scores[i - 1]
                if run > best:
                    best, best_i = run, i
            start = best_i
        sel = lines[start : start + max_lines]
        first = self.start_line + start
        width = len(str(first + len(sel)))
        body = "\n".join(f"{str(first + i).rjust(width)}| {l}" for i, l in enumerate(sel))
        return first, body


def search(conn: sqlite3.Connection, query: str, *, repo: str | None = None,
           language: str | None = None, path_glob: str | None = None,
           top_k: int = 8, per_file: int = 2, scope: str | None = None) -> tuple[list[Hit], list[str]]:
    match = textproc.fts_query(query)
    qterms = textproc.query_terms(query)
    if match is None:
        return [], qterms

    sql = [
        "SELECT c.id, f.repo, f.path, f.lang, c.start_line, c.end_line, c.symbols, c.content,",
        f"       bm25(chunks_fts, {BM25_WEIGHTS[0]}, {BM25_WEIGHTS[1]}, {BM25_WEIGHTS[2]}) AS rank,",
        "       chunks_fts.path_terms AS path_terms,",
        "       chunks_fts.path_terms || ' ' || chunks_fts.symbol_terms || ' ' || chunks_fts.body_terms AS all_terms",
        "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN files f ON f.id = c.file_id",
        "WHERE chunks_fts MATCH ?",
    ]
    params: list[object] = [match]
    if repo:
        sql.append("AND f.repo = ?")
        params.append(repo)
    if scope == "flow":
        sql.append("AND f.id IN (SELECT file_id FROM snapshots WHERE flow IS NOT NULL)")
    elif scope == "docs":
        sql.append("AND f.lang IN ('markdown', 'text')")
    elif scope == "code":
        sql.append("AND f.lang NOT IN ('markdown', 'text')")
    if language:
        sql.append("AND f.lang = ?")
        params.append(language.lower())
    sql.append("ORDER BY rank LIMIT ?")
    params.append(max(50, top_k * 10))

    typed_idents = {i.lower() for i in textproc.identifiers_in(query)}
    hits: list[Hit] = []
    for row in conn.execute("\n".join(sql), params):
        if path_glob and not glob_match(row["path"], path_glob):
            continue
        chunk_terms = set(row["all_terms"].split())
        matched = [t for t in qterms if t in chunk_terms]
        coverage = len(matched) / max(1, len(qterms))
        path_terms = set(row["path_terms"].split())
        path_cov = sum(t in path_terms for t in qterms) / max(1, len(qterms))
        syms = row["symbols"].split("\t") if row["symbols"] else []
        exact_def = any(s.lower() in typed_idents for s in syms)
        score = -row["rank"]  # FTS5 bm25: smaller (more negative) = better
        score *= (1.0 + 0.8 * coverage) * (1.0 + 0.6 * path_cov) * (1.6 if exact_def else 1.0)
        hits.append(Hit(row["id"], row["repo"], row["path"], row["lang"], row["start_line"],
                        row["end_line"], syms, row["content"], score, matched))

    hits.sort(key=lambda h: h.score, reverse=True)
    per: dict[tuple[str, str], int] = {}
    out: list[Hit] = []
    for h in hits:
        key = (h.repo, h.path)
        if per.get(key, 0) >= per_file:
            continue
        per[key] = per.get(key, 0) + 1
        out.append(h)
        if len(out) >= top_k:
            break
    return out, qterms


def find_symbols(conn: sqlite3.Connection, name: str, *, repo: str | None = None,
                 kind: str | None = None, exact: bool = False, limit: int = 30) -> list[sqlite3.Row]:
    sql = ["SELECT s.name, s.kind, s.line, s.signature, f.repo, f.path FROM symbols s",
           "JOIN files f ON f.id = s.file_id WHERE"]
    params: list[object] = []
    if exact:
        sql.append("s.name_lower = ?")
        params.append(name.lower())
    else:
        sql.append("s.name_lower LIKE ? ESCAPE '\\'")
        esc = name.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.append(f"%{esc}%")
    if repo:
        sql.append("AND f.repo = ?")
        params.append(repo)
    if kind:
        sql.append("AND s.kind = ?")
        params.append(kind)
    # exact name first, then prefix, then shorter names
    sql.append("ORDER BY (s.name_lower = ?) DESC, (s.name_lower LIKE ?) DESC, length(s.name), f.path LIMIT ?")
    params += [name.lower(), name.lower().replace("%", "") + "%", limit]
    return conn.execute("\n".join(sql), params).fetchall()
