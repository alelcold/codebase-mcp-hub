#!/usr/bin/env python3
"""Smoke-test a running codehub server from ANY machine (e.g. a teammate's PC).

    pip install "mcp>=2.3,<3"
    CODEHUB_TOKEN=chub_xxx python scripts/smoke_client.py http://codehub-mac.local:8765/mcp "斷線重連"
"""

from __future__ import annotations

import os
import sys
import time

import anyio
from mcp.client.client import Client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


async def main(url: str, query: str) -> None:
    token = os.environ.get("CODEHUB_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    http = create_mcp_http_client(headers=headers)
    async with Client(streamable_http_client(url, http_client=http)) as client:
        tools = await client.list_tools()
        print("tools:", ", ".join(t.name for t in tools.tools))
        res = await client.call_tool("list_repos", {})
        print(res.content[0].text, "\n")
        t0 = time.perf_counter()
        res = await client.call_tool("search_codebase", {"query": query, "top_k": 3})
        print(f"search_codebase({query!r}) in {(time.perf_counter() - t0) * 1000:.0f} ms\n")
        print(res.content[0].text[:3000])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    anyio.run(main, sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "reconnect")
