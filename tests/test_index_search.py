import os
import time

import pytest

from codehub.access import grep, list_files, read_file
from codehub.indexer import index_all
from codehub.paths import UnsafePath
from codehub.search import find_symbols, search
from codehub.store import connect


def _paths(conn, cfg):
    return {r["path"] for r in conn.execute("SELECT path FROM files")}


def test_index_excludes_secrets_vendor_binary(indexed):
    conn = connect(indexed.db_path, readonly=True)
    paths = _paths(conn, indexed)
    assert "src/net/SocketClient.ts" in paths
    assert "docs/README.md" in paths
    assert ".env" not in paths
    assert "config/secrets.json" not in paths
    assert not any(p.startswith("node_modules/") for p in paths)
    assert "assets/logo.png" not in paths
    row = conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH '\"leak\"'").fetchone()
    assert row[0] == 0


@pytest.mark.parametrize("query,expected", [
    ("斷線重連", "src/net/SocketClient.ts"),
    ("websocket reconnect backoff", "src/net/SocketClient.ts"),
    ("reconnectWithBackoff", "src/net/SocketClient.ts"),
    ("upload build to s3", "tools/deploy.py"),
    ("PlayerController damage", "Assets/Scripts/PlayerController.cs"),
    ("回滾機制", "docs/README.md"),
    ("room list lobby", "src/ui/LobbyView.ts"),
])
def test_search_top1(indexed, query, expected):
    conn = connect(indexed.db_path, readonly=True)
    hits, _ = search(conn, query, top_k=3)
    assert hits, query
    assert hits[0].path == expected, [(h.path, round(h.score, 2)) for h in hits]


def test_search_filters(indexed):
    conn = connect(indexed.db_path, readonly=True)
    hits, _ = search(conn, "回滾 rollback", language="markdown")
    assert hits and all(h.lang == "markdown" for h in hits)
    hits, _ = search(conn, "rollback", path_glob="tools/**")
    assert hits and all(h.path.startswith("tools/") for h in hits)
    hits, _ = search(conn, "rollback", repo="nope")
    assert hits == []


def test_find_symbol(indexed):
    conn = connect(indexed.db_path, readonly=True)
    rows = find_symbols(conn, "applydamage", exact=True)
    assert rows and rows[0]["path"] == "Assets/Scripts/PlayerController.cs"
    rows = find_symbols(conn, "Socket")
    assert rows[0]["name"] in ("SocketClient", "createSocket")


def test_incremental_update_and_delete(indexed):
    cfg = indexed
    root = cfg.repos[0].path
    f = root / "src/ui/LobbyView.ts"
    time.sleep(0.01)
    f.write_text("export class LobbyView { public showLeaderboard(): void {} }\n", encoding="utf-8")
    os.utime(f, (time.time() + 5, time.time() + 5))
    (root / "tools/deploy.py").unlink()
    stats = index_all(cfg)[0]
    assert stats.updated == 1 and stats.removed == 1 and stats.added == 0
    conn = connect(cfg.db_path, readonly=True)
    assert search(conn, "showLeaderboard")[0][0].path == "src/ui/LobbyView.ts"
    assert not search(conn, "upload_to_s3")[0]
    # unchanged run touches nothing
    again = index_all(cfg)[0]
    assert again.updated == again.added == again.removed == 0


def test_read_file_and_safety(indexed):
    conn = connect(indexed.db_path, readonly=True)
    res = read_file(conn, indexed, "demo", "tools/deploy.py", start_line=4, end_line=5)
    assert res["start_line"] == 4 and "upload_to_s3" in res["content"]
    for bad in ["../../etc/passwd", "/etc/passwd", ".env", "config/secrets.json",
                "node_modules/leftpad/index.js", "assets/logo.png", "C:/x.txt", "src/../.env"]:
        with pytest.raises(UnsafePath):
            read_file(conn, indexed, "demo", bad)
    with pytest.raises(KeyError):
        read_file(conn, indexed, "other", "x.ts")


def test_read_file_symlink_escape(indexed, tmp_path):
    outside = tmp_path / "outside.ts"
    outside.write_text("export const stolen = 1;\n")
    link = indexed.repos[0].path / "src" / "link.ts"
    try:
        link.symlink_to(outside)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        # A directory junction exercises the same escape check without elevation.
        import _winapi
        folder = tmp_path / "external"
        folder.mkdir()
        outside.rename(folder / outside.name)
        _winapi.CreateJunction(str(folder), str(link))
        link = link / outside.name
    conn = connect(indexed.db_path, readonly=True)
    with pytest.raises(UnsafePath, match="outside the repository"):
        read_file(conn, indexed, "demo", link.relative_to(indexed.repos[0].path).as_posix())


