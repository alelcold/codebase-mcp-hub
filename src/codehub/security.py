"""Network guard for the HTTP transport: IP allowlist, bearer tokens, audit log.

Implemented as a plain ASGI middleware so it does not depend on a specific MCP
SDK auth API (the SDK's built-in auth targets OAuth; a LAN team server only
needs static per-client tokens).

Token file format (one per line, ``#`` comments allowed)::

    <client-name>:sha256:<hex digest of the token>   # recommended (`codehub token new`)
    <client-name>:<plain token>                       # accepted, not recommended
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import time
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import Config

Scope = dict[str, Any]
Message = dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

MAX_BODY = 4 * 1024 * 1024


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return "chub_" + secrets.token_urlsafe(32)


def parse_token_lines(lines: list[str]) -> dict[str, str]:
    """Return {sha256(token): client_name}."""
    out: dict[str, str] = {}
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name, _, rest = line.partition(":")
        name, rest = name.strip(), rest.strip()
        if not name or not rest:
            continue
        if rest.startswith("sha256:"):
            out[rest[len("sha256:"):].strip().lower()] = name
        else:
            out[_sha256(rest)] = name
    return out


def load_tokens(cfg: Config) -> dict[str, str]:
    tokens: dict[str, str] = {}
    if cfg.server.tokens_file and cfg.server.tokens_file.exists():
        tokens.update(parse_token_lines(cfg.server.tokens_file.read_text(encoding="utf-8").splitlines()))
    env = os.environ.get(cfg.server.tokens_env, "")
    if env:
        tokens.update(parse_token_lines(env.replace(",", "\n").splitlines()))
    return tokens


def audit_logger(cfg: Config) -> logging.Logger:
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("codehub.audit")
    target = str((cfg.log_dir / "audit.jsonl").resolve())
    for old in list(logger.handlers):
        if getattr(old, "baseFilename", None) != target:
            logger.removeHandler(old)
            old.close()
    if not logger.handlers:
        h = RotatingFileHandler(target, maxBytes=10_000_000, backupCount=5, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(h)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


# MCP runs tools in child tasks. Share a fresh mutable record per HTTP request.
_audit_results: ContextVar[dict | None] = ContextVar("audit_results", default=None)


def record_results(count: int, *, truncated: bool | None = None) -> None:
    fields = _audit_results.get()
    if fields is not None:
        fields["result_count"] = count
        if truncated is not None:
            fields["truncated"] = truncated


def record_version(info: dict, category: str = "unknown") -> None:
    fields = _audit_results.get()
    if fields is not None:
        fields.update(project=info["project"], category=category,
                      index_generation=info.get("index_generation"),
                      indexed_commit=info.get("indexed_commit"), index_status=info["status"])


class GuardMiddleware:
    def __init__(self, app: ASGIApp, *, tokens: dict[str, str], allowed_cidrs: list[str],
                 require_auth: bool, audit: logging.Logger | None = None,
                 public_paths: frozenset[str] = frozenset({"/healthz"})) -> None:
        self.app = app
        self.tokens = tokens
        self.networks = [ipaddress.ip_network(c, strict=False) for c in allowed_cidrs]
        self.require_auth = require_auth
        self.audit = audit
        self.audit_key = secrets.token_bytes(32)
        self.public_paths = public_paths

    def _ip_allowed(self, ip: str | None) -> bool:
        if not self.networks:
            return True
        if ip is None:
            return False
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return any(addr in n for n in self.networks)

    def _client_for(self, headers: dict[bytes, bytes]) -> str | None:
        auth = headers.get(b"authorization", b"").decode("latin-1")
        scheme, _, token = auth.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        digest = _sha256(token.strip())
        for known, name in self.tokens.items():
            if hmac.compare_digest(known, digest):
                return name
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        ip = (scope.get("client") or (None, None))[0]
        path = scope.get("path", "")
        if not self._ip_allowed(ip):
            await _json(send, 403, {"error": "forbidden", "detail": "client IP not in allowed_cidrs"})
            self._log(error="http", status=403)
            return
        if path in self.public_paths:
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        client = "anonymous"
        if self.require_auth:
            client = self._client_for(headers)
            if client is None:
                await _json(send, 401, {"error": "unauthorized", "detail": "missing or invalid bearer token"},
                            extra=[(b"www-authenticate", b'Bearer realm="codehub"')])
                self._log(error="http", status=401)
                return

        # Buffer the request body so we can audit JSON-RPC calls, then replay it.
        body = b""
        if scope.get("method") == "POST":
            more = True
            while more:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return
                body += msg.get("body", b"")
                more = msg.get("more_body", False)
                if len(body) > MAX_BODY:
                    self._log(error="http", status=413)
                    await _json(send, 413, {"error": "request too large"})
                    return
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status_box = {"status": 0}
        response = bytearray()
        response_size = 0

        async def send_wrapper(message: Message) -> None:
            nonlocal response_size
            if message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                response_size += len(chunk)
                if response_size <= MAX_BODY:
                    response.extend(chunk)
            if message["type"] == "http.response.start":
                status_box["status"] = message["status"]
            await send(message)

        t0 = time.monotonic()
        scope = dict(scope)
        scope.setdefault("state", {})["codehub_client"] = client
        results = {"category": "unknown"}
        context_token = _audit_results.set(results)
        try:
            await self.app(scope, replay if scope.get("method") == "POST" else receive, send_wrapper)
        finally:
            _audit_results.reset(context_token)
        error = "http" if status_box["status"] >= 400 else None
        if response and response_size <= MAX_BODY:
            try:
                payload = json.loads(response)
                if isinstance(payload, dict):
                    result = payload.get("result")
                    if "error" in payload:
                        error = "rpc"
                    elif isinstance(result, dict) and result.get("isError"):
                        error = "tool"
            except ValueError:
                error = "invalid_response"
        session = headers.get(b"x-codehub-session") or headers.get(b"mcp-session-id")
        self._log(client=client, status=status_box["status"], error=error,
                  session=self._alias(session) if session else "unknown",
                  estimated_tokens=(response_size + 3) // 4, actual_tokens=None,
                  rpc=_rpc_summary(body), ms=round((time.monotonic() - t0) * 1000, 1), **results)

    def _alias(self, value: bytes) -> str:
        return hmac.new(self.audit_key, value, "sha256").hexdigest()[:20]

    def _log(self, **fields: Any) -> None:
        if self.audit is None:
            return
        for key in ("client", "project"):
            if fields.get(key):
                fields[key] = self._alias(fields[key].encode())
        fields["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self.audit.info(json.dumps(fields, ensure_ascii=False))


TOOLS = {
    "list_repos", "search_codebase", "grep_code", "read_file", "list_files", "find_symbol",
    "reindex", "list_projects", "get_project_overview", "search_flow", "search_code",
    "search_docs", "get_source",
}


def _rpc_summary(body: bytes) -> dict:
    try:
        request = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(request, dict):
        return {}
    method = request.get("method")
    if method != "tools/call":
        return {"method": method if method in ("tools/list", "initialize", "server/discover") else "other"}
    params = request.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    return {"method": method, "tool": tool if isinstance(tool, str) and tool in TOOLS else "unknown"}


async def _json(send: Send, status: int, payload: dict[str, Any],
                extra: list[tuple[bytes, bytes]] | None = None) -> None:
    data = json.dumps(payload).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]
    headers += extra or []
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": data})


def is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_startup_safety(cfg: Config, tokens: dict[str, str]) -> None:
    """Refuse to expose an unauthenticated server beyond loopback."""
    if is_loopback(cfg.server.host):
        return
    if not cfg.server.require_auth:
        raise SystemExit("refusing to start: require_auth=false while binding a non-loopback host")
    if not tokens:
        raise SystemExit("refusing to start: no tokens configured "
                         "(run `codehub token new <client-name>` first)")


def tokens_file_permissions_ok(path: Path | None) -> bool:
    if path is None or not path.exists() or os.name != "posix":
        return True
    return (path.stat().st_mode & 0o077) == 0
