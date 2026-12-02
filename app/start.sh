#!/usr/bin/env bash
# Start the demo web UI in the background (state/ui.pid, state/ui.log) and open it. Safe to re-run.
. "$(dirname "$0")/../lib.sh"
"$(dirname "$0")/stop.sh" >/dev/null 2>&1 || true
UI_PORT="$UI_PORT" PG_HOST_PORT="$PG_HOST_PORT" KUBE_CONTEXT="$KUBE_CONTEXT" \
  nohup python3 "$DEMO_DIR/app/server.py" > "$STATE_DIR/ui.log" 2>&1 &
echo $! > "$STATE_DIR/ui.pid"; sleep 1
ok "UI running: http://localhost:$UI_PORT   (stop: app/stop.sh)"
[ -n "${NO_OPEN:-}" ] || { command -v open >/dev/null && open "http://localhost:$UI_PORT" || true; }
