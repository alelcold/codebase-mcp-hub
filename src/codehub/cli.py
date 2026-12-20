"""Command line: codehub index | serve | search | stats | token | eval."""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from pathlib import Path

from . import __version__
from .config import load_config


def _cmd_index(args, cfg) -> int:
    from .indexer import index_all

    stats = index_all(cfg, repo_name=args.repo, full=args.full)
    for s in stats:
        print(s.summary())
        for e in s.errors[:20]:
            print(f"  ! {e}", file=sys.stderr)
    return 1 if any(s.errors for s in stats) else 0


def _cmd_serve(args, cfg) -> int:
    from .server import serve_http, serve_stdio

    if args.host:
        cfg.server.host = args.host
    if args.port:
        cfg.server.port = args.port
    if args.transport == "stdio":
        serve_stdio(cfg)
    else:
        serve_http(cfg)
    return 0


def _cmd_search(args, cfg) -> int:
    from .search import search
    from .store import connect

    conn = connect(cfg.db_path, readonly=True)
    hits, qterms = search(conn, args.query, repo=args.repo, language=args.lang, top_k=args.k)
    print(f"terms: {qterms}")
    for n, h in enumerate(hits, 1):
        print(f"\n#{n} {h.repo}:{h.path}:{h.start_line}-{h.end_line}  score={h.score:.2f}  "
              f"symbols={h.symbols[:5]}  matched={h.matched_terms}")
        if args.show:
            print(h.snippet(qterms, max_lines=args.show)[1])
    return 0


def _cmd_stats(args, cfg) -> int:
    from .store import connect

    if not cfg.db_path.exists():
        print("index not built yet: run `codehub index`")
        return 1
    conn = connect(cfg.db_path, readonly=True)
    for r in conn.execute("SELECT * FROM repos ORDER BY name"):
        print(f"{r['name']:<24} files={r['file_count']:<6} chunks={r['chunk_count']:<7} "
              f"branch={r['git_branch'] or '-'} head={(r['git_head'] or '-')[:10]} indexed={r['indexed_at']}")
    for r in conn.execute("SELECT f.repo, f.lang, COUNT(*) n FROM files f GROUP BY 1,2 ORDER BY 1, 3 DESC"):
        print(f"  {r['repo']:<22} {r['lang']:<12} {r['n']}")
    print(f"db: {cfg.db_path} ({cfg.db_path.stat().st_size / 1e6:.1f} MB)")
    return 0


def _cmd_token(args, cfg) -> int:
    from .security import _sha256, load_tokens, new_token

    if args.action == "register":
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", args.name):
            print("Use a device alias of 1-48 letters, digits, underscores or hyphens.", file=sys.stderr)
            return 2
        if not cfg.server.tokens_file:
            print("Set server.tokens_file before registering a device.", file=sys.stderr)
            return 2
        if args.name in load_tokens(cfg).values():
            print("Device alias already registered.", file=sys.stderr)
            return 2
    if args.action in ("new", "register"):
        if any(c in args.name for c in ":#\r\n") or not args.name.strip():
            print("invalid client name", file=sys.stderr)
            return 2
        token = new_token()
        path = cfg.server.tokens_file
        line = f"{args.name}:sha256:{_sha256(token)}\n"
        if path is None:
            print("server.tokens_file is not set in config; add this line to it manually:\n" + line)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(line)
            print(f"added client {args.name!r} to {path} (only the hash is stored)")
        print("\nGive this token to the client (shown once):\n")
        print(f"  {token}\n")
        print("Restart the server to load new tokens.")
        return 0
    if args.action == "list":
        names = sorted(set(load_tokens(cfg).values()))
        print("\n".join(names) if names else "(no tokens)")
        return 0
    return 2


def _cmd_eval(args, cfg) -> int:
    import yaml

    from .evaluate import run_eval

    try:
        results, metrics = run_eval(cfg, Path(args.queries), k=args.k, match=args.match)
    except (ValueError, yaml.YAMLError) as exc:
        print(f"Invalid evaluation: {exc}", file=sys.stderr)
        return 2
    print(f"match={args.match}  k={args.k}")
    for r in results:
        mark = f"rank {r.rank}" if r.rank else "MISS"
        print(f"[{mark:>7}] {r.query}")
        if not r.rank and args.verbose:
            for p in r.top_paths:
                print(f"           {p}")
    print("\n" + "  ".join(f"{k}={v:.3f}" if k != "queries" else f"{k}={int(v)}" for k, v in metrics.items()))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="codehub", description="Multi-repo codebase RAG (BM25) served over MCP")
    p.add_argument("--version", action="version", version=f"codehub {__version__}")
    p.add_argument("-c", "--config", help="config.yaml (default: $CODEHUB_CONFIG or ./config.yaml)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("index", help="build / update the index (incremental)")
    s.add_argument("--repo")
    s.add_argument("--full", action="store_true", help="drop and rebuild")
    s.set_defaults(fn=_cmd_index)

    s = sub.add_parser("serve", help="run the MCP server")
    s.add_argument("--transport", choices=["http", "stdio"], default="http")
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    s.set_defaults(fn=_cmd_serve)

    s = sub.add_parser("search", help="query the index locally (debugging)")
    s.add_argument("query")
    s.add_argument("--repo")
    s.add_argument("--lang")
    s.add_argument("-k", type=int, default=8)
    s.add_argument("--show", type=int, default=0, metavar="LINES", help="print snippets")
    s.set_defaults(fn=_cmd_search)

    s = sub.add_parser("stats", help="index statistics")
    s.set_defaults(fn=_cmd_stats)

    s = sub.add_parser("token", help="manage client tokens")
    s.add_argument("action", choices=["new", "register", "list"])
    s.add_argument("name", nargs="?", default="")
    s.set_defaults(fn=_cmd_token)

    s = sub.add_parser("eval", help="retrieval metrics (hit@k, MRR) for a query set")
    s.add_argument("queries", help="YAML query file, see eval/queries.example.yaml")
    s.add_argument("-k", type=int, default=5)
    s.add_argument("--match", choices=["substring", "exact"], default="substring",
                   help="compare expected paths by substring (legacy) or full relative path")
    s.set_defaults(fn=_cmd_eval)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config(args.config)
    return args.fn(args, cfg)


if __name__ == "__main__":
    raise SystemExit(main())
