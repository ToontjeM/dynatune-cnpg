#!/usr/bin/env bash
DEMO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
for f in ui.pid pf.pid; do
  [ -f "$DEMO_DIR/state/$f" ] && { p=$(cat "$DEMO_DIR/state/$f"); pkill -P "$p" 2>/dev/null; kill "$p" 2>/dev/null; rm -f "$DEMO_DIR/state/$f"; }
done
exit 0
