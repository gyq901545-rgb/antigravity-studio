#!/usr/bin/env bash
# Single-process switcher & 2-second rollback escape hatch between r15 and v2.
# Guarantees at most ONE web server process occupies mobile RAM at any time.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Use dedicated lock path (closed with 9>&- before spawning children so daemons never hold it).
LOCK_FILE="/root/.antigravity-web/switch_mode.v2.lock"
V2_PID_FILE="/root/.antigravity-web/v2.pid"
V2_LOG="/root/.antigravity-web/v2.log"
SUPERVISOR_JSON="/root/.antigravity-web/service/supervisor.json"
PORT="${AGWEB_V2_PORT:-4099}"

exec 9>"$LOCK_FILE"
flock -n 9 || { echo "Another switch is in progress"; exit 1; }

kill_matching_procs() {
  local needle="$1"
  /usr/bin/python3 - "$needle" <<'PY'
import glob, os, signal, sys, time
needle = sys.argv[1]
me = os.getpid()
pids = []
for p in glob.glob('/proc/[0-9]*/cmdline'):
    try:
        pid = int(p.split('/')[2])
        if pid == me:
            continue
        cmd = open(p, 'rb').read().replace(b'\x00', b' ').decode('utf-8', 'replace')
        if needle in cmd and 'kill_matching_procs' not in cmd:
            pids.append(pid)
    except Exception:
        pass
for pid in pids:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
deadline = time.time() + 2.5
while time.time() < deadline:
    alive = []
    for pid in pids:
        try:
            os.kill(pid, 0)
            alive.append(pid)
        except ProcessLookupError:
            pass
    if not alive:
        break
    time.sleep(0.1)
for pid in pids:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
PY
}

stop_v2() {
  if [[ -f "$V2_PID_FILE" ]]; then
    local pid
    pid="$(cat "$V2_PID_FILE" 2>/dev/null || true)"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      for _ in $(seq 1 25); do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.1
      done
      kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$V2_PID_FILE"
  fi
  kill_matching_procs "v2.app.server"
}

stop_r15() {
  # Stop supervisor first (it has no 'stop' subcommand; leaving it alive respawns server.py)
  if [[ -f "$SUPERVISOR_JSON" ]]; then
    local spid
    spid="$(/usr/bin/python3 -c "import json; print(json.load(open('$SUPERVISOR_JSON')).get('pid',''))" 2>/dev/null || true)"
    if [[ -n "$spid" ]] && kill -0 "$spid" 2>/dev/null; then
      kill "$spid" 2>/dev/null || true
      for _ in $(seq 1 20); do
        kill -0 "$spid" 2>/dev/null || break
        sleep 0.1
      done
      kill -9 "$spid" 2>/dev/null || true
    fi
  fi
  kill_matching_procs "supervisor.py run --config $ROOT_DIR/service.json"
  kill_matching_procs "$ROOT_DIR/server.py"
  sleep 0.3
}

wait_health() {
  for _ in $(seq 1 50); do
    if curl -fsS "http://127.0.0.1:${PORT}/healthz" >/dev/null 2>&1; then
      curl -fsS "http://127.0.0.1:${PORT}/healthz"
      echo ""
      return 0
    fi
    sleep 0.15
  done
  echo "ERROR: port $PORT did not become healthy" >&2
  return 1
}

case "${1:-status}" in
  status)
    echo "=== Port $PORT health ==="
    curl -fsS "http://127.0.0.1:${PORT}/healthz" 2>/dev/null || echo "offline"
    echo ""
    echo "=== Active Python servers (PID / RSS_KB / CMD) ==="
    /usr/bin/python3 - <<'PY'
import glob
found = False
for p in sorted(glob.glob('/proc/[0-9]*/cmdline')):
    try:
        pid = p.split('/')[2]
        cmd = open(p, 'rb').read().replace(b'\x00', b' ').decode('utf-8', 'replace').strip()
        if any(k in cmd for k in ('antigravity-web/server.py', 'v2.app.server', 'antigravity-web/service.json')):
            rss = '?'
            for ln in open(f'/proc/{pid}/status', encoding='utf-8', errors='ignore'):
                if ln.startswith('VmRSS:'):
                    rss = ln.split()[1]
                    break
            print(f"{pid}\t{rss} KB\t{cmd}")
            found = True
    except Exception:
        pass
if not found:
    print("none")
PY
    ;;
  v2)
    stop_r15
    stop_v2
    cd "$ROOT_DIR"
    nohup /usr/bin/python3 -m v2.app.server >"$V2_LOG" 2>&1 9>&- &
    echo $! >"$V2_PID_FILE"
    wait_health
    ;;
  r15)
    stop_v2
    stop_r15
    bash "$ROOT_DIR/start.sh" 9>&-
    wait_health
    ;;
  *)
    echo "Usage: $0 {status|v2|r15}" >&2
    exit 2
    ;;
esac
