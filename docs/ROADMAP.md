# Roadmap

每一項都要拿**同一份 eval**（`codehub eval`）做前後比較，數據有改善才合併。

## V1.0.6

完成範圍與移交步驟見 [V1.0.6](V1.0.6.md)。使用管理者註冊裝置，進階身分整合及各 repo ACL 留待後續。

## Phase 1.x：小改進（不加新基礎設施）

- [ ] 依匿名彙總的零結果率，於部署環境人工撰寫對應 eval 題目
- [ ] 同義詞表（`synonyms.yaml`：付款↔purchase/payment、登入↔login/auth）：在查詢端展開
- [ ] `find_references`：用 symbol 名稱做 grep，排除定義行
- [ ] `repo_overview` tool：README、目錄樹、主要語言比例、最近 commit
- [ ] `git_log` / `blame` tool（唯讀）：「這段誰在什麼時候改的」
- [ ] 索引時記錄 commit 時間，讓 agent 知道資料新鮮度
- [ ] Prometheus `/metrics`（查詢數、延遲、空結果率）

## Phase 2：Hybrid 檢索

1. **Embedding 只算 chunk 摘要或 symbol + docstring**（不是整段程式碼），控制成本。
2. 向量存在同一個 SQLite（`sqlite-vec`），維持「一個檔案」的部署方式；規模真的不夠再換 Qdrant / pgvector。
3. 融合方式：Reciprocal Rank Fusion（BM25 rank + vector rank），參數用 eval 調。
4. Embedding 來源二選一：本機（Ollama `nomic-embed-text` / `bge-m3`，M 系列 Mac 可跑）或 API（程式碼會離開公司，要先確認政策）。
5. 驗收：eval MRR 提升 ≥ 0.05，且 p95 延遲 < 300 ms。

## Phase 2.5：結構化理解

- tree-sitter 取代 regex：精確的 chunk 範圍、巢狀 class/method、import 關係
- 呼叫圖 / 相依圖：`who_calls`、`depends_on`
- Cross-encoder reranker（本機 `bge-reranker`）只重排前 50 筆

## Phase 3：更多使用者

- 非工程師用的 Web 問答介面（伺服器端生成，本機 LLM 或 API）
- 每個 token 可存取的 repo 範圍（repo 層級 ACL）
- Webhook（GitLab/GitHub push）觸發即時索引，取代輪詢
- 結合 build-system：CI 失敗 log → 自動 `search_codebase` 找可能原因
