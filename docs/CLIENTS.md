# 讓其他電腦的 AI 連上 codehub

以下用 `http://codehub-mac.local:8765/mcp` 當範例 URL，`chub_xxx` 是 `codehub token new` 產生的 token。
建議把 token 放在環境變數 `CODEHUB_TOKEN`，不要寫進會 commit 的檔案。

## 先驗證連線

```bash
curl http://codehub-mac.local:8765/healthz          # {"status":"ok",...}
pip install "mcp>=2.3,<3"
CODEHUB_TOKEN=chub_xxx python scripts/smoke_client.py http://codehub-mac.local:8765/mcp "斷線重連"
```

401 = token 錯；403 = 這台電腦的 IP 不在 `allowed_cidrs`；連不上 = 防火牆、Mac 睡眠或網段不通。

## Claude Code

```bash
claude mcp add --transport http --scope user codehub http://codehub-mac.local:8765/mcp \
  --header "Authorization: Bearer chub_xxx"
claude mcp list
```

若 header 沒帶上（某些版本的已知問題），改用 JSON：

```bash
claude mcp add-json --scope user codehub \
  '{"type":"http","url":"http://codehub-mac.local:8765/mcp","headers":{"Authorization":"Bearer chub_xxx"}}'
```

團隊共用：在專案根目錄放 `.mcp.json`，token 用環境變數展開：

```json
{
  "mcpServers": {
    "codehub": {
      "type": "http",
      "url": "http://codehub-mac.local:8765/mcp",
      "headers": { "Authorization": "Bearer ${CODEHUB_TOKEN}" }
    }
  }
}
```

## Codex（CLI / IDE extension，共用 `~/.codex/config.toml`）

```toml
[mcp_servers.codehub]
url = "http://codehub-mac.local:8765/mcp"
bearer_token_env_var = "CODEHUB_TOKEN"
```

或 `codex mcp add codehub --url http://codehub-mac.local:8765/mcp --bearer-token-env-var CODEHUB_TOKEN`。
較舊版本的 Codex 需要另外在最上層加 `experimental_use_rmcp_client = true`。

## Cursor（`~/.cursor/mcp.json` 或專案 `.cursor/mcp.json`）

```json
{
  "mcpServers": {
    "codehub": {
      "url": "http://codehub-mac.local:8765/mcp",
      "headers": { "Authorization": "Bearer chub_xxx" }
    }
  }
}
```

## Claude Desktop

Claude Desktop 的「自訂連接器」是從雲端連線，連不到公司內網的 Mac。改用本機橋接 `mcp-remote`（需要 Node.js）：

```json
{
  "mcpServers": {
    "codehub": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://codehub-mac.local:8765/mcp",
               "--allow-http", "--header", "Authorization:${CODEHUB_AUTH}"],
      "env": { "CODEHUB_AUTH": "Bearer chub_xxx" }
    }
  }
}
```

## 給 agent 的使用提示（可放進專案的 CLAUDE.md / AGENTS.md）

```markdown
## Codebase 查詢
- 跨專案問題先用 codehub MCP：list_repos → search_codebase → read_file 確認上下文。
- 找定義用 find_symbol，找呼叫點或字串用 grep_code。
- search_codebase 是字面檢索：沒找到就換識別字、檔名、中英文同義詞再試。
- 回答時附上 `repo:path:line`。
```
