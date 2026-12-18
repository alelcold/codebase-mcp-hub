"""End-to-end: real uvicorn server + official MCP client over Streamable HTTP."""

from __future__ import annotations

import socket
import threading
import time

import anyio
import httpx
import pytest
import uvicorn

from codehub.security import GuardMiddleware, parse_token_lines
from codehub.server import build_http_app

TOKEN = "chub_test_token_123"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def server_url(indexed, monkeypatch):
    monkeypatch.setenv("CODEHUB_TOKENS", f"tester:{TOKEN}")
    indexed.server.port = _free_port()
    app = build_http_app(indexed)
    config = uvicorn.Config(app, host="127.0.0.1", port=indexed.server.port, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{indexed.server.port}"
    server.should_exit = True
    t.join(timeout=5)


def test_health_is_public(server_url):
    r = httpx.get(server_url + "/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_mcp_requires_token(server_url, indexed):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    r = httpx.post(server_url + "/mcp", json=body)
    assert r.status_code == 401
    r = httpx.post(server_url + "/mcp", json=body, headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    assert '"status": 401' in (indexed.log_dir / "audit.jsonl").read_text(encoding="utf-8")


def test_mcp_client_end_to_end(server_url, indexed):
    from mcp.client.client import Client
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    async def run():
        http = create_mcp_http_client(headers={"Authorization": f"Bearer {TOKEN}"})
        async with Client(streamable_http_client(server_url + "/mcp", http_client=http)) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            assert tools == {"list_repos", "search_codebase", "find_symbol", "grep_code",
                             "read_file", "list_files"}
            res = await client.call_tool("search_codebase", {"query": "斷線重連", "top_k": 3})
            text = res.content[0].text
            assert "demo:src/net/SocketClient.ts" in text
            res = await client.call_tool("read_file", {"repo": "demo", "path": ".env"})
            assert res.is_error and "secret" in res.content[0].text
            res = await client.call_tool("list_repos", {})
            assert "| demo |" in res.content[0].text
            res = await client.call_tool("find_symbol", {"name": "ApplyDamage", "exact": True})
            assert "PlayerController.cs" in res.content[0].text

    anyio.run(run)
    audit = (indexed.log_dir / "audit.jsonl").read_text(encoding="utf-8")
    assert '"client": "tester"' in audit and '"tool": "search_codebase"' in audit


def test_ip_allowlist_blocks():
    async def ok_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    tokens = parse_token_lines([f"tester:{TOKEN}"])
    guard = GuardMiddleware(ok_app, tokens=tokens, allowed_cidrs=["192.168.1.0/24"], require_auth=True)

    async def run(ip):
        transport = httpx.ASGITransport(app=guard, client=(ip, 5555))
        async with httpx.AsyncClient(transport=transport, base_url="http://mac") as c:
            return (await c.post("/mcp", json={}, headers={"Authorization": f"Bearer {TOKEN}"})).status_code

    assert anyio.run(run, "10.0.0.5") == 403
    assert anyio.run(run, "192.168.1.20") == 200


def test_refuses_public_bind_without_tokens(indexed, monkeypatch):
    monkeypatch.delenv("CODEHUB_TOKENS", raising=False)
    indexed.server.host = "0.0.0.0"
    with pytest.raises(SystemExit):
        build_http_app(indexed)


def test_hashed_tokens():
    from codehub.security import _sha256
    t = parse_token_lines([f"alice:sha256:{_sha256('abc')}  # comment", "# full comment", "bob:plain"])
    assert t == {_sha256("abc"): "alice", _sha256("plain"): "bob"}


@pytest.mark.parametrize("version", ["2025-03-26", "2025-06-18", "2025-11-25"])
def test_legacy_initialize_handshake(server_url, version):
    """Clients on older protocol revisions (e.g. current Claude Code / Codex builds) use `initialize`."""
    h = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/json, text/event-stream",
         "MCP-Protocol-Version": version}
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": version, "capabilities": {},
                       "clientInfo": {"name": "legacy", "version": "0"}}}
    r = httpx.post(server_url + "/mcp", json=init, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["serverInfo"]["name"] == "codehub"
    sid = r.headers.get("mcp-session-id")
    if sid:
        h["mcp-session-id"] = sid
    httpx.post(server_url + "/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=h)
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "search_codebase", "arguments": {"query": "upload s3"}}}
    r = httpx.post(server_url + "/mcp", json=call, headers=h)
    assert r.status_code == 200, r.text
    assert "tools/deploy.py" in r.json()["result"]["content"][0]["text"]
