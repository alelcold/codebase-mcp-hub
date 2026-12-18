"""Language detection, symbol extraction and chunking.

Phase 1 uses regex heuristics instead of a real parser (tree-sitter is on the
roadmap). The goal is "good enough" boundaries: a chunk should usually start at
a class / function / heading so search hits come back as self-contained units.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

EXT_LANG: dict[str, str] = {
    ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".py": "python", ".cs": "csharp", ".java": "java", ".kt": "kotlin", ".kts": "kotlin",
    ".go": "go", ".rs": "rust", ".lua": "lua", ".swift": "swift",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp", ".hh": "cpp",
    ".m": "objc", ".mm": "objc", ".php": "php", ".rb": "ruby", ".dart": "dart",
    ".md": "markdown", ".mdx": "markdown", ".rst": "text", ".txt": "text",
    ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".xml": "xml",
    ".html": "html", ".htm": "html", ".css": "css", ".scss": "css", ".less": "css",
    ".vue": "vue", ".svelte": "svelte", ".sh": "shell", ".bash": "shell", ".zsh": "shell",
    ".ps1": "powershell", ".bat": "batch", ".sql": "sql", ".proto": "proto",
    ".gradle": "gradle", ".shader": "shader", ".hlsl": "shader", ".glsl": "shader",
    ".cginc": "shader", ".effect": "shader", ".ini": "ini", ".cfg": "ini",
    ".graphql": "graphql", ".gql": "graphql",
}
NAME_LANG = {"Dockerfile": "docker", "Makefile": "make", "Jenkinsfile": "groovy"}

_JS_KW = {"if", "for", "while", "switch", "catch", "return", "function", "else", "new",
          "typeof", "await", "super", "constructor", "with", "throw", "sizeof", "case",
          "do", "try", "foreach", "using", "lock", "fixed", "yield", "in", "is", "as",
          "nameof", "delete", "elif", "assert", "print"}

# (kind, compiled regex, group index of the name)
_P = re.compile
SYMBOL_PATTERNS: dict[str, list[tuple[str, re.Pattern[str], int]]] = {
    "typescript": [
        ("class", _P(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:declare\s+)?(class|interface|enum|namespace|module)\s+([A-Za-z_$][\w$]*)"), 2),
        ("type", _P(r"^\s*(?:export\s+)?(?:declare\s+)?type\s+([A-Za-z_$][\w$]*)\s*[=<]"), 1),
        ("function", _P(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"), 1),
        ("function", _P(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:function|\([^)]*\)\s*(?::[^=]+)?=>|[A-Za-z_$][\w$]*\s*=>)"), 1),
        ("method", _P(r"^\s+(?:(?:public|private|protected|static|readonly|async|override|abstract|get|set)\s+)*([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\([^;]*\)\s*(?::\s*[^{;]+)?\{\s*$"), 1),
    ],
    "python": [
        ("class", _P(r"^\s*class\s+([A-Za-z_]\w*)"), 1),
        ("function", _P(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)"), 1),
    ],
    "csharp": [
        ("class", _P(r"^\s*(?:\[[^\]]*\]\s*)*(?:(?:public|private|protected|internal|static|abstract|sealed|partial|readonly|unsafe|new)\s+)*(class|interface|struct|enum|record)\s+([A-Za-z_]\w*)"), 2),
        ("method", _P(r"^\s*(?:\[[^\]]*\]\s*)*(?:(?:public|private|protected|internal|static|virtual|override|abstract|async|sealed|extern|unsafe|new|partial)\s+)+[\w<>\[\],.?\s]+?\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\("), 1),
    ],
    "go": [
        ("function", _P(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"), 1),
        ("type", _P(r"^type\s+([A-Za-z_]\w*)"), 1),
    ],
    "rust": [
        ("function", _P(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)"), 1),
        ("class", _P(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|impl(?:<[^>]*>)?)\s+([A-Za-z_]\w*)"), 1),
    ],
    "lua": [
        ("function", _P(r"^\s*(?:local\s+)?function\s+([A-Za-z_][\w.:]*)"), 1),
        ("function", _P(r"^\s*(?:local\s+)?([A-Za-z_][\w.]*)\s*=\s*function\b"), 1),
    ],
    "markdown": [
        ("heading", _P(r"^(#{1,4})\s+(.+?)\s*#*\s*$"), 2),
    ],
}
for _lang in ("javascript", "vue", "svelte"):
    SYMBOL_PATTERNS[_lang] = SYMBOL_PATTERNS["typescript"]
for _lang in ("java", "kotlin", "dart", "php", "swift", "cpp", "c", "objc"):
    SYMBOL_PATTERNS[_lang] = [
        ("class", _P(r"^\s*(?:(?:public|private|protected|internal|static|abstract|final|open|data|sealed|export)\s+)*(class|interface|struct|enum|object|protocol|extension)\s+([A-Za-z_]\w*)"), 2),
        ("function", _P(r"^\s*(?:(?:public|private|protected|internal|static|override|open|suspend|final|virtual|inline)\s+)*(?:fun|func|function)\s+([A-Za-z_]\w*)"), 1),
        ("method", _P(r"^\s*(?:(?:public|private|protected|static|final|virtual|inline|synchronized|const|unsigned)\s+)*[\w<>\[\]:*&,\s]+?\s+\**([A-Za-z_]\w*)\s*\([^;]*$"), 1),
    ]


@dataclass
class Symbol:
    name: str
    kind: str
    line: int  # 1-based
    signature: str


@dataclass
class Chunk:
    start_line: int  # 1-based, inclusive
    end_line: int  # inclusive
    content: str
    symbols: list[str] = field(default_factory=list)


def detect_language(path: str) -> str | None:
    p = PurePosixPath(path)
    if p.name in NAME_LANG:
        return NAME_LANG[p.name]
    return EXT_LANG.get(p.suffix.lower())


def extract_symbols(lines: list[str], lang: str) -> list[Symbol]:
    pats = SYMBOL_PATTERNS.get(lang)
    if not pats:
        return []
    out: list[Symbol] = []
    for i, line in enumerate(lines, start=1):
        if len(line) > 400:
            continue
        for kind, rx, grp in pats:
            m = rx.match(line)
            if not m:
                continue
            name = m.group(grp).strip()
            if kind in ("method", "function") and name in _JS_KW:
                continue
            if kind == "class" and lang in ("typescript", "javascript", "csharp", "java", "kotlin", "swift", "cpp", "c", "objc", "dart", "php", "vue", "svelte"):
                k = m.group(1)
                kind = k if k in ("interface", "enum", "struct", "record", "namespace", "protocol") else "class"
            out.append(Symbol(name=name, kind=kind, line=i, signature=line.strip()[:200]))
            break
    return out


def _windows(start: int, end: int, size: int, overlap: int) -> list[tuple[int, int]]:
    """Split [start, end] (1-based inclusive) into windows of ``size`` lines."""
    if end - start + 1 <= size:
        return [(start, end)]
    step = max(1, size - overlap)
    out = []
    s = start
    while s <= end:
        e = min(end, s + size - 1)
        out.append((s, e))
        if e == end:
            break
        s += step
    return out


def chunk_file(text: str, lang: str | None, *, chunk_lines: int = 80, overlap: int = 15,
               min_lines: int = 8) -> tuple[list[Chunk], list[Symbol]]:
    """Split a file into chunks, preferring symbol boundaries.

    Strategy:
      1. boundaries = lines where a top-level-ish symbol (class/function/heading) starts
      2. consecutive small segments are merged until ``chunk_lines``
      3. segments longer than ``chunk_lines`` are split into overlapping windows
    """
    lines = text.splitlines()
    n = len(lines)
    if n == 0:
        return [], []
    symbols = extract_symbols(lines, lang or "")

    boundaries = sorted({1, *(s.line for s in symbols)})
    # Pull a boundary up over the comment / decorator block directly above it,
    # so doc comments stay with the code they describe.
    adjusted: list[int] = []
    for b in boundaries:
        j = b
        while lang != "markdown" and j > 1 and _is_preamble(lines[j - 2]):
            j -= 1
        adjusted.append(j)
    boundaries = sorted(set(adjusted))

    segments: list[tuple[int, int]] = []
    for idx, b in enumerate(boundaries):
        e = (boundaries[idx + 1] - 1) if idx + 1 < len(boundaries) else n
        if e >= b:
            segments.append((b, e))

    merged: list[tuple[int, int]] = []
    for s, e in segments:
        if merged:
            ps, pe = merged[-1]
            prev_tiny = (pe - ps + 1) < min_lines
            cur_tiny_and_fits = (e - s + 1) < min_lines and (e - ps + 1) <= chunk_lines
            if prev_tiny or cur_tiny_and_fits:
                merged[-1] = (ps, e)
                continue
        merged.append((s, e))

    spans: list[tuple[int, int]] = []
    for s, e in merged:
        spans.extend(_windows(s, e, chunk_lines, overlap))

    chunks: list[Chunk] = []
    for s, e in spans:
        body = "\n".join(lines[s - 1 : e])
        if not body.strip():
            continue
        names = [sym.name for sym in symbols if s <= sym.line <= e]
        chunks.append(Chunk(start_line=s, end_line=e, content=body, symbols=names))
    return chunks, symbols


_PREAMBLE_RE = re.compile(r"^\s*(//|#(?!\s*(?:region|endregion)\b)|/\*|\*|\*/|@\w|\[\w|--|///)")


def _is_preamble(line: str) -> bool:
    return bool(_PREAMBLE_RE.match(line)) and len(line) < 300
