"""Tiny retrieval evaluation: hit@k and MRR over a hand-written query set.

The point is to make every retrieval change *measurable* before and after
(e.g. FTS5-only vs. future hybrid/vector search). Query file format (YAML)::

    - query: websocket 斷線重連
      repo: game-frontend          # optional
      expect: [src/net/Socket.ts]  # any of these path substrings counts as a hit
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import Config
from .search import search
from .store import connect


@dataclass
class EvalResult:
    query: str
    rank: int | None  # 1-based rank of first relevant hit
    top_paths: list[str]


def run_eval(cfg: Config, queries_file: Path, k: int = 5) -> tuple[list[EvalResult], dict[str, float]]:
    cases = yaml.safe_load(queries_file.read_text(encoding="utf-8")) or []
    conn = connect(cfg.db_path, readonly=True)
    results: list[EvalResult] = []
    try:
        for case in cases:
            hits, _ = search(conn, case["query"], repo=case.get("repo"), top_k=k)
            paths = [h.path for h in hits]
            expect = case.get("expect", [])
            rank = next((i for i, p in enumerate(paths, 1) if any(e in p for e in expect)), None)
            results.append(EvalResult(case["query"], rank, paths))
    finally:
        conn.close()
    n = max(1, len(results))
    metrics = {
        f"hit@{k}": sum(r.rank is not None for r in results) / n,
        "hit@1": sum(r.rank == 1 for r in results) / n,
        "mrr": sum(1 / r.rank for r in results if r.rank) / n,
        "queries": float(len(results)),
    }
    return results, metrics
