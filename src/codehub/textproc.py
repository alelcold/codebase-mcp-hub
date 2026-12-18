"""Text processing for lexical (BM25) retrieval over source code.

Why this exists: SQLite FTS5's `unicode61` tokenizer splits on punctuation but
knows nothing about code identifiers or Chinese text. We pre-process both the
indexed text and the query into a normalised "term string":

* identifiers are kept whole *and* split into sub-words
  (``getUserName`` -> ``getusername get user name``)
* CJK runs are turned into overlapping bigrams
  (``使用者登入`` -> ``使用 用者 者登 登入``) so Chinese comments/docs are searchable
  without a Chinese word segmenter.
"""

from __future__ import annotations

import re

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
_CJK_RUN_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿぀-ヿ가-힯]+")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")

# Words that carry little signal in a code question. Kept small on purpose:
# BM25 already down-weights frequent terms, this only removes question filler.
STOPWORDS = {
    # English question filler
    "a", "an", "the", "is", "are", "was", "be", "to", "of", "in", "on", "for",
    "and", "or", "how", "what", "where", "which", "who", "why", "when", "does",
    "do", "did", "can", "could", "should", "would", "i", "we", "you", "it",
    "this", "that", "these", "those", "with", "from", "by", "as", "at", "about",
    "code", "find", "show", "me", "there", "any",
    # Chinese question filler (as bigrams / single chars)
    "如何", "怎麼", "怎么", "什麼", "什么", "哪裡", "哪里", "哪個", "哪个", "是否",
    "這個", "这个", "那個", "一個", "一个", "的", "是", "在", "了", "嗎", "吗",
    "呢", "有", "和", "與", "与", "或", "請", "请", "幫我", "帮我", "程式", "程序",
}

_MAX_TOKEN_LEN = 64


def split_identifier(word: str) -> list[str]:
    """Split ``getHTTPResponse_code2`` into ``['get', 'http', 'response', 'code', '2']``."""
    parts: list[str] = []
    for piece in word.split("_"):
        if not piece:
            continue
        parts.extend(m.group(0).lower() for m in _CAMEL_RE.finditer(piece))
    return parts


def cjk_bigrams(run: str) -> list[str]:
    if len(run) == 1:
        return [run]
    return [run[i : i + 2] for i in range(len(run) - 1)]


def terms(text: str, *, drop_stopwords: bool = False) -> list[str]:
    """Return the ordered list of search terms for ``text`` (may contain duplicates)."""
    out: list[str] = []
    for m in _IDENT_RE.finditer(text):
        word = m.group(0)
        if len(word) > _MAX_TOKEN_LEN:
            continue
        whole = word.lower()
        out.append(whole)
        subs = split_identifier(word)
        if len(subs) > 1:
            out.extend(subs)
    for m in _CJK_RUN_RE.finditer(text):
        out.extend(cjk_bigrams(m.group(0)))
    if drop_stopwords:
        out = [t for t in out if t not in STOPWORDS]
    return out


def term_string(text: str) -> str:
    """Space-joined terms, ready to be stored in an FTS5 column."""
    return " ".join(terms(text))


def query_terms(query: str) -> list[str]:
    """Unique, stopword-free terms of a natural-language / identifier query."""
    seen: dict[str, None] = {}
    for t in terms(query, drop_stopwords=True):
        if len(t) == 1 and t.isascii():
            continue  # single ascii letters/digits are noise
        seen.setdefault(t, None)
    return list(seen)


def fts_query(query: str) -> str | None:
    """Build an FTS5 MATCH expression: OR of quoted terms (BM25 ranks overlap)."""
    qt = query_terms(query)
    if not qt:
        return None
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in qt)


def identifiers_in(query: str) -> list[str]:
    """Identifier-looking tokens the user typed verbatim (for exact-symbol boosting)."""
    return [m.group(0) for m in _IDENT_RE.finditer(query) if len(m.group(0)) >= 3]