def test_grep_only_indexed_files(indexed):
    conn = connect(indexed.db_path, readonly=True)
    hits, _ = grep(conn, indexed, "do-not-leak-me")
    assert hits == []
    hits, _ = grep(conn, indexed, "setTimeout")
    assert [(h.path, h.line) for h in hits] == [("src/net/SocketClient.ts", 17)]
    hits, _ = grep(conn, indexed, r"def \w+_to_s3", regex=True)
    assert hits and hits[0].path == "tools/deploy.py"


def test_grep_python_fallback(indexed, monkeypatch):
    import codehub.access as access
    monkeypatch.setattr(access, "_rg_available", lambda: False)
    conn = connect(indexed.db_path, readonly=True)
    hits, _ = grep(conn, indexed, "settimeout")
    assert [(h.path, h.line) for h in hits] == [("src/net/SocketClient.ts", 17)]
    assert grep(conn, indexed, "do-not-leak-me")[0] == []


def test_list_files(indexed):
    conn = connect(indexed.db_path, readonly=True)
    rows, total = list_files(conn, "demo", prefix="src")
    assert {r["path"] for r in rows} == {"src/net/SocketClient.ts", "src/ui/LobbyView.ts"} and total == 2


def test_git_repo_uses_ls_files_and_records_head(cfg):
    import subprocess
    root = cfg.repos[0].path
    (root / ".gitignore").write_text("generated/\n")
    (root / "generated").mkdir()
    (root / "generated/Big.ts").write_text("export class Generated {}\n")
    run = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)
    run("init", "-q", "-b", "main")
    run("-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    (root / "src/new_untracked.ts").write_text("export function brandNewThing() {}\n")
    index_all(cfg)
    conn = connect(cfg.db_path, readonly=True)
    paths = _paths(conn, cfg)
    assert "generated/Big.ts" not in paths          # .gitignore respected
    assert "src/new_untracked.ts" in paths          # untracked but not ignored is indexed
    assert ".env" not in paths
    repo = conn.execute("SELECT git_branch, git_head FROM repos").fetchone()
    assert repo["git_branch"] == "main" and len(repo["git_head"]) == 40


def _rg_proc(stdout_events, returncode, stderr=""):
    import json as _json
    import subprocess
    return subprocess.CompletedProcess(args=["rg"], returncode=returncode,
                                       stdout="\n".join(_json.dumps(e) for e in stdout_events),
                                       stderr=stderr)


def _rg_match(path, line, text):
    return {"type": "match", "data": {"path": {"text": path}, "lines": {"text": text + "\n"},
                                      "line_number": line}}


def test_grep_keeps_results_when_rg_reports_per_file_errors(indexed, monkeypatch):
    """rg exits 2 if any file failed (e.g. permission denied) but still finishes the search."""
    import codehub.access as access
    events = [_rg_match("./src/net/SocketClient.ts", 17, "setTimeout(...)"), {"type": "summary", "data": {}}]
    monkeypatch.setattr(access, "_rg_available", lambda: True)
    monkeypatch.setattr(access.subprocess, "run",
                        lambda *a, **k: _rg_proc(events, 2, "rg: ./locked: Permission denied (os error 13)"))
    conn = connect(indexed.db_path, readonly=True)
    hits, truncated = grep(conn, indexed, "setTimeout")
    assert [(h.path, h.line) for h in hits] == [("src/net/SocketClient.ts", 17)] and truncated is False


def test_grep_fails_when_rg_cannot_search_fixed_string(indexed, monkeypatch):
    import codehub.access as access
    monkeypatch.setattr(access, "_rg_available", lambda: True)
    monkeypatch.setattr(access.subprocess, "run", lambda *a, **k: _rg_proc([], 2, "rg: fatal"))
    conn = connect(indexed.db_path, readonly=True)
    with pytest.raises(ValueError, match="ripgrep could not complete"):
        grep(conn, indexed, "setTimeout")


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="needs POSIX permissions enforced for a non-root user")
def test_grep_with_unreadable_directory(indexed):
    import shutil
    if shutil.which("rg") is None:
        pytest.skip("ripgrep not installed")
    locked = indexed.repos[0].path / "src" / "locked"
    locked.mkdir()
    (locked / "Secret.ts").write_text("export const setTimeoutTwin = 1;\n")
    locked.chmod(0)
    try:
        conn = connect(indexed.db_path, readonly=True)
        hits, _ = grep(conn, indexed, "setTimeout")
        assert ("src/net/SocketClient.ts", 17) in [(h.path, h.line) for h in hits]
    finally:
        locked.chmod(0o755)


def test_grep_regex_unsupported_by_rg_falls_back_to_python(indexed):
    """Look-ahead is valid for Python's re but rejected by ripgrep's default engine."""
    conn = connect(indexed.db_path, readonly=True)
    hits, _ = grep(conn, indexed, r"reconnect(?=WithBackoff)", regex=True, case_sensitive=True)
    assert hits and {h.path for h in hits} == {"src/net/SocketClient.ts"}
