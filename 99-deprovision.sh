#!/usr/bin/env bash
# Tear down everything 00-provision.sh created: the kind cluster, the web UI, and local state.
. "$(dirname "$0")/lib.sh"
"$DEMO_DIR/app/stop.sh" || true
step "Deleting kind cluster '$KIND_CLUSTER'"
kind delete cluster --name "$KIND_CLUSTER"
rm -rf "$STATE_DIR"/*
ok "gone. The pre-pulled images stay in Docker's cache."
