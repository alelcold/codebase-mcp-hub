# 架構

## 元件

```mermaid
flowchart LR
  subgraph Mac["MacBook（launchd）"]
    R[(~/repos/*\ngit working trees)]
    IDX["codehub index\n(每 15 分鐘)"]
    DB[(data/index.sqlite3\nWAL)]
    SRV["codehub serve\nuvicorn + MCP SDK"]
    G["GuardMiddleware\nIP 白名單 · Bearer token · audit"]
    R -- git ls-files / pull --> IDX --> DB
    G --> SRV -- read-only --> DB
    SRV -- grep_code --> R
  end
  A1["Claude Code"] & A2["Codex"] & A3["Cursor / 其他"] -- "POST /mcp\nAuthorization: Bearer" --> G
```

| 模組 | 職責 |
|---|---|
| `config.py` | 讀 YAML；內建排除清單（node_modules、Unity `Library/`、Cocos `library/`、min.js…）與**不可關閉**的機密規則 |
| `paths.py` | glob 比對（`**` 語意）、`safe_join`（擋 `..`、絕對路徑、symlink 逃逸、機密檔） |
| `textproc.py` | 斷詞：識別字整字 + 拆字（camelCase / snake_case）、CJK bigram、停用詞、FTS5 查詢組裝 |
| `chunker.py` | 語言偵測、regex symbol 抽取（TS/JS/C#/Python/Go/Rust/Lua/Java/Kotlin/C++/Markdown）、以 symbol 為邊界切 chunk |
| `indexer.py` | 增量索引：重算檔案 SHA-1，僅對內容有變更的檔案重新切 chunk；刪除已移除檔；記錄 git branch/HEAD |
| `store.py` | SQLite schema、WAL |
| `search.py` | BM25 + 重排序、symbol 查詢 |
| `access.py` | grep（ripgrep，無則 Python fallback）、讀檔、列檔，全部限縮在「已索引檔案」。ripgrep 有部分檔案讀不到時仍保留已找到的結果；ripgrep 不支援的 regex（如 look-ahead）改用 Python 比對 |
| `security.py` | ASGI middleware：CIDR、token（sha256 比對、constant-time）、body 緩衝後寫 audit log；`search_codebase`／`find_symbol`／`grep_code` 另記 `result_count`（grep 加 `truncated`），欄位定義見 [VERIFICATION.md](VERIFICATION.md) |
| `server.py` | MCP tools、instructions、`/healthz`、stateless Streamable HTTP |
| `flows.py`、`evidence.py` | 流程標頭、分區搜尋、快照讀取及版本核對 |
| `evaluate.py` | hit@k / MRR |

## 資料模型

```
repos(name, root, git_head, git_branch, indexed_at, file_count, chunk_count)
files(id, repo, path, lang, size, mtime, sha1, lines)          UNIQUE(repo, path)
versions(repo, generation, dirty, chunk_lines, overlap, failed)
snapshots(file_id, body, flow)
chunks(id, file_id, start_line, end_line, symbols, content)
symbols(id, file_id, name, name_lower, kind, line, signature)
chunks_fts USING fts5(path_terms, symbol_terms, body_terms)    rowid = chunks.id
```

`chunks_fts` 存的是**預處理後的詞串**而非原文，所以 FTS5 只負責倒排索引與 BM25，
斷詞邏輯完全在 Python（可測、可調、與查詢端一致）。原文在 `chunks.content`，用來產生片段。

## 斷詞範例

| 原文 | 索引詞 |
|---|---|
| `reconnectWithBackoff` | `reconnectwithbackoff reconnect with backoff` |
| `HTTPServer_v2` | `httpserver_v2 http server v 2` |
| `// 斷線重連` | `斷線 線重 重連` |
| `src/net/SocketClient.ts`（path 欄位） | `src net socketclient socket client ts` |

查詢端走同一套流程，再去掉停用詞（how / where / 如何 / 哪裡…），組成 `"t1" OR "t2" OR …`。

## Chunking

1. 找出 symbol 起始行（class、function、method、Markdown 標題）當邊界。
2. 邊界往上吸收緊鄰的註解 / decorator / attribute（doc comment 跟著程式碼走）。
3. 太小的片段（< 8 行）與相鄰片段合併；超過 `chunk_lines`（預設 80）的切成重疊視窗（overlap 15）。

## 排序公式

```
score = bm25(path×2, symbols×6, body×1)
        × (1 + 0.8 × 詞覆蓋率)              # chunk 含多少比例的查詢詞
        × (1 + 0.6 × 路徑覆蓋率)            # 查詢詞出現在檔案路徑
        × (1.6 若查詢中的識別字正是此 chunk 定義的 symbol)
然後每個檔案最多取 2 個 chunk，取前 top_k。
```

每個因子都可解釋，也可以單獨關掉來比較 eval 分數。路徑覆蓋率是用 eval 量出來才加的（見 LEARNING_LOG）。

## 並行與一致性

- SQLite WAL：`codehub index`（寫）與 `codehub serve`（唯讀連線，每次呼叫開一條）互不阻塞。
- 單一 repo 的索引、原始碼快照及版本在同一個 SQLite transaction 提交。建置失敗會回復並標記 stale。跨 repo 獨立提交。
- tools 是 async，DB 與檔案 I/O 丟到 thread（`anyio.to_thread`），不阻塞 event loop。

## 傳輸

- `stateless_http=True` + `json_response=True`：每個 POST 獨立處理，不保留 session。
  伺服器重啟、多台 client 同時連都沒有狀態問題；這些 tools 本來就是一問一答，不需要 SSE。
- 新版 SDK client 走 `server/discover`；舊版 client 走 `initialize`，兩種都測過。
