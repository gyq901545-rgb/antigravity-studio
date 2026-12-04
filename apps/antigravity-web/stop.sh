#!/usr/bin/env bash
set -euo pipefail
STATE_DIR="${AGY_STATE_DIR:-$HOME/.antigravity-web}"
PID_FILE="$STATE_DIR/antigravity-web.pid"
if [[ -f "$PID_FILE" ]]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    sleep 1
    kill -9 "$PID" 2>/dev/null || true
    echo "[antigravity-web] 已停止 (PID=$PID)"
  fi
  rm -f "$PID_FILE"
else
  echo "[antigravity-web] 未发现运行中的 PID 文件"
fi
