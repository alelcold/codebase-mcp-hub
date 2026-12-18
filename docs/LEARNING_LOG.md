# 學習紀錄

記錄實作過程中量到的數據和做過的判斷，日後寫技術文章或比較 Phase 2 時用。

## 2026-12-15 — Phase 1 第一版

### 實測環境

2 核雲端 Linux 容器、Python 3.13、mcp SDK 2.3.0。真實資料：
`cocos/cocos-engine`（v3.8.9，shallow clone）＋ `modelcontextprotocol/python-sdk`。

| 指標 | 數值 |
|---|---|
| 檔案 / chunks | 6,447 / 44,425 |
| 全量索引 | 27.6 s |
| 增量索引（無變動） | 0.6 s |
| DB | 197 MB |
| 查詢延遲 p50 / max | 13.7 ms / 20.9 ms |
| 遠端 `search_codebase` 往返（含 HTTP、auth、audit） | 14 ms |

### Eval 驅動的一次調整

8 題粗略的 eval（`expect` 是路徑子字串，條件寬鬆，只能當煙霧測試）：

| 版本 | hit@1 | hit@5 | MRR |
|---|---|---|---|
| BM25 + coverage + 定義命中 | 0.750 | 0.875 | 0.775 |
| ＋路徑覆蓋率加權、markdown 標題不再被拆成多個 symbol | 0.875 | 1.000 | 0.917 |

觀察：查 `streamable http session manager` 時，`docs/migration.md` 排在 `streamable_http_manager.py` 前面。
原因有兩個：(1) Markdown 標題整句被當成 symbol，又被空白拆開，在 symbol 欄位（權重 6）拿到過高分數；
(2) 檔名本身就是很強的訊號，但 BM25 只把它當一般欄位。修正後該題從第 5 名升到第 1 名。

**教訓**：題目太少、條件太寬，不能拿來宣稱品質。MacBook 上線後第一件事是用實際專案寫 20–50 題、條件嚴格的 eval。

### 踩到的坑

- **mcp SDK 2.x 改名**：`FastMCP` → `MCPServer`（`mcp.server.mcpserver`）；`CallToolResult.isError` → `is_error`；
  新 client 用 `server/discover` 握手。為了舊 client 加了 `initialize` 相容測試（3 個協定版本）。
- **YAML 的 `::1/128`** 寫在 flow list（`[a, ::1/128]`）會 parse 失敗，要加引號。
- **audit logger 是全域單例**：測試中第二個 server 實例的 log 寫到第一個的路徑。改成 handler 目標不同時就替換。
- **非 loopback + 無 token** 一律拒絕啟動，避免「先開起來測試」不小心把整個 codebase 公開在區網。
- Middleware 要先緩衝 request body 才能記錄 `tools/call` 的參數，記錄完要原樣 replay 給 MCP app。
