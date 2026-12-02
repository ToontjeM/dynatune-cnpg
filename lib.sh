#!/usr/bin/env bash
# Helpers for 00-provision.sh and 99-deprovision.sh. Source it: . "$(dirname "$0")/lib.sh"
set -euo pipefail
DEMO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$DEMO_DIR/config.env"
STATE_DIR="$DEMO_DIR/state"
mkdir -p "$STATE_DIR"
# The demo never touches your own ~/.kube/config: it has a private kubeconfig whose default namespace is "demo".
export KUBECONFIG="$STATE_DIR/kubeconfig"
c_b=$'\033[1;34m'; c_g=$'\033[1;32m'; c_y=$'\033[1;33m'; c_r=$'\033[1;31m'; c_0=$'\033[0m'
step() { echo; echo "${c_b}==>${c_0} $*"; }
ok()   { echo "${c_g} ✔${c_0} $*"; }
warn() { echo "${c_y} !${c_0} $*"; }
die()  { echo "${c_r} ✘ $*${c_0}" >&2; exit 1; }
edb_token() { [ -s "$EDB_TOKEN_FILE" ] || die "no EDB subscription token in $EDB_TOKEN_FILE (get it at https://www.enterprisedb.com/accounts/profile)"; tr -d '[:space:]' < "$EDB_TOKEN_FILE"; }
