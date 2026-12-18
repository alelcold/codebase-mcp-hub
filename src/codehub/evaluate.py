"""Tiny retrieval evaluation: hit@k and MRR over a hand-written query set.

The point is to make every retrieval change *measurable* before and after
(e.g. FTS5-only vs. future hybrid/vector search). Query file format (YAML)::

    - query: websocket 斷線重連
      repo: game-frontend          # optional
      expect: [src/net/Socket.ts]  # any of these path substrings counts as a hit
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

from .config import Config
from .search import search
from .store import connect


@dataclass
class EvalResult:
    query: str
    rank: int | None  # 1-based rank of first relevant hit
    top_paths: list[str]


def _expected_paths(case: dict, number: int, match: str) -> list[str]:
    query = case.get("query") if isinstance(case, dict) else None
    if not isinstance(query, str) or not query.strip():
        raise ValueError(f"case {number}: query must be a non-empty string")
    expected = case.get("expect")
    if not isinstance(expected, list) or not expected or not all(
        isinstance(path, str) and path.strip() for path in expected
    ):
        raise ValueError(f"case {number}: expect must be a non-empty list of paths")
    if "repo" in case and (not isinstance(case["repo"], str) or not case["repo"].strip()):
        raise ValueError(f"case {number}: repo must be a non-empty string")
    if match == "substring":
        return expected
    paths = []
    for value in expected:
        path = PurePosixPath(value.strip().replace("\\", "/"))
        if path.is_absolute() or not path.parts or ".." in path.parts or ":" in path.parts[0]:
            raise ValueError(f"case {number}: expected a repository-relative path")
        paths.append(path.as_posix())
    return paths


def run_eval(
    cfg: Config, queries_file: Path, k: int = 5, *, match: str = "substring"
) -> tuple[list[EvalResult], dict[str, float]]:
    if k < 1 or match not in ("exact", "substring"):
        raise ValueError("expected positive k and match=exact or substring")
    cases = yaml.safe_load(queries_file.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("expected a non-empty list of evaluation cases")
    conn = connect(cfg.db_path, readonly=True)
    results: list[EvalResult] = []
    try:
        for number, case in enumerate(cases, 1):
            expect = _expected_paths(case, number, match)
            if case.get("repo") and not any(repo.name == case["repo"] for repo in cfg.repos):
                raise ValueError(f"case {number}: unknown repository {case['repo']!r}")
            hits, _ = search(conn, case["query"], repo=case.get("repo"), top_k=k)
            paths = [h.path for h in hits]
            rank = None
            for i, path in enumerate(paths, 1):
                matched = path in expect if match == "exact" else any(e in path for e in expect)
                if matched:
                    rank = i
                    break
            results.append(EvalResult(case["query"], rank, paths))
    finally:
        conn.close()
    n = len(results)
    metrics = {
        f"hit@{k}": sum(r.rank is not None for r in results) / n,
        "hit@1": sum(r.rank == 1 for r in results) / n,
        "mrr": sum(1 / r.rank for r in results if r.rank) / n,
        "queries": float(len(results)),
    }
    return results, metrics
