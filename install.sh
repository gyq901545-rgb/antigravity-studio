#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEB_DIR="$ROOT_DIR/apps/antigravity-web"
PANEL_DIR="$ROOT_DIR/apps/xiaoguo-panel"

LAN_MODE=0
for arg in "$@"; do
  if [[ "$arg" == "--lan" ]]; then
    LAN_MODE=1
  fi
done

if [[ -f "$ROOT_DIR/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT_DIR/.env"
  set +a
fi

if [[ "$LAN_MODE" == "1" ]]; then
  export AGY_BIND="0.0.0.0"
fi

VENV_DIR="${AGY_VENV_DIR:-$ROOT_DIR/.venv}"
if [[ ! -x "$VENV_DIR/bin/python3" ]]; then
  echo "[install] Creating Python virtualenv at $VENV_DIR ..."
  python3 -m venv "$VENV_DIR"
fi

echo "[install] Installing Python dependencies ..."
"$VENV_DIR/bin/pip" install -q -r "$WEB_DIR/requirements.txt"

echo "[install] Starting Antigravity Web Studio ..."
AGY_PYTHON="$VENV_DIR/bin/python3" bash "$WEB_DIR/start.sh"

if command -v node >/dev/null 2>&1; then
  PANEL_HOST="${PANEL_HOST:-127.0.0.1}"
  PANEL_PORT="${PANEL_PORT:-8787}"
  STATE_DIR="${AGY_STATE_DIR:-$HOME/.antigravity-web}"
  mkdir -p "$STATE_DIR"
  PANEL_PID_FILE="$STATE_DIR/xiaoguo-panel.pid"
  PANEL_LOG="$STATE_DIR/xiaoguo-panel.log"
  if [[ -f "$PANEL_PID_FILE" ]] && kill -0 "$(cat "$PANEL_PID_FILE" 2>/dev/null || echo 0)" 2>/dev/null; then
    echo "[install] Xiaoguo TPS Panel already running (http://${PANEL_HOST}:${PANEL_PORT})"
  else
    echo "[install] Starting Xiaoguo TPS Panel on http://${PANEL_HOST}:${PANEL_PORT} ..."
    nohup node "$PANEL_DIR/bin/xiaoguo-panel.mjs" serve --host "$PANEL_HOST" --port "$PANEL_PORT" >> "$PANEL_LOG" 2>&1 &
    echo $! > "$PANEL_PID_FILE"
  fi
else
  echo "[install] Skipping Xiaoguo TPS Panel (Node.js >= 22.5 not found)."
fi

echo "[install] Done! Web Studio: http://127.0.0.1:${PORT:-4099}"
if [[ "${AGY_BIND:-127.0.0.1}" == "0.0.0.0" ]]; then
  LAN_IP="$("$VENV_DIR/bin/python3" -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(('8.8.8.8',80)); print(s.getsockname()[0]); s.close()" 2>/dev/null || true)"
  if [[ -n "$LAN_IP" ]]; then
    echo "[install] Phone / Tablet (same Wi-Fi): http://${LAN_IP}:${PORT:-4099}"
  fi
fi
echo "[install] Access token file: ${AGY_STATE_DIR:-$HOME/.antigravity-web}/token.txt"
