# 架構決策紀錄（ADR）

## ADR-001：Phase 1 用 SQLite FTS5（BM25），不用向量資料庫

**情境**：目標是讓「大量專案」先能被遠端 AI 查詢；之前的 local-codebase-rag 走 embedding + 向量庫路線。

**決定**：Phase 1 只做字面檢索（BM25）＋ symbol 表 ＋ grep。

**理由**
- 呼叫端是 coding agent，會**自己換關鍵字、多次查詢、再讀檔**；agent 加上好的字面檢索，對程式碼問題通常已經夠用。程式碼裡的識別字本來就是精確詞彙。
- 零額外服務：一個 SQLite 檔，備份、搬移、重建都簡單；不需要 GPU 或 embedding API，原始碼也不會送去外部 embedding 服務。
- 增量索引便宜：改一個檔只重算那個檔的 chunk，不用重新 embedding。
- 先累積 eval 和 audit log 裡真實的 miss 查詢，Phase 2 再**用數據**判斷向量有沒有幫助。

**代價**：「意思相同、用字不同」的查詢會漏（例：問「付款」但程式寫 `purchase`）。緩解方法：server instructions 要求 agent 換同義詞重試、中英文都試。

## ADR-002：斷詞放在 Python，FTS5 只存預處理後的詞串

FTS5 內建 tokenizer 不懂 camelCase，也不會切中文。自寫 FTS5 tokenizer 要寫 C extension。
改成索引與查詢共用 `textproc.terms()`，可單元測試，換規則只要 `codehub index --full`。

## ADR-003：中文用 bigram，不用斷詞器

註解和文件裡的中文量不大，bigram（`斷線重連` → `斷線 線重 重連`）召回率高、沒有字典依賴，繁簡都能用。
代價是索引略大、偶有雜訊 bigram；BM25 會壓低常見 bigram 的權重。

## ADR-004：Symbol 先用 regex，tree-sitter 延到 Phase 2

regex 涵蓋主要語言的 class/function/method 定義，對 chunk 邊界和 `find_symbol` 已經夠用。
tree-sitter 能拿到精確範圍與引用關係，但多一組原生相依（Mac 上要編譯 grammar）。等 eval 顯示 chunk 邊界是瓶頸再換。

## ADR-005：Stateless Streamable HTTP + JSON 回應

所有 tools 都是一問一答，不需要 server→client 推播。stateless 讓伺服器隨時可重啟（launchd KeepAlive），
多 client 不佔 session 記憶體，也方便日後放到反向代理後面。

## ADR-006：自寫 ASGI middleware 做驗證，不用 SDK 的 OAuth

SDK 內建的 auth 是給 OAuth 2.1 Resource Server 用的，要有 issuer。內網團隊工具用「一人一把靜態 token」最實際：
- token 只存 sha256，`codehub token new` 產生時只顯示一次；
- constant-time 比對；
- 同一層處理 CIDR 白名單與 audit log。V1.0.6 起依 ADR-010 保存統計。
middleware 不依賴 SDK 內部 API，SDK 升版不受影響。

## ADR-007：「有索引才對外」

`read_file` / `grep_code` 只接受索引裡有的檔案。排除規則一處設定、到處生效；
機密檔規則（`.env`、金鑰、`*secrets*`…）寫死在程式裡，設定檔無法關閉；另外也擋 `..`、絕對路徑和 symlink 逃逸。

## ADR-008：伺服器只做檢索，生成交給 client

MCP 的分工本來就是 server 提供 context、client 的模型負責推理。Mac 上不跑 LLM，延遲低、成本低，
使用者也能用自己習慣的 agent。若之後要給非工程師用的「直接問答」介面，再在 Phase 3 加一層（例如本機 Ollama 或 API）。

## ADR-009：MCP Python SDK 2.x

開發時最新的是 2.3（`MCPServer`，舊名 `FastMCP`）。`pyproject.toml` 鎖 `mcp>=2.3,<3`。
相容性靠測試保障：官方 2.x client 走 `server/discover`，再加上舊版 `initialize` 握手的三個協定版本。

## ADR-010：V1.0.6 快照與去識別化

Git HEAD 無法識別未提交內容，直接讀取工作目錄還可能在搜尋後讀到另一版。因此每個專案在同一筆 SQLite 交易內保存切片、原文和版本。每輪重算檔案雜湊，沿用內容相同的切片，代價為額外讀取與儲存空間。只保留最近成功版本，版本不符時請求重新搜尋。

裝置採管理者登記。HTTP 統計使用程序內隨機金鑰產生代號，移除查詢和 IP。服務重啟後跨次關聯能力降低，零命中原因改用部署端人工抽樣。
