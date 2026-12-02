#!/usr/bin/env bash
# Provision the platform the demo runs on, on a local kind cluster:
#   kind (1 control plane, 3 PostgreSQL nodes), the EDB images pre-loaded into the nodes, the EDB pull secret,
#   the "host shim" (a tiny library that lets Dynatune see the pod's memory limit) and the web UI.
# NOT installed here, on purpose: the EDB Postgres for Kubernetes operator and the EPAS cluster. You do that
# from the UI, because that is part of the story. Undo everything with ./99-deprovision.sh.
. "$(dirname "$0")/lib.sh"
for t in docker kind kubectl python3; do command -v $t >/dev/null || die "$t is required"; done
docker info >/dev/null 2>&1 || die "the Docker daemon is not running"
TOKEN="$(edb_token)"

step "EDB images (operator and EPAS $EPAS_TAG), pulled once on the host"
echo "$TOKEN" | docker login "$EDB_REGISTRY" -u k8s --password-stdin >/dev/null 2>&1 || die "docker login to $EDB_REGISTRY failed: is the token valid?"
for img in "$OPERATOR_IMAGE" "$EPAS_IMAGE"; do
  docker image inspect "$img" >/dev/null 2>&1 && ok "$img (cached)" || { docker pull -q "$img" >/dev/null && ok "$img"; }
done

step "kind cluster '$KIND_CLUSTER'"
if kind get clusters 2>/dev/null | grep -qx "$KIND_CLUSTER"; then ok "already exists"; kind export kubeconfig --name "$KIND_CLUSTER" --kubeconfig "$KUBECONFIG"
else kind create cluster --name "$KIND_CLUSTER" --config "$DEMO_DIR/kind-config.yaml" --kubeconfig "$KUBECONFIG" --wait 180s; fi
kubectl create namespace "$NS_DEMO" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl config set-context --current --namespace="$NS_DEMO" >/dev/null
kubectl get nodes -L workload

step "Loading the images into the kind nodes (so no step waits for a download)"
for img in "$OPERATOR_IMAGE" "$EPAS_IMAGE"; do
  if kind load docker-image "$img" --name "$KIND_CLUSTER" >/dev/null 2>&1; then ok "$img loaded"
  else warn "$img could not be loaded; the nodes will pull it when it is first used"; fi
done

step "The host shim: lets Dynatune see the pod's memory limit instead of the node's RAM"
# Compiled in a UBI-compatible container so the glibc matches the EPAS image, whatever your machine is.
docker run --rm -v "$DEMO_DIR/shim:/src:ro" -v "$STATE_DIR:/out" "$SHIM_BUILD_IMAGE" sh -c \
  'dnf -y -q install gcc glibc-devel >/dev/null 2>&1 && gcc -shared -fPIC -O2 -o /out/fakehost.so /src/fakehost.c -ldl' || die "could not compile the shim"
kubectl -n "$NS_DEMO" create configmap fakehost --from-file=fakehost.so="$STATE_DIR/fakehost.so" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
ok "ConfigMap fakehost in namespace $NS_DEMO ($(wc -c < "$STATE_DIR/fakehost.so" | tr -d ' ') bytes)"

step "Web UI"
"$DEMO_DIR/app/start.sh"
echo
ok "platform ready. The demo starts at http://localhost:$UI_PORT"
echo "  Use the demo's kubectl in your own terminal with:  export KUBECONFIG=$KUBECONFIG"
