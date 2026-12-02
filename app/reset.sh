#!/usr/bin/env bash
# Return the demo to the state right after 00-provision.sh, without rebuilding kind (about a minute):
#   removes the cluster, the writer and their volumes, and uninstalls the EDB operator.
# Kept: kind, the pre-loaded images, the host shim ConfigMap, and this UI.
DEMO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
. "$DEMO_DIR/config.env"
export KUBECONFIG="${KUBECONFIG:-$DEMO_DIR/state/kubeconfig}"
c_b=$'\033[1;34m'; c_g=$'\033[1;32m'; c_0=$'\033[0m'
step() { echo; echo "${c_b}==>${c_0} $*"; }
ok()   { echo "${c_g} ✔${c_0} $*"; }
kubectl get nodes >/dev/null 2>&1 || { echo "no cluster found: run ./00-provision.sh first"; exit 1; }

step "Deleting workloads in namespace $NS_DEMO"
kubectl -n $NS_DEMO delete deployment --all --ignore-not-found --timeout=120s >/dev/null 2>&1
if kubectl get crd 2>/dev/null | grep -q "^clusters.postgresql.k8s.enterprisedb.io"; then
  echo "  clusters: $(kubectl -n $NS_DEMO get clusters.postgresql.k8s.enterprisedb.io -o name 2>/dev/null | tr '\n' ' ')"
  kubectl -n $NS_DEMO delete clusters.postgresql.k8s.enterprisedb.io --all --ignore-not-found --wait=true --timeout=300s >/dev/null 2>&1
fi
kubectl -n $NS_DEMO delete pvc --all --ignore-not-found --wait=false >/dev/null 2>&1
ok "$NS_DEMO is clean"

step "Uninstalling the EDB operator"
kubectl delete -f "https://get.enterprisedb.io/pg4k/pg4k-${PG4K_VERSION}.yaml" --ignore-not-found --timeout=180s >/dev/null 2>&1 && ok "operator removed"
kubectl delete namespace $NS_OPERATOR --ignore-not-found --timeout=120s >/dev/null 2>&1 && ok "namespace $NS_OPERATOR removed (with the pull secret)"

echo; echo "Demo reset. Start again in the Platform tab."
