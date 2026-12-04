#!/usr/bin/env bash
# antigravity-web 通用单实例启动脚本（兼容 DSHA / Termux Ubuntu / Linux VPS / macOS）
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR="${AGY_STATE_DIR:-$HOME/.antigravity-web}"
PORT="${PORT:-4099}"
BIND="${AGY_BIND:-127.0.0.1}"
mkdir -p "$STATE_DIR"
PID_FILE="$STATE_DIR/antigravity-web.pid"
LOG_FILE="$STATE_DIR/run.log"

PY_BIN=""
for cand in "${AGY_PYTHON:-}" "/opt/agy-py-venv/bin/python3" "${HOME:-/root}/.local/share/agy-venv/bin/python3" "$(command -v python3 2>/dev/null || true)"; do
  if [[ -n "$cand" && -x "$cand" ]]; then
    PY_BIN="$cand"
    break
  fi
done
if [[ -z "$PY_BIN" ]]; then
  echo "[antigravity-web] 未找到可执行 python3" >&2
  exit 1
fi

if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "[antigravity-web] 已在运行 (PID=$OLD_PID, http://${BIND}:${PORT})"
    exit 0
  fi
  rm -f "$PID_FILE"
fi

export AGY_STATE_DIR="$STATE_DIR"
export AGY_BIND="$BIND"
export PORT="$PORT"

nohup "$PY_BIN" -u "$APP_DIR/server.py" >> "$LOG_FILE" 2>&1 &
NEW_PID=$!
echo "$NEW_PID" > "$PID_FILE"
sleep 2
if kill -0 "$NEW_PID" 2>/dev/null; then
  echo "[antigravity-web] 启动成功 (PID=$NEW_PID, Python=$PY_BIN)"
  echo "[antigravity-web] 访问地址: http://${BIND}:${PORT}"
  echo "[antigravity-web] 日志路径: $LOG_FILE"
  if [[ -f "$STATE_DIR/token.txt" ]]; then
    echo "[antigravity-web] 访问令牌已生成于: $STATE_DIR/token.txt"
  fi
else
  echo "[antigravity-web] 启动失败，请查看日志: $LOG_FILE" >&2
  tail -n 30 "$LOG_FILE" >&2 || true
  exit 1
fi
