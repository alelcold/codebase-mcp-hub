# MacBook 部署

## 1. 前置

```bash
xcode-select --install                 # git
brew install python@3.12 ripgrep
# 選用：brew install --cask tailscale
```

repo 放在 `~/repos/`。**不要**放 `~/Documents`、`~/Desktop`、`~/Downloads` 或 iCloud Drive：
macOS 的隱私保護（TCC）會擋 launchd 背景程式讀取這些目錄，索引會變成 0 個檔案。

`git_pull: true` 的 repo 要能在背景無互動地 pull：建議每個 repo 設**唯讀** deploy key，
或在 `~/.ssh/config` 設 `UseKeychain yes` / `AddKeysToAgent yes`。

## 2. 安裝

```bash
git clone <this repo> ~/codebase-mcp-hub && cd ~/codebase-mcp-hub
./deploy/macos/install.sh        # 第一次：產生 config.yaml 後結束
vim config.yaml                  # 設定 repos、allowed_cidrs
./deploy/macos/install.sh        # 第二次：建 venv、token、首次索引、註冊 launchd
```

會註冊兩個 LaunchAgent（登入後執行、當機自動重啟）：

| label | 作用 |
|---|---|
| `com.codehub.server` | `codehub serve`，KeepAlive |
| `com.codehub.reindex` | 每 900 秒 `codehub index`（增量 + git pull） |

常用指令：

```bash
launchctl kickstart -k gui/$(id -u)/com.codehub.server     # 重啟（新增 token 後要做）
launchctl kickstart gui/$(id -u)/com.codehub.reindex       # 立即重新索引
tail -f data/logs/server.err.log data/logs/reindex.log
tail -f data/logs/audit.jsonl | jq .                        # 誰在查什麼
# 回傳 0 個片段的搜尋（補 eval 題庫的候選）
jq -c 'select(.rpc.tool == "search_codebase" and .result_count == 0) | {ts, args: .rpc.args}' data/logs/audit.jsonl
./deploy/macos/install.sh uninstall
```

audit.jsonl 每筆記錄 client、來源 IP、HTTP 狀態、tool 名稱、參數摘要（截斷 500 字元）與耗時。
`search_codebase`、`find_symbol`、`grep_code` 另有 `result_count`（回傳的片段、符號或命中行數），
`grep_code` 另有 `truncated`。驗證失敗、其他 tool 或工具報錯的請求沒有這兩個欄位；HTTP 200 也可能是 MCP 工具錯誤。

> LaunchAgent 要在使用者登入後才會跑。MacBook 當伺服器時建議開啟自動登入，
> 或改成 `/Library/LaunchDaemons`（要 root，並設定 `UserName`）。

## 3. 電源

```bash
sudo pmset -c sleep 0 disksleep 0     # 接電源時不睡眠
sudo pmset -c womp 1                  # 允許網路喚醒
pmset -g                              # 確認
```

闔上螢幕仍要運作，需外接螢幕/電源（clamshell），或在「系統設定 → 電池 → 選項」開啟「在顯示器關閉時防止自動睡眠」。

## 4. 網路與安全

| 情境 | 建議 |
|---|---|
| 同一個辦公室區網 | `host: 0.0.0.0`，`allowed_cidrs` 只放公司網段；macOS 防火牆允許 python 連入 |
| 遠端 / 跨辦公室 | **Tailscale**：流量加密、免開 port；`allowed_cidrs` 加 `100.64.0.0/10` |
| 需要 HTTPS | 前面放 Caddy（`reverse_proxy 127.0.0.1:8765`），codehub 改綁 `127.0.0.1`；注意此時 IP 白名單看到的是 127.0.0.1，改由 Caddy 限制來源 |
| 對公網開放 | **不建議**。程式碼是公司資產；真的需要時至少要 HTTPS + token + 來源 IP 限制 |

區網用純 HTTP 時 token 是明文傳輸，同網段可被側錄；有疑慮就走 Tailscale。

**Token 管理**

```bash
codehub token new alice-mbp     # 一人/一台一把；token 只顯示一次，檔案只存 sha256
codehub token list
# 撤銷：從 secrets/tokens.txt 刪掉那一行 → 重啟 server
```

**上線前自查**

```bash
codehub search "password secret apikey token" -k 20
codehub stats
```

有不該出現的檔案就加到 `index.extra_exclude` 或 repo 的 `exclude`，再 `codehub index --full`。

## 5. 容量參考

在 2 核雲端容器上實測（M 系列 Mac 會更快）：

| 資料 | 數值 |
|---|---|
| cocos-engine + mcp python-sdk | 6,447 檔、44,425 chunks |
| 首次全量索引 | 27 秒 |
| 無變動的增量索引 | 0.6 秒 |
| DB 大小 | 197 MB |
| 查詢延遲（p50 / max） | 14 ms / 21 ms |

粗估每 1 萬個原始碼檔約 300 MB DB；1TB 磁碟不是瓶頸。
