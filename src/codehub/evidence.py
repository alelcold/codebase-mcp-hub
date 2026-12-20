"""Version-bound read-only MCP tools. A read transaction covers each response."""

import json
from typing import Annotated, Literal

from pydantic import Field

from .access import read_file
from .indexer import _git
from .search import search
from .security import record_results, record_version

Limit = Annotated[int, Field(ge=1, le=30)]
Category = Literal["flow", "docs", "code", "debug", "unknown"]


def overview(conn, cfg, project):
    repo = cfg.repo(project)
    row = conn.execute(
        "SELECT r.git_branch, r.git_head, r.indexed_at, r.file_count, r.chunk_count, "
        "v.generation, v.dirty, v.failed FROM repos r JOIN versions v ON r.name=v.repo "
        "WHERE r.name=?", (project,)
    ).fetchone()
    if not row:
        return {"project": project, "status": "unindexed", "indexed_commit": None, "index_generation": None}
    head = row["git_head"]
    current = (_git(repo.path, "rev-parse", "HEAD") or "").strip() or None
    stale = bool(row["failed"] or current != head or not repo.path.is_dir())
    return {
        "project": project, "branch": row["git_branch"], "indexed_commit": head,
        "index_generation": row["generation"], "dirty_at_index": bool(row["dirty"]),
        "indexed_at": row["indexed_at"], "files": row["file_count"], "chunks": row["chunk_count"],
        "status": "stale" if stale else "indexed",
    }


def check_version(info, revision, generation):
    if info["status"] == "unindexed":
        raise ValueError("project is unindexed")
    if revision is not None and revision not in (info["branch"], info["indexed_commit"]):
        raise ValueError("revision unavailable: refresh get_project_overview")
    if generation is not None and generation != info["index_generation"]:
        raise ValueError("stale generation: repeat search on the latest snapshot")


def lookup(conn, cfg, project, query, scope, top_k, revision, generation):
    info = overview(conn, cfg, project)
    if info["status"] == "unindexed":
        return {**info, "scope": scope, "results": [], "truncated": False}
    check_version(info, revision, generation)
    hits, _ = search(conn, query, repo=project, scope=scope, top_k=top_k + 1)
    results = []
    for hit in hits[:top_k]:
        row = conn.execute(
            "SELECT f.sha1, s.flow FROM files f JOIN snapshots s ON f.id=s.file_id "
            "WHERE f.repo=? AND f.path=?", (project, hit.path)
        ).fetchone()
        item = {
            "path": hit.path, "start_line": hit.start_line, "end_line": hit.end_line,
            "symbols": hit.symbols, "summary": hit.content[:240], "content_hash": row["sha1"],
            "evidence": "source" if scope == "code" else "document",
            "truncated": len(hit.content) > 240,
        }
        if row["flow"]:
            flow = json.loads(row["flow"])
            item["flow"] = flow
            item["needs_review"] = (info["dirty_at_index"] or info["status"] == "stale"
                                    or flow["verified_commit"] != info["indexed_commit"])
        results.append(item)
    return {**info, "scope": scope, "results": results, "truncated": len(hits) > top_k}


def source(conn, cfg, project, path, index_generation, indexed_commit, start_line, end_line):
    info = overview(conn, cfg, project)
    check_version(info, None, index_generation)
    if indexed_commit is not None and indexed_commit != info["indexed_commit"]:
        raise ValueError("stale commit: repeat search")
    if end_line is not None and end_line < start_line:
        raise ValueError("end_line precedes start_line")
    result = read_file(conn, cfg, project, path, start_line=start_line, end_line=end_line)
    if start_line > result["total_lines"]:
        raise ValueError("start_line outside file")
    if len(result["content"]) > 16000:
        result["content"] = result["content"][:16000]
        result["end_line"] = start_line + result["content"].rstrip("\n").count("\n")
        result["truncated"] = True
    row = conn.execute("SELECT sha1, lang FROM files WHERE repo=? AND path=?",
                       (project, result["path"])).fetchone()
    kind = "document" if row["lang"] in ("markdown", "text") else "source"
    return {**info, **result, "content_hash": row["sha1"], "evidence": kind}


def register_tools(mcp, cfg, run_db, annotations):
    @mcp.tool(annotations=annotations)
    async def list_projects() -> dict:
        """List configured projects, branches, snapshots and coverage."""
        projects = await run_db(lambda c: [overview(c, cfg, repo.name) for repo in cfg.repos])
        record_results(len(projects))
        return {"projects": projects}

    @mcp.tool(annotations=annotations)
    async def get_project_overview(project: str) -> dict:
        """Get the current project snapshot and language coverage."""
        def get(conn):
            info = overview(conn, cfg, project)
            info["languages"] = dict(conn.execute(
                "SELECT lang, COUNT(*) FROM files WHERE repo=? GROUP BY lang", (project,)))
            return info
        info = await run_db(get)
        record_version(info)
        return info

    def register_search(scope, description):
        @mcp.tool(name="search_" + scope, description=description, annotations=annotations)
        async def query_index(project: str, query: str, top_k: Limit = 5,
                              revision: str | None = None, index_generation: str | None = None,
                              category: Category = "unknown") -> dict:
            result = await run_db(lookup, cfg, project, query, scope, top_k, revision, index_generation)
            record_version(result, category)
            record_results(len(result["results"]), truncated=result["truncated"])
            return result

    register_search("flow", "Find workflow entries, conditions and events in *.flow.md.")
    register_search("docs", "Search Markdown and text documentation for project conventions.")
    register_search("code", "Search source snippets. Pass index_generation to get_source.")

    @mcp.tool(annotations=annotations)
    async def get_source(project: str, path: str, index_generation: str,
                         indexed_commit: str | None = None,
                         start_line: Annotated[int, Field(ge=1)] = 1,
                         end_line: int | None = None) -> dict:
        """Read numbered lines from the exact search snapshot. Repeat search on version mismatch."""
        result = await run_db(source, cfg, project, path, index_generation, indexed_commit,
                              start_line, end_line)
        record_version(result)
        record_results(1, truncated=result["truncated"])
        return result
