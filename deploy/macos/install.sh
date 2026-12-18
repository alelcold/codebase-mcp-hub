#!/usr/bin/env bash
# codehub — macOS 一鍵安裝（MacBook 當 codebase MCP 伺服器）
#
#   ./deploy/macos/install.sh            # 安裝 venv + launchd（伺服器 + 每 15 分鐘增量索引）
#   ./deploy/macos/install.sh uninstall  # 移除 launchd 服務（保留資料）
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
AGENTS="$HOME/Library/LaunchAgents"
LABEL_SERVER="com.codehub.server"
LABEL_INDEX="com.codehub.reindex"
UID_NUM="$(id -u)"

unload() {
  for label in "$LABEL_SERVER" "$LABEL_INDEX"; do
    launchctl bootout "gui/$UID_NUM/$label" 2>/dev/null || true
    rm -f "$AGENTS/$label.plist"
  done
}

if [[ "${1:-}" == "uninstall" ]]; then
  unload
  echo "已移除 launchd 服務。資料仍在 $REPO_DIR/data，可手動刪除。"
  exit 0
fi

# 1) Python >= 3.11
PY="${PYTHON:-}"
if [[ -z "$PY" ]]; then
  for cand in python3.13 python3.12 python3.11 python3; do
    if command -v "$cand" >/dev/null && "$cand" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
      PY="$(command -v "$cand")"; break
    fi
  done
fi
[[ -n "$PY" ]] || { echo "需要 Python 3.11+：brew install python@3.12"; exit 1; }
echo "Python: $PY"

command -v rg >/dev/null || echo "建議安裝 ripgrep（grep_code 會快很多）：brew install ripgrep"

# 2) venv + 套件
cd "$REPO_DIR"
[[ -d .venv ]] || "$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e .
CODEHUB="$REPO_DIR/.venv/bin/codehub"

# 3) 設定檔與 token
[[ -f config.yaml ]] || { cp config.example.yaml config.yaml; echo "已建立 config.yaml，請編輯 repos 後重新執行本腳本。"; exit 0; }
mkdir -p data/logs secrets && chmod 700 secrets
if [[ ! -s secrets/tokens.txt ]]; then
  echo "建立第一個 client token（名稱：$(whoami)-local）"
  "$CODEHUB" -c config.yaml token new "$(whoami)-local"
fi

# 4) 先建一次索引
"$CODEHUB" -c config.yaml index

# 5) launchd
mkdir -p "$AGENTS"
unload
render() {
  sed -e "s#__REPO_DIR__#$REPO_DIR#g" -e "s#__CODEHUB__#$CODEHUB#g" -e "s#__PATH__#$PATH#g" \
      "$REPO_DIR/deploy/macos/$1.plist.template" > "$AGENTS/$1.plist"
}
render "$LABEL_SERVER"
render "$LABEL_INDEX"
launchctl bootstrap "gui/$UID_NUM" "$AGENTS/$LABEL_SERVER.plist"
launchctl bootstrap "gui/$UID_NUM" "$AGENTS/$LABEL_INDEX.plist"

sleep 2
PORT="$(grep -E '^\s*port:' config.yaml | head -1 | awk '{print $2}')"
if curl -fsS "http://127.0.0.1:${PORT:-8765}/healthz" >/dev/null; then
  echo "✅ codehub 已啟動：http://$(scutil --get LocalHostName 2>/dev/null || hostname).local:${PORT:-8765}/mcp"
else
  echo "⚠️  伺服器尚未回應，請看 $REPO_DIR/data/logs/server.err.log"
fi
echo "新增其他電腦的 token： $CODEHUB -c $REPO_DIR/config.yaml token new <名稱>  （之後 launchctl kickstart -k gui/$UID_NUM/$LABEL_SERVER）"
