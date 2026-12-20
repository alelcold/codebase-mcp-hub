# 跨平台搜尋、HTTP 稽核與檢索評估驗證

2026-12-19 · 基準 `bde73bd` · 分支 `feature/hub-v1.0.6`

## 給 Claude 的驗證步驟

先閱讀 [V1.0.6 驗收清單](V1.0.6.md)。

在獨立目錄執行下列命令。測試使用暫存範例專案、SQLite 和本機回環 HTTP。Python 3.12 與 ripgrep 已安裝時，可用 uv 直接執行。

```sh
git clone --branch feature/hub-v1.0.6 https://github.com/alelcold/codebase-mcp-hub.git hub-review
cd hub-review
git rev-parse HEAD
git diff bde73bd...HEAD --stat
rg --version
uv venv --python 3.12
uv pip install -e ".[dev]"
uv run --no-sync python -m pytest -o addopts= -q -ra
```

記錄 commit、作業系統、Python、ripgrep 版本及通過、失敗、跳過數。若有差異，附最小重現步驟和檔案行號。以下命令可逐項複驗。

### 1. 跨平台搜尋

```sh
uv run --no-sync python -m pytest tests/test_index_search.py -k "grep or symlink" -v
```

- Windows 的 ripgrep JSON 會回傳反斜線。程式以原生 Path 轉成索引採用的 POSIX 相對路徑，再檢查可搜尋檔案清單及 glob，並使用 UTF-8 讀取 JSON。
- 確認搜尋 `setTimeout` 命中 `src/net/SocketClient.ts` 第 17 行，正規表示式命中 `tools/deploy.py`，排除檔案的字串查無結果。另有測試強制走 Python 備援。
- ripgrep 有任何檔案讀取失敗（例如權限不足）時會回傳結束碼 2，但仍輸出已找到的命中與 summary 事件。程式以 summary 判斷搜尋是否跑完：跑完就保留結果並寫入 warning log；沒跑完且是 regex（例如 ripgrep 不支援的 look-ahead），改用 Python 逐檔比對；沒跑完的固定字串搜尋則回報工具錯誤。對應測試：`per_file_errors`（模擬結束碼 2）、`cannot_search`、`unreadable_directory`（非 root 的 POSIX 環境實際建立無權限目錄，root 與 Windows 跳過）、`unsupported_by_rg`。
- 連結指向 repo 外時，讀檔必須因解析後路徑越界遭拒。Windows 若回報 WinError 1314，測試改用目錄接合點，其他錯誤照常失敗。

### 2. HTTP audit.jsonl

```sh
uv run --no-sync python -m pytest tests/test_http_server.py -v
```

使用官方 MCP client 測試。確認同時送出的兩個搜尋各自得到 1、0，無效 top_k 和讀檔事件都省略 result_count。每個 HTTP 請求持有獨立的計數資料，工具執行完畢後寫回同一筆日誌。

| 工具 | 頂層 result_count 的單位 |
|---|---|
| search_codebase | 回傳片段，受 top_k 限制 |
| find_symbol | 回傳符號，受 limit 限制 |
| grep_code | 回傳命中行。truncated 為 true 表示已達上限或逾時，結果可能不完整 |

既有日誌、驗證失敗與其他工具可能缺少此欄位。HTTP 200 也可能包含 MCP 工具錯誤。以下命令只挑出回傳零個片段的搜尋，包含無可用詞的輸入。將候選問題加入題庫前，先人工判斷是否有明確的正確檔案。稽核紀錄僅提供匿名統計，實際題目由使用者在部署端另行整理。

```sh
jq -c 'select(.rpc.tool == "search_codebase" and .result_count == 0) | {ts, category, project}' data/logs/audit.jsonl
```

### 3. 路徑評分

```sh
uv run --no-sync python -m pytest tests/test_evaluate.py -v
```

測試中的兩題以 substring 評分時 hit@5 為 1。切到 exact 後，只有檔名的 SocketClient.ts 無法匹配子目錄中的檔案，另一題完整路徑排第一，因此 hit@5 與 MRR 都是 0.5。另測 Windows 路徑、空題庫、錯誤的 expect、未知 repo 和越界路徑。

正式量測請先用已建索引的專案準備 20–50 題。每題指定 repo，避免不同專案內相同路徑相互命中。expect 為可接受的完整相對路徑清單，區分大小寫，允許兩種路徑分隔符，前後空白會先去掉。省略 repo 時跨所有已索引專案搜尋。

```sh
codehub -v eval eval/queries.yaml -k 5 --match exact
codehub -v eval eval/queries.yaml -k 5 --match substring
```

預設 substring 供舊題庫重測。每題以首個匹配片段的排名計算倒數，前 k 個片段都未命中時記 0。同一檔案的多個片段各占一個排名。比較演算法時固定索引版本、題庫、k 和比對模式。

## 歷史紀錄（0.1.0）

Windows、Python 3.12.10，基準版 33 通過、2 失敗。修改後 43 通過、0 跳過，含本機 MCP HTTP 端到端測試。跨平台結果請查對應 commit 的 GitHub Actions。MacBook launchd 部署及實際專案評分另列為後續驗收。
