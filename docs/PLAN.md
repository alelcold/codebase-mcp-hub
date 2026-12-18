# 計畫：多專案 Codebase RAG + 對外 MCP Server（Phase 1）

## 1. 目標

1. 一台 MacBook 集中存放並索引**大量專案**的 codebase（遊戲前端、建置系統、Unity client…）。
2. **先做 RAG 的檢索**，暫不引入向量資料庫，用最少的基礎設施把能用的版本跑起來。
3. 開一個 **MCP Server 對外開放**，讓其他電腦上的 AI agent 用標準協定查詢 codebase。
4. 每一步都能**量測與驗證**（測試、eval 指標、audit log），方便日後比較 Phase 2 的向量/hybrid 方案。

## 2. 範圍

| 做 | 先不做 |
|---|---|
| 多 repo 設定、增量索引、git pull 同步 | 向量資料庫 / embedding |
| BM25 檢索 + 程式碼斷詞 + 中文 bigram | 伺服器端 LLM 生成答案 |
| symbol 表（regex）、grep、讀檔 | tree-sitter AST 解析 |
| Streamable HTTP + Bearer token + IP 白名單 + audit log | OAuth / SSO、多租戶權限 |
| launchd 常駐、定時索引 | Web UI |
| 單元測試、端到端測試、檢索 eval | 自動化 CI 部署到 Mac |

## 3. 架構摘要

```
repos (git) ──▶ indexer ──▶ SQLite (files / chunks / symbols / FTS5)
                                     │ WAL：讀寫不互鎖
                                     ▼
remote AI ──HTTPS/HTTP──▶ GuardMiddleware(IP, token, audit) ──▶ MCP tools ──▶ search / grep / read
```

詳見 [ARCHITECTURE.md](ARCHITECTURE.md)，取捨理由見 [DECISIONS.md](DECISIONS.md)。

## 4. 分階段計畫

| 階段 | 內容 | 驗收標準 | 狀態 |
|---|---|---|---|
| P1-1 索引核心 | 檔案掃描（git ls-files）、排除規則、機密過濾、chunking、symbol 抽取、FTS5 | 測試 repo 中機密/vendor/二進位檔不入索引；增量更新只處理變動檔 | ✅ |
| P1-2 檢索 | BM25 欄位權重、識別字拆字、CJK bigram、重排序（coverage / path / 定義命中）、每檔上限 | 7 個代表性查詢 top-1 正確；真實 repo eval hit@5 ≥ 0.8 | ✅ |
| P1-3 MCP Server | 6 個唯讀 tools、stateless Streamable HTTP、server instructions | 官方 MCP client 端到端通過；舊版 `initialize` 握手（2025-03-26/06-18/11-25）通過 | ✅ |
| P1-4 安全 | Bearer token（只存 sha256）、CIDR 白名單、路徑穿越/symlink 防護、無 token 拒絕對外啟動、audit log | 401/403 測試、`../`、絕對路徑、symlink 逃逸、`.env` 皆被拒 | ✅ |
| P1-5 部署 | launchd（server + 15 分鐘 reindex）、install.sh、client 設定文件 | Mac 上 `install.sh` 後其他電腦 `smoke_client.py` 成功 | ⏳ 等 MacBook |
| P1-6 試營運 | 匯入實際專案、建立 20–50 題 eval、收集 audit log 中的 miss 查詢 | 實際專案 eval hit@5 ≥ 0.8；團隊 3 人以上實際使用一週 | ⏳ |
| P2 | Hybrid（BM25 + 向量）、tree-sitter、reranker，見 [ROADMAP.md](ROADMAP.md) | 同一份 eval 上 MRR 有可量測提升才合併 | 規劃中 |

## 5. MacBook 到貨後的步驟（checklist）

1. `brew install python@3.12 ripgrep git`；（選）安裝 Tailscale。
2. 把專案 clone 到 `~/repos/<name>`（**不要**放 `~/Documents`、`~/Desktop`、iCloud 目錄：macOS 隱私保護會擋 launchd 讀取）。
3. 確認 Mac 對這些 repo 有 `git pull` 權限（建議唯讀 deploy key 或唯讀帳號）。
4. `git clone` 本專案 → `./deploy/macos/install.sh`（第一次會產生 `config.yaml`，編輯 repos 後再跑一次）。
5. 為每台要連線的電腦 `codehub token new <名稱>`，重啟服務。
6. 在其他電腦依 [CLIENTS.md](CLIENTS.md) 設定，先跑 `scripts/smoke_client.py`。
7. 寫實際專案的 `eval/queries.yaml`（20 題起），記錄基準分數到 LEARNING_LOG。
8. 電源設定：接電時不睡眠（見 DEPLOY_MACOS.md）。

## 6. 風險與對策

| 風險 | 對策 |
|---|---|
| 程式碼外洩（內網被掃、token 外流） | 預設只綁定需要的網段；token 一人一把、可撤銷；audit log；建議走 Tailscale 而非開 port 到公網 |
| 機密檔被索引 | 內建 secret 規則不可關閉；有索引才對外；上線前用 `codehub search password`、`grep_code` 自查 |
| 字面檢索漏掉語意相近的問法 | server instructions 引導 agent 換關鍵字重試；從 audit log 收集 miss 查詢 → Phase 2 依數據決定是否上向量 |
| 大型 repo 索引慢 / DB 變大 | 增量索引（size+mtime → sha1）；排除產生檔；實測 6.4k 檔 / 4.4 萬 chunks ≈ 27 秒、DB ≈ 200 MB |
| MacBook 睡眠、休眠 | pmset 設定、launchd KeepAlive、`/healthz` 監控 |
