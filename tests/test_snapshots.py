import os
import shutil
import subprocess

import pytest

from codehub import access
from codehub.evidence import lookup, overview, source
from codehub.indexer import index_all
from codehub.store import connect


@pytest.mark.parametrize("matches", [20, 21, 30])
def test_grep_per_file_cap(cfg, matches, monkeypatch):
    path = cfg.repos[0].path / "Many.cs"
    path.write_text("capExample\n" * matches)
    index_all(cfg)
    conn = connect(cfg.db_path, readonly=True)
    for use_rg in [False, bool(shutil.which("rg"))]:
        monkeypatch.setattr(access, "_rg_available", lambda: use_rg)
        hits, truncated = access.grep(conn, cfg, "capExample")
        assert [hit.line for hit in hits] == list(range(1, 21))
        assert truncated == (matches > 20)


def test_snapshot_rejects_mixed_versions(indexed):
    conn = connect(indexed.db_path, readonly=True)
    repo = indexed.repos[0]
    path = repo.path / "tools/deploy.py"
    stat = path.stat()
    first = overview(conn, indexed, "demo")
    generation = first["index_generation"]
    path.write_bytes(path.read_bytes().replace(b"upload_to_s3", b"upload_to_v2"))
    os.utime(path, (stat.st_atime, stat.st_mtime))
    assert "upload_to_s3" in access.read_file(conn, indexed, "demo", "tools/deploy.py")["content"]
    assert index_all(indexed)[0].updated == 1
    with pytest.raises(ValueError, match="generation"):
        source(conn, indexed, "demo", "tools/deploy.py", generation, None, 1, 5)
    assert "upload_to_v2" in access.read_file(conn, indexed, "demo", "tools/deploy.py")["content"]


def test_failed_rebuild_keeps_snapshot(indexed):
    conn = connect(indexed.db_path, readonly=True)
    before = overview(conn, indexed, "demo")
    root = indexed.repos[0].path
    (root / "tools/deploy.py").unlink()
    bad = root / "z.flow.md"
    bad.write_text("missing header")
    assert index_all(indexed, full=True)[0].errors
    after = overview(conn, indexed, "demo")
    assert after["status"] == "stale"
    assert after["index_generation"] == before["index_generation"]
    assert "upload_to_s3" in access.read_file(conn, indexed, "demo", "tools/deploy.py")["content"]
    bad.unlink()
    assert not index_all(indexed)[0].errors
    assert overview(conn, indexed, "demo")["status"] == "indexed"


def test_git_revision(cfg):
    root = cfg.repos[0].path
    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("-c", "user.email=t@example.org", "-c", "user.name=t", "commit", "-qm", "demo")
    index_all(cfg)
    conn = connect(cfg.db_path, readonly=True)
    info = overview(conn, cfg, "demo")
    assert info["branch"] == "main" and not info["dirty_at_index"]
    result = lookup(conn, cfg, "demo", "SocketClient", "code", 1, "main", None)
    assert result["indexed_commit"] == info["indexed_commit"]
    with pytest.raises(ValueError, match="revision"):
        lookup(conn, cfg, "demo", "SocketClient", "code", 1, "other", None)
    with pytest.raises(ValueError, match="commit"):
        source(conn, cfg, "demo", "tools/deploy.py", info["index_generation"], "bad", 1, 5)
    git("-c", "user.email=t@example.org", "-c", "user.name=t", "commit", "--allow-empty", "-qm", "next")
    assert overview(conn, cfg, "demo")["status"] == "stale"


def test_pre_snapshot_index_upgrade(indexed):
    conn = connect(indexed.db_path)
    conn.executescript("DROP TABLE versions; DROP TABLE snapshots;")
    conn.close()
    assert not index_all(indexed)[0].errors
    conn = connect(indexed.db_path, readonly=True)
    assert access.read_file(conn, indexed, "demo", "tools/deploy.py")["content"]


def test_device_registration(cfg, tmp_path, capsys, monkeypatch):
    from codehub.cli import main
    from codehub.security import load_tokens, _sha256

    monkeypatch.delenv("CODEHUB_TOKENS", raising=False)
    args = ["-c", str(tmp_path / "config.yaml"), "token", "register", "device_01"]
    assert main(args) == 0
    output = capsys.readouterr().out
    token = next(line.strip() for line in output.splitlines() if line.strip().startswith("chub_"))
    assert token not in cfg.server.tokens_file.read_text()
    assert load_tokens(cfg) == {_sha256(token): "device_01"}
    assert main(args) == 2
    assert main([*args[:-1], "bad#alias"]) == 2
    assert len(load_tokens(cfg)) == 1


def test_version_tools_report_empty_project(cfg):
    conn = connect(cfg.db_path)
    info = lookup(conn, cfg, "demo", "hello", "code", 5, None, None)
    assert info["status"] == "unindexed" and info["results"] == []
