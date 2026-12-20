# codebase-mcp-hub

把多個專案的 codebase 集中在一台 MacBook 上建索引，透過 **MCP（Streamable HTTP）** 開放給其他電腦上的 AI（Claude Code、Codex、Cursor、Claude Desktop…）查詢。

**Phase 1 刻意不用向量資料庫**：檢索用 SQLite FTS5（BM25）加上程式碼專用的斷詞與輕量重排序。Mac 上不需要 GPU、不需要 embedding API，也不用多架一個資料庫服務。RAG 的「生成」交給呼叫端的 AI，這台伺服器只負責「檢索」。

```
 其他電腦的 AI agent ──HTTP + Bearer token──▶  MacBook: codehub serve  ──▶ SQLite FTS5 index
 (Claude Code / Codex / Cursor)                 (MCP tools, 唯讀)            ▲
                                                                             │ launchd 每 15 分鐘
                                                 codehub index ──git pull──┘ 增量索引
```

## V1.0.6

[導入與驗收](docs/V1.0.6.md) · [查證 Skill](skills/codehub-evidence/SKILL.md) · [合成範例](examples/demo)

更新後先執行 `codehub index` 建立快照，再重啟服務。管理者用 `codehub token register device_01` 登記裝置。所有已授權裝置共享該實例的可查範圍。

## 提供的 MCP tools

| tool | 用途 |
|---|---|
| `list_projects` | 列出設定中的專案、索引狀態與版本 |
| `get_project_overview` | 查詢分支、commit、快照識別碼與各語言檔案數 |
| `search_flow` | 限定搜尋 `*.flow.md` 的功能入口、條件與事件 |
| `search_docs` | 搜尋 Markdown 與文字文件 |
| `search_code` | 查詢程式碼摘要、行號與符號 |
| `get_source` | 讀取指定快照的行號範圍，過期時要求重查 |
| `list_repos` | 列出已索引的 repo、檔案/chunk 數、branch、HEAD、索引時間 |
| `search_codebase` | 自然語言或識別字查詢（中英文皆可），回傳排序後的程式片段與行號 |
| `find_symbol` | 找 class / function / method 的定義位置 |
| `grep_code` | 精確字串或 regex 搜尋（ripgrep） |
| `read_file` | 讀取已索引檔案（帶行號、分頁） |
| `list_files` | 列出 repo 內已索引的檔案 |
| `reindex` | 選用，`expose_reindex: true` 才會出現 |

原則是**有索引才對外**：被排除、過大、二進位或疑似機密的檔案（`.env`、`*.pem`、`*secrets*`…）既搜不到，也讀不到、grep 不到。

## 快速開始（本機試跑）

```bash
git clone <this repo> && cd codebase-mcp-hub
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

cp config.example.yaml config.yaml        # 編輯 repos 區段
codehub index                             # 第一次全量，之後都是增量
codehub search "斷線重連" --show 20        # 本機確認檢索品質
codehub token new cody-pc                 # 產生 client token（只存 hash）
codehub serve                             # http://0.0.0.0:8765/mcp
```

在其他電腦驗證：

```bash
CODEHUB_TOKEN=chub_xxx python scripts/smoke_client.py http://<mac-name>.local:8765/mcp "reconnect"
```

正式部署到 MacBook（launchd 常駐、開機自動啟動、定時索引）：見 [docs/DEPLOY_MACOS.md](docs/DEPLOY_MACOS.md)。
各家 AI client 的連線設定：見 [docs/CLIENTS.md](docs/CLIENTS.md)。

## 文件

| 文件 | 內容 |
|---|---|
| [docs/PLAN.md](docs/PLAN.md) | 目標、範圍、分階段計畫與驗收標準 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 元件、資料流、索引 schema、排序公式 |
| [docs/DECISIONS.md](docs/DECISIONS.md) | 架構決策紀錄（為什麼先不用向量 DB、為什麼 stateless HTTP…） |
| [docs/DEPLOY_MACOS.md](docs/DEPLOY_MACOS.md) | MacBook 部署、網路、安全、維運 |
| [docs/CLIENTS.md](docs/CLIENTS.md) | Claude Code / Codex / Cursor / Claude Desktop 設定 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Phase 2+：hybrid 檢索、向量、tree-sitter、reranker |
| [docs/LEARNING_LOG.md](docs/LEARNING_LOG.md) | 實作過程的量測數據與學到的事 |

## 開發

[跨平台搜尋、HTTP 稽核與評估驗證](docs/VERIFICATION.md) 提供測試步驟、零命中查詢篩選方式和預期結果。舊題庫預設使用子字串比對，正式評估用 `--match exact` 比對完整相對路徑。

```bash
pytest                                     # 單元測試 + 真實 HTTP/MCP 端到端測試
cp eval/queries.example.yaml eval/queries.yaml       # 改成實際已索引的 repo 與完整相對路徑
codehub eval eval/queries.yaml --match exact          # 檢索品質 hit@k / MRR（換演算法前後都跑）
```

需求：Python 3.11+、`mcp` Python SDK 2.x。建議安裝 `ripgrep`。
