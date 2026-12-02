"""Tutorial content: tabs, narrative and the command of every step.

The command shown in the browser is exactly what runs (bash, in the repository folder, with the demo's own
kubeconfig whose default namespace is `demo`). `done` predicates look at the live state, never at stored progress.
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))


def _config():
    """Versions come from config.env (the single source of truth), overridable from the environment."""
    cfg = {}
    try:
        for line in open(os.path.join(os.path.dirname(HERE), "config.env")):
            m = re.match(r'^([A-Z_0-9]+)="\$\{\1:-(.*?)\}"', line.strip())
            if m:
                cfg[m.group(1)] = os.environ.get(m.group(1), m.group(2))
    except OSError:
        pass
    return cfg


CFG = _config()
PG4K = CFG.get("PG4K_VERSION", "1.30.1")
EPAS_TAG = CFG.get("EPAS_TAG", "17.12-standard-ubi9")
EPAS_IMG = f"docker.enterprisedb.com/k8s/edb-postgres-advanced:{EPAS_TAG}"
DOCS = "https://www.enterprisedb.com/docs/postgres_for_kubernetes/latest"
DYNA = "https://www.enterprisedb.com/docs/epas/latest/managing_performance/using_dynatune/"
C = "pg-epas"
LBL = "k8s.enterprisedb.io"


# ───────────────────────────── helpers for `done` ─────────────────────────────
def cl(s, name=C):
    return next((c for c in s.get("clusters", []) if c["name"] == name), None)


def healthy(name=C, instances=None):
    def f(s):
        c = cl(s, name)
        return bool(c and c["phase"].startswith("Cluster in healthy state") and c["ready"] == c["instances"]
                    and (instances is None or c["instances"] == instances))
    return f


def has(kind, name):
    return lambda s: name in s.get("_names", {}).get(kind, set())


def tunes(s):
    """The Dynatune readout of every running instance of the cluster."""
    return [p["tune"] for p in s.get("pods", []) if p["kind"] == "pg" and p["cluster"] == C and p["ready"] and not p["deleting"] and p.get("tune")]


def dyn_on(s):
    t = tunes(s)
    return bool(t) and all(x["dt"] > 0 for x in t)


def armed(s):
    """Dynatune is on, or written to the files and waiting for the restart (RESTART PENDING in the Live graph)."""
    t = tunes(s)
    return dyn_on(s) or any("edb_dynatune" in (x.get("pending") or []) for x in t)


def pinned_sb(s):
    c = cl(s)
    return bool(c and "shared_buffers" in c.get("params", {}))


# ───────────────────────────── dependencies between steps ─────────────────────────────
# A step can only run when everything it needs exists in the live cluster. Each requirement has a predicate over the
# live state, the message shown when it is unmet, and the step that satisfies it (the UI links to it).
def _not_healthy(s):
    c = cl(s)
    if not c:
        return f"the cluster <code>{C}</code> has not been deployed yet", "2.1"
    return f"<code>{C}</code> is still busy: {c['phase'].lower()} ({c['ready']} of {c['instances']} instances ready). It unblocks when it is healthy again", None


REQS = {
    "pullsec":  (lambda s: bool(s.get("ops", {}).get("pullsecret")), "the EDB pull secret does not exist", "1.3"),
    "operator": (lambda s: bool(s.get("ops", {}).get("operator")), "the EDB operator is not installed", "1.4"),
    "shim":     (lambda s: bool(s.get("ops", {}).get("shim")), "the <code>fakehost</code> ConfigMap is missing: run ./00-provision.sh", None),
    "epas":     (healthy(), _not_healthy, None),
    "exists":   (lambda s: cl(s) is not None, f"the cluster <code>{C}</code> has not been deployed yet", "2.1"),
    "events":   (lambda s: bool(cl(s) and (cl(s)["rows"] or 0) > 1000), "the <code>events</code> table is empty", "2.4"),
    "app":      (has("deployments", "app-writer"), "the <code>app-writer</code> application is not running", "2.5"),
    "dyn":      (dyn_on, "Dynatune is not running in the instances yet (<code>edb_dynatune</code> is 0)", "3.4"),
    "sales":    (lambda s: bool(cl(s) and (cl(s)["rows"] or 0) >= 1500000), "the <code>sales</code> table is not loaded", "4.1"),
    "pinned":   (pinned_sb, "<code>shared_buffers</code> is not pinned", "3.9"),
}

NEEDS = {
    "1.4": ["pullsec"], "1.5": ["operator"], "2.1": ["operator", "shim"],
    "2.3": ["epas"], "2.4": ["epas"], "2.5": ["epas", "events"],
    "3.1": ["exists"], "3.2": ["operator"], "3.3": ["exists"], "3.4": ["epas"], "3.5": ["epas"],
    "3.6": ["epas", "dyn"], "3.7": ["epas"], "3.8": ["epas", "dyn"], "3.9": ["epas", "dyn"], "3.10": ["epas", "pinned"],
    "4.1": ["epas"], "4.2": ["epas", "sales"], "4.3": ["epas"],
    "5.1": ["exists"], "5.2": ["exists"],
}


def _exists_rule(s):
    """Steps that only look (status, SETTLE-free reads) may run at any time while the cluster exists, even during a rolling restart."""
    if cl(s):
        return []
    return [{"msg": f"the cluster <code>{C}</code> has not been deployed yet", "step": "2.1"}]


STEP_RULES = {"2.2": _exists_rule}


def evaluate_blocked(state):
    """{step id: [{"msg", "step"}]} for every step whose requirements are not met in the live state."""
    ok = {}
    for k, (fn, _, _) in REQS.items():
        try:
            ok[k] = bool(fn(state))
        except Exception:  # noqa: BLE001
            ok[k] = False

    def why(k):
        _, msg, step = REQS[k]
        msg, step = msg(state) if callable(msg) else (msg, step)
        return {"msg": msg, "step": step}

    out = {sid: [why(k) for k in keys if not ok[k]]
           for sid, keys in NEEDS.items() if sid not in STEP_RULES and not all(ok[k] for k in keys)}
    for sid, rule in STEP_RULES.items():
        try:
            why_not = rule(state)
        except Exception:  # noqa: BLE001
            why_not = []
        if why_not:
            out[sid] = why_not
    return out


# ───────────────────────────── shared snippets ─────────────────────────────
PRIMARY = f"PRIMARY=$(kubectl get cluster {C} -o jsonpath='{{.status.currentPrimary}}')"
PODS = f"$(kubectl get pods -l {LBL}/cluster={C},{LBL}/podRole=instance -o name | sort | sed 's|pod/||')"
PSQL_APP = f"kubectl cnp psql {C} -- -d app"

# wait for the operator to converge: first for it to notice the change, then until the cluster is healthy with every pod in place
SETTLE = f"""for i in $(seq 1 20); do [ "$(kubectl get cluster {C} -o jsonpath='{{.status.phase}}')" != "Cluster in healthy state" ] && break; sleep 1; done   # the operator reacts within seconds
until [ "$(kubectl get cluster {C} -o jsonpath='{{.status.phase}}')" = "Cluster in healthy state" ] \\
  && [ "$(kubectl get cluster {C} -o jsonpath='{{.status.readyInstances}}')" = "$(kubectl get cluster {C} -o jsonpath='{{.spec.instances}}')" ] \\
  && [ -z "$(kubectl get pods -l {LBL}/cluster={C} --no-headers 2>/dev/null | grep -v ' Running ')" ]; do sleep 2; done"""

# one line per instance: its role, the memory limit of its pod, the two dials and what Dynatune made of them
SHOW = f"""echo "instance    role     pod limit  dynatune  shared_buffers  work_mem  maint_work_mem  eff_cache_size  up"
for p in {PODS}; do
  printf '%-11s %-8s %-10s ' $p "$(kubectl get pod $p -o jsonpath='{{.metadata.labels.k8s\\.enterprisedb\\.io/instanceRole}}')" "$(kubectl get pod $p -o jsonpath='{{.spec.containers[0].resources.limits.memory}}')"
  kubectl exec $p -c postgres -- psql -U postgres -d app -Atc "select format('%-9s %-15s %-9s %-15s %-15s %s', current_setting('edb_dynatune') || '%', current_setting('shared_buffers'), current_setting('work_mem'), current_setting('maintenance_work_mem'), current_setting('effective_cache_size'), (now() - pg_postmaster_start_time())::interval(0))"
done"""

# turn the edb_dynatune dial on every instance. The operator owns edb_dynatune (it pins 0 and rejects it in the Cluster), so the value goes
# into postgresql.auto.conf, which Postgres reads last. shared_buffers and max_connections are commented out of postgresql.conf, because
# Dynatune leaves anything that is set explicitly alone.
DIAL_CMD = f"""for p in {PODS}; do
  kubectl exec $p -c postgres -- bash -c "cd \\$PGDATA \\
    && sed -i -E 's/^(shared_buffers|max_connections)([ =])/#\\1\\2/' postgresql.conf \\
    && sed -i '/^edb_dynatune[ =]/d' postgresql.auto.conf \\
    && echo 'edb_dynatune = $PCT' >> postgresql.auto.conf" \\
  && echo "$p: edb_dynatune = $PCT written to postgresql.auto.conf"
done"""

CLUSTER_YAML = f"""apiVersion: postgresql.k8s.enterprisedb.io/v1
kind: Cluster
metadata: {{ name: {C} }}
spec:
  instances: 3
  imageName: {EPAS_IMG}
  imagePullPolicy: IfNotPresent
  enableSuperuserAccess: true
  primaryUpdateMethod: switchover        # a rolling update restarts the replicas first, then moves the primary to one of them
  replicationSlots: {{ highAvailability: {{ enabled: true }} }}
  postgresql:
    synchronous: {{ method: any, number: 1, dataDurability: required }}   # quorum: a commit waits for any 1 of the 2 replicas
  bootstrap:
    initdb: {{ database: app, owner: app }}
  storage: {{ size: 2Gi }}
  # THE MACHINE: Dynatune sizes Postgres for the memory it finds when it starts. In a pod that is the pod's memory limit.
  resources:
    requests: {{ cpu: 100m, memory: 512Mi }}
    limits:   {{ memory: 2Gi }}
  affinity:
    nodeSelector: {{ workload: postgres }}
  # Inside a pod Postgres sees the RAM of the node, not the limit. This (a tiny LD_PRELOAD library, see shim/fakehost.c) makes
  # Postgres see the limit instead, handed to it through the Downward API.
  projectedVolumeTemplate:
    sources:
    - configMap: {{ name: fakehost }}
  env:
  - {{ name: LD_PRELOAD, value: /projected/fakehost.so }}
  - name: DT_FAKE_MEM_MB
    valueFrom: {{ resourceFieldRef: {{ resource: limits.memory, divisor: 1Mi }} }}
  managed:
    services:
      additional:
      - selectorType: rw
        serviceTemplate:
          metadata: {{ name: {C}-rw-np }}
          spec:
            type: NodePort
            ports: [{{ name: postgres, port: 5432, targetPort: 5432, nodePort: 30432 }}]"""

SALES_SQL = """DROP TABLE IF EXISTS sales;
CREATE TABLE sales AS
SELECT g AS id, (random() * 200000)::int AS customer_id, (random() * 50)::int AS region_id,
       (random() * 1000)::numeric(10,2) AS amount, date '2022-01-01' + (random() * 1000)::int AS sold_on, md5(g::text) AS note
FROM generate_series(1, 2000000) g;
ALTER TABLE sales ADD PRIMARY KEY (id);
VACUUM ANALYZE sales;"""


def chips(var, label, options, default):
    return {"var": var, "label": label, "options": options, "default": default}


def tabs():
    return [
        # ═══════════════════════════ 1 · PLATFORM ═══════════════════════════
        {
            "id": "platform", "nav": "Platform", "icon": "platform",
            "eyebrow": "Step 1 · The EDB operator",
            "title": "Platform: the EDB operator, and what Dynatune will measure",
            "lede": "Kubernetes knows pods and volumes, not databases. <b>EDB Postgres for Kubernetes</b> (the EDB build of CloudNativePG) adds a "
                    "<code>Cluster</code> object and a controller that keeps it true: replicas, failover, rolling updates. "
                    "Its operand is <b>EDB Postgres Advanced Server</b>, the server that has Dynatune.",
            "concepts": [
                {"h": "EDB operator", "p": "The same engine as community CloudNativePG, shipped by EDB, with the <code>postgresql.k8s.enterprisedb.io</code> API group and "
                    "images from <code>docker.enterprisedb.com</code>. That registry needs your EDB subscription token, which is why there is a pull secret."},
                {"h": "EPAS operand", "p": "The cluster runs <code>edb-postgres-advanced</code> (EPAS 17), not community PostgreSQL. "
                    "EPAS is where <code>edb_dynatune</code> lives."},
                {"h": "A machine for Dynatune", "p": "Dynatune reads the RAM of the machine it starts on. A pod has no machine of its own: it "
                    "sees the whole node. <code>00-provision.sh</code> prepared a small shim so that it sees the pod's memory limit instead. Step 1.6 shows it."},
            ],
            "docs": [("EDB Postgres for Kubernetes", DOCS + "/"), ("Installation", DOCS + "/installation_upgrade/"), ("Dynatune", DYNA)],
            "steps": [
                {"id": "1.1", "title": "What are we running on?", "done": lambda s: bool(s.get("nodes")),
                 "why": "A local <b>kind</b> cluster: a control plane and three worker nodes for PostgreSQL, one per availability zone. "
                        "The EPAS and operator images are already loaded into the nodes. The operator is not installed yet: you do that next. "
                        "Note the memory of the nodes: that is all the RAM a pod would see on its own.",
                 "cmd": "kubectl get nodes -L workload,topology.kubernetes.io/zone\n\n"
                        "kubectl get nodes -o custom-columns='NODE:.metadata.name,CPU:.status.capacity.cpu,MEMORY:.status.capacity.memory'\n\n"
                        "kubectl get pods -A | grep -vE 'kube-system|local-path'",
                 "note": "Watch the <b>Live cluster</b> panel on the right: it follows everything you do, from now on."},
                {"id": "1.2", "title": "The kubectl plugin",
                 "why": "<code>kubectl cnp</code> is the EDB plugin: status, restart, promote, psql, fencing. It installs as a single binary. "
                        "(Its community sibling is called <code>kubectl cnpg</code>; do not mix them up.)",
                 "cmd": "kubectl cnp version || curl -sSfL \\\n  https://github.com/EnterpriseDB/kubectl-cnp/raw/main/install.sh \\\n  | sh -s -- -b \"$HOME/.local/bin\"",
                 "note": "The first command prints the plugin version if it is installed. If it is not, the second one installs it into <code>~/.local/bin</code>."},
                {"id": "1.3", "title": "Let the cluster pull EDB images", "done": lambda s: bool(s.get("ops", {}).get("pullsecret")),
                 "why": "The operator and EPAS images live in a private registry. A <code>docker-registry</code> Secret with your EDB subscription token "
                        "(user <code>k8s</code>) lets Kubernetes pull them. The operator copies it into every namespace that has a cluster. "
                        "The token is read from <code>~/.tokens/edb_subscription_token</code> and not shown here.",
                 "cmd": "kubectl create namespace postgresql-operator-system\n\n"
                        "kubectl create secret docker-registry edb-pull-secret -n postgresql-operator-system \\\n"
                        "  --docker-server=docker.enterprisedb.com --docker-username=k8s \\\n"
                        "  --docker-password=\"$(cat $HOME/.tokens/edb_subscription_token)\""},
                {"id": "1.4", "title": "Install the EDB operator", "done": lambda s: bool(s.get("ops", {}).get("operator")),
                 "why": "One manifest: the CRDs, the RBAC, the webhooks and the controller Deployment. <code>--server-side</code> because the CRDs are large.",
                 "cmd": f"kubectl apply --server-side -f \\\n  https://get.enterprisedb.io/pg4k/pg4k-{PG4K}.yaml\n\n"
                        "kubectl rollout status deployment -n postgresql-operator-system postgresql-operator-controller-manager --timeout=300s"},
                {"id": "1.5", "title": "What did that add?",
                 "why": "A controller pod and a handful of new API resources. <code>Cluster</code> is the one you will use most.",
                 "cmd": "kubectl get pods -n postgresql-operator-system\n\nkubectl api-resources --api-group=postgresql.k8s.enterprisedb.io"},
                {"id": "1.6", "title": "The machine Dynatune measures", "done": lambda s: bool(s.get("ops", {}).get("shim")),
                 "why": "Dynatune sizes memory for the RAM it finds at start, and that is a lookup of the <i>node</i> (<code>sysinfo(2)</code> and <code>/proc/meminfo</code>), "
                        "whatever the pod's limit says. Three pods with different limits would all be tuned for the whole node. "
                        "<code>00-provision.sh</code> compiled <code>shim/fakehost.c</code> and stored it in a ConfigMap. The cluster you deploy next mounts it with "
                        "<code>LD_PRELOAD</code>, and it answers those two lookups with the pod's memory limit.",
                 "cmd": "kubectl get configmap fakehost\n\ngrep -E '^\\s*\\*|DT_FAKE' shim/fakehost.c | head -14",
                 "note": "This is the one simulated part of the demo. Everything else (the operator, EPAS, Dynatune, the restarts) is real."},
            ],
        },
        # ═══════════════════════════ 2 · CLUSTER ═══════════════════════════
        {
            "id": "cluster", "nav": "Cluster", "icon": "relational",
            "eyebrow": "Step 2 · A database",
            "title": "Cluster: EPAS with three instances from one manifest",
            "lede": "You describe the database you want. The operator creates the pods, the volumes, the services and the secrets, "
                    "starts a primary, clones two replicas from it and keeps them streaming. The memory limit in this manifest is the <b>machine spec</b> Dynatune will see.",
            "concepts": [
                {"h": "Primary and replicas", "p": "One instance takes writes, the others follow through streaming replication. "
                    "With <code>synchronous: {method: any, number: 1}</code> a commit also waits for any one replica, so a rolling restart never loses a transaction."},
                {"h": "Services", "p": "<code>-rw</code> always points at the primary, <code>-ro</code> only at the replicas, <code>-r</code> at any instance. "
                    "Applications never need to know which pod is which, which is why they ride out a rolling restart."},
                {"h": "The pod is the machine", "p": "<code>resources.limits.memory</code> is what you would call the size of the server. "
                    "Change it and Kubernetes replaces the pod: the operator does that one instance at a time."},
            ],
            "docs": [("Quickstart", DOCS + "/quickstart/"), ("Replication", DOCS + "/replication/"), ("Rolling updates", DOCS + "/rolling_update/")],
            "steps": [
                {"id": "2.1", "title": "Deploy the cluster", "done": healthy(C, 3),
                 "why": "The whole database in one object: three EPAS 17 instances, quorum synchronous replication, a 2 GiB memory limit per pod, and the "
                        "shim from step 1.6 wired to that limit through the Downward API. Watch the <b>Live cluster</b> panel: first a primary, then the replicas join one by one.",
                 "cmd": f"kubectl apply -f - <<'EOF'\n{CLUSTER_YAML}\nEOF\n\n"
                        f"kubectl wait --for=condition=Ready cluster/{C} --timeout=420s\n{SETTLE}\n"
                        f"kubectl get pods -l {LBL}/cluster={C} -o wide",
                 "note": "Compare with a community cluster: only the <code>imageName</code> and the last three blocks (<code>resources</code>, <code>projectedVolumeTemplate</code>, <code>env</code>) are specific to this demo."},
                {"id": "2.2", "title": "Status at a glance",
                 "why": "<code>kubectl cnp status</code> is the one command to learn: instances, roles, replication lag, certificates, and the memory each pod runs with.",
                 "cmd": f"kubectl cnp status {C}"},
                {"id": "2.3", "title": "EPAS, and a first query",
                 "why": "Connect with <code>kubectl cnp psql</code>, which opens <code>psql</code> on the primary. "
                        "This is Advanced Server: <code>version()</code> says so, and it carries the <code>edb_*</code> parameters, Dynatune among them.",
                 "cmd": f"kubectl get svc -l {LBL}/cluster={C}\n\necho\n{PSQL_APP} -c \"select version()\" -c \"select name, setting from pg_settings where name like 'edb_dynatune%'\"",
                 "note": "Want to try more queries? Open the <b>SQL Console</b> in the top bar: it runs <code>psql</code> on any instance, primary or replica. "
                         f"From your own machine, the NodePort service <code>{C}-rw-np</code> is published on <code>localhost:15433</code>."},
                {"id": "2.4", "title": "Insert data and watch it replicate",
                 "done": lambda s: bool(cl(s) and (cl(s)["rows"] or 0) > 1000),
                 "why": "Create a table and load 100 000 rows on the primary. The loop then asks every instance directly: "
                        "the replicas are in recovery and hold the same rows.",
                 "cmd": f"""{PSQL_APP} <<'SQL'
CREATE TABLE IF NOT EXISTS events(id bigserial PRIMARY KEY, ts timestamptz DEFAULT now(), src text, payload text);
GRANT ALL ON events, events_id_seq TO app;                      -- the application user will write here too
INSERT INTO events(src, payload) SELECT 'seed', md5(random()::text) || md5(random()::text) FROM generate_series(1, 100000);
SELECT application_name AS replica, state, sync_state, pg_wal_lsn_diff(sent_lsn, replay_lsn) AS lag_bytes FROM pg_stat_replication;
SQL

for p in {PODS}; do
  echo -n "$p: "; kubectl exec $p -c postgres -- psql -U postgres -d app -Atc "select 'in_recovery=' || pg_is_in_recovery() || ' rows=' || count(*) from events"
done"""},
                {"id": "2.5", "title": "Run an application against it", "done": has("deployments", "app-writer"),
                 "why": f"A small writer pod inserts a row through the <code>{C}-rw</code> service every half second and prints the IP of the pod that took it. "
                        "It is your witness during every rolling restart in the next tab: a line to whichever pod is primary shows in the <b>Live cluster</b> panel.",
                 "cmd": f"""kubectl apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata: {{ name: app-writer }}
spec:
  replicas: 1
  selector: {{ matchLabels: {{ app: app-writer }} }}
  template:
    metadata: {{ labels: {{ app: app-writer }} }}
    spec:
      containers:
      - name: writer
        image: {EPAS_IMG}
        imagePullPolicy: IfNotPresent
        env:
        - {{ name: PGPASSWORD, valueFrom: {{ secretKeyRef: {{ name: {C}-app, key: password }} }} }}
        - {{ name: PGCONNECT_TIMEOUT, value: "3" }}
        - {{ name: PGHOST, value: {C}-rw }}
        - {{ name: PGPORT, value: "5432" }}        # the EPAS image defaults to 5444
        command:
        - bash
        - -c
        - |
          while true; do
            r=$(timeout 5 /usr/edb/as17/bin/psql -qAt -U app -d app -c "SET statement_timeout = '3s'" -c "INSERT INTO events(src, payload) VALUES ('app', md5(random()::text)) RETURNING (SELECT count(*) FROM events) || ' rows, written on ' || inet_server_addr()" 2>&1 | tail -1)
            echo "$(date +%T)  ${{r:-write failed: no answer in 5 s}}"
            sleep 0.5
          done
EOF

kubectl rollout status deploy/app-writer --timeout=180s
sleep 4; kubectl logs deploy/app-writer --tail=5""",
                 "note": "Every line is one committed write and the IP of the pod that took it. The IP changes when the primary changes. A <code>write failed</code> line is the gap of a switchover."},
            ],
        },
        # ═══════════════════════════ 3 · DYNATUNE ═══════════════════════════
        {
            "id": "dynatune", "nav": "Dynatune", "icon": "runtime",
            "eyebrow": "Step 3 · Dynatune",
            "title": "Dynatune: memory that follows the machine, applied by a rolling restart",
            "lede": "EPAS <b>Dynatune</b> sizes <code>shared_buffers</code>, <code>work_mem</code>, <code>maintenance_work_mem</code>, <code>effective_cache_size</code> and friends "
                    "<b>when the server starts</b>, from three inputs: the machine's RAM, <code>edb_dynatune</code> (0 to 100) and <code>edb_dynatune_profile</code>. "
                    "In Kubernetes \"start\" means: the operator restarts the instances one by one.",
            "concepts": [
                {"h": "Three inputs", "p": "<b>RAM</b> of the machine (here: the pod limit), <b>edb_dynatune</b> (how much of it the database may use: 0 is off, 1-33 low, 34-66 moderate, 67-100 high) "
                    "and the <b>profile</b> <code>oltp</code>, <code>reporting</code> or <code>mixed</code>. Anything you set explicitly always wins."},
                {"h": "Only at start", "p": "Dynatune runs once, in the postmaster. Change an input and nothing happens until Postgres restarts. "
                    "On Kubernetes you do not restart it yourself: the operator does a <b>rolling restart</b>, replicas first, then a switchover of the primary."},
                {"h": "Who owns edb_dynatune?", "p": "The EDB operator does. It writes <code>edb_dynatune = 0</code> into its own <code>custom.conf</code> and rejects the parameter in the "
                    "<code>Cluster</code>. Steps 3.1 to 3.4 show that, and how this demo switches Dynatune on anyway. Everything else (profile, pinned values, pod size) is declarative."},
            ],
            "docs": [("Using Dynatune", DYNA), ("Rolling updates", DOCS + "/rolling_update/"), ("PostgreSQL configuration", DOCS + "/postgresql_conf/")],
            "steps": [
                {"id": "3.1", "title": "What does the database run with today?", "done": lambda s: bool(cl(s)) and bool(tunes(s)),
                 "why": "Ask every instance for the parameters Dynatune sizes, and for the two dials. With <code>edb_dynatune = 0</code> these are the community defaults "
                        "(128 MB, 4 MB, 64 MB, 4 GB). Then see who wrote the <code>0</code>: <code>custom.conf</code> belongs to the operator.",
                 "cmd": f"""{PRIMARY}
kubectl exec $PRIMARY -c postgres -- psql -U postgres -d app -c "select name, current_setting(name) as value, source from pg_settings where name in ('edb_dynatune','edb_dynatune_profile','shared_buffers','work_mem','maintenance_work_mem','effective_cache_size','random_page_cost','max_connections','wal_buffers') order by 1"

kubectl exec $PRIMARY -c postgres -- bash -c 'grep -n "dynatune" $PGDATA/custom.conf $PGDATA/postgresql.conf'""",
                 "note": "<code>source = default</code> means nobody set it: that is exactly what Dynatune can size. <code>shared_buffers</code> and <code>max_connections</code> say "
                         "<i>configuration file</i> because <code>initdb</code> writes them out, and an explicit setting is the one thing Dynatune never touches. Step 3.4 takes care of that."},
                {"id": "3.2", "title": "Can the Cluster just say edb_dynatune: 66?",
                 "why": "The obvious place is <code>spec.postgresql.parameters</code>. The operator's admission webhook says no: <code>edb_dynatune</code> is one of the parameters "
                        "it fixes itself. The command is expected to fail.",
                 "cmd": f"kubectl patch cluster {C} --type merge \\\n  -p '{{\"spec\":{{\"postgresql\":{{\"parameters\":{{\"edb_dynatune\":\"66\"}}}}}}}}' || echo '→ rejected, as expected'",
                 "note": "<code>edb_dynatune_profile</code>, on the other hand, <i>is</i> allowed in the Cluster: step 3.8 uses it."},
                {"id": "3.3", "title": "What machine does Dynatune see?",
                 "why": "Four views of memory. The node has everything Docker gave the kind nodes. The pod's cgroup is capped at the limit. A process in the pod that "
                        "reads <code>/proc/meminfo</code> without the shim sees the node again, which is what Dynatune would size for. With the shim, it sees the limit.",
                 "cmd": f"""{PRIMARY}
echo "node RAM:                         $(kubectl get node $(kubectl get pod $PRIMARY -o jsonpath='{{.spec.nodeName}}') -o jsonpath='{{.status.capacity.memory}}')"
echo "pod memory limit (spec):          $(kubectl get pod $PRIMARY -o jsonpath='{{.spec.containers[0].resources.limits.memory}}')"
echo "pod memory limit (cgroup, bytes): $(kubectl exec $PRIMARY -c postgres -- cat /sys/fs/cgroup/memory.max)"
echo "/proc/meminfo, without the shim:  $(kubectl exec $PRIMARY -c postgres -- env -u LD_PRELOAD grep MemTotal /proc/meminfo)"
echo "/proc/meminfo, as Postgres sees:  $(kubectl exec $PRIMARY -c postgres -- grep MemTotal /proc/meminfo)\"""",
                 "note": "Without the shim all three instances would be tuned for the node, however small their pods are. That is the gap the shim closes."},
                {"id": "3.4", "title": "Switch Dynatune on (it is not applied yet)", "done": armed,
                 "why": "Postgres reads <code>postgresql.auto.conf</code> last, after the operator's <code>custom.conf</code>, so a line there wins. This writes "
                        "<code>edb_dynatune = 66</code> on every instance, and comments <code>shared_buffers</code> and <code>max_connections</code> out of <code>postgresql.conf</code> so that "
                        "Dynatune may size them. Then it reloads: the parameter is only <b>pending</b>, because Dynatune is read by the postmaster at start.",
                 "cmd": "PCT=66\n" + DIAL_CMD + f"""

echo
for p in {PODS}; do
  echo -n "$p: "; kubectl exec $p -c postgres -- psql -U postgres -d app -Atc "select pg_reload_conf()" >/dev/null
  kubectl exec $p -c postgres -- psql -U postgres -d app -Atc "select 'running edb_dynatune=' || current_setting('edb_dynatune') || ', file says ' || (select setting from pg_file_settings where name='edb_dynatune' and sourcefile like '%auto.conf' limit 1) || ', pending_restart=' || (select pending_restart from pg_settings where name='edb_dynatune')"
done""",
                 "note": "Nothing changed yet: the instances still run with 0, and <code>pending_restart</code> is <b>true</b>. That is the whole point of the next step. "
                         "This edit is not declarative: the operator does not know about it, and a freshly cloned replica inherits it from the primary's volume."},
                {"id": "3.5", "title": "Rolling restart: Dynatune runs", "done": dyn_on,
                 "why": "<code>kubectl cnp restart</code> asks the operator for a rolling restart. It restarts the replicas one at a time, waits for each to be healthy, then "
                        "switches the primary over to an updated replica (<code>primaryUpdateMethod: switchover</code>) and restarts the old one. "
                        "The writer stays connected through the <code>-rw</code> service. Watch the pods roll in the <b>Live cluster</b> panel, and the numbers appear on each card.",
                 "cmd": f"kubectl cnp restart {C}\n{SETTLE}\n\n{SHOW}\n\nkubectl logs deploy/app-writer --tail=8 2>/dev/null",
                 "note": "Dynatune sized every instance for a 2 GiB machine. A restart is a restart: expect a gap of a couple of seconds in the writer log at the switchover, never a lost commit."},
                {"id": "3.6", "title": "Resize the machine, Dynatune follows",
                 "why": "The pod memory limit <i>is</i> the machine spec. Change it and Kubernetes has to replace the pods, so the operator rolls the cluster by itself. "
                        "Each instance comes back with a new limit, Dynatune reads it at start, and sizes <code>shared_buffers</code> and the rest accordingly. "
                        "Pick a size, run, watch.",
                 "choices": chips("MEM", "Machine size (pod memory limit)", ["2Gi", "4Gi", "8Gi", "16Gi", "32Gi", "64Gi"], "8Gi"),
                 "cmd": f"MEM=8Gi\nkubectl patch cluster {C} --type merge -p \"{{\\\"spec\\\":{{\\\"resources\\\":{{\\\"limits\\\":{{\\\"memory\\\":\\\"$MEM\\\"}}}}}}}}\"\n"
                        f"{SETTLE}\n\n{SHOW}",
                 "note": "Observed on EPAS 17.12: <code>shared_buffers</code> stops growing at 8 GB, <code>work_mem</code> at 64 MB and <code>maintenance_work_mem</code> at 1 GB, while "
                         "<code>effective_cache_size</code> keeps following the RAM. A limit above what the kind node really has is fine here, as long as the workload stays small."},
                {"id": "3.7", "title": "Turn the dial: edb_dynatune",
                 "why": "How much of the machine may the database use? Same mechanism as step 3.4: write the new value on every instance, then roll. "
                        "<code>0</code> switches Dynatune off again.",
                 "choices": chips("PCT", "edb_dynatune", ["0", "10", "33", "50", "66", "80", "100"], "100"),
                 "cmd": "PCT=100\n" + DIAL_CMD + f"\n\nkubectl cnp restart {C}\n{SETTLE}\n\n{SHOW}",
                 "note": "At 8 GiB, 66 and 100 size memory identically; 33 is smaller (<code>shared_buffers</code> 1.3 GB instead of 2 GB). The one thing that only moves at <b>100</b> with the <code>oltp</code> profile is <code>random_page_cost</code> (4 to 3.5). <code>max_connections</code> never moves."},
                {"id": "3.8", "title": "Workload profile, declaratively",
                 "why": "<code>edb_dynatune_profile</code> is allowed in the <code>Cluster</code>, so this one is a plain manifest change. The operator sees a parameter that "
                        "needs a restart and rolls the cluster by itself: no <code>kubectl cnp restart</code> needed.",
                 "choices": chips("PROFILE", "edb_dynatune_profile", ["oltp", "reporting", "mixed"], "reporting"),
                 "cmd": f"PROFILE=reporting\nkubectl patch cluster {C} --type merge \\\n  -p \"{{\\\"spec\\\":{{\\\"postgresql\\\":{{\\\"parameters\\\":{{\\\"edb_dynatune_profile\\\":\\\"$PROFILE\\\"}}}}}}}}\"\n"
                        f"{SETTLE}\n\n{SHOW}\n\nkubectl get cluster {C} -o jsonpath='{{.spec.postgresql.parameters}}{{\"\\n\"}}'",
                 "note": "On EPAS 17.12, <code>reporting</code> and <code>mixed</code> sized identically, and <code>oltp</code> is more generous with memory above <code>edb_dynatune = 33</code>. "
                         "So \"reporting\" does not mean more <code>work_mem</code>."},
                {"id": "3.9", "title": "Pin a parameter: explicit beats Dynatune", "done": pinned_sb,
                 "why": "Anything set explicitly is left alone. Set <code>shared_buffers</code> in the <code>Cluster</code> and the operator writes it to <code>custom.conf</code>, "
                        "rolls the cluster, and Dynatune keeps sizing everything <i>except</i> that one.",
                 "cmd": f"kubectl patch cluster {C} --type merge \\\n  -p '{{\"spec\":{{\"postgresql\":{{\"parameters\":{{\"shared_buffers\":\"512MB\"}}}}}}}}'\n"
                        f"{SETTLE}\n\n{SHOW}",
                 "note": "<code>work_mem</code> and the others still follow the machine, <code>shared_buffers</code> does not. Resize the machine again (3.6) to see it stay put."},
                {"id": "3.10", "title": "Release the pin",
                 "why": "Remove the parameter from the <code>Cluster</code> and Dynatune takes <code>shared_buffers</code> back at the next start, which the operator triggers.",
                 "cmd": f"kubectl patch cluster {C} --type json -p '[{{\"op\":\"remove\",\"path\":\"/spec/postgresql/parameters/shared_buffers\"}}]'\n{SETTLE}\n\n{SHOW}"},
            ],
        },
        # ═══════════════════════════ 4 · WORKLOAD ═══════════════════════════
        {
            "id": "workload", "nav": "Workload", "icon": "machine_learning",
            "eyebrow": "Step 4 · Does it matter?",
            "title": "Workload: what the sizing changes",
            "lede": "Sizing is only worth something if the queries notice. Load a reporting table, run a query that needs a big sort or hash, and run it again after you "
                    "resize the machine in the Dynatune tab. The clearest signal is not the clock but whether the query <b>spills to disk</b>.",
            "concepts": [
                {"h": "work_mem", "p": "Memory per sort or hash node. Too small and Postgres writes temporary files (a <i>spill</i>). Plain PostgreSQL ships with 4 MB."},
                {"h": "Reading the plan", "p": "<code>EXPLAIN (ANALYZE)</code> says it all: <code>Sort Method: external merge  Disk: ...</code> is a spill, "
                    "<code>quicksort  Memory: ...</code> is not, and <code>Batches</code> above 1 on a hash is a spill too."},
                {"h": "Honest expectations", "p": "On fast local storage a spill is cheap, and the pgbench data set fits in cache at any setting, so wall-clock time and "
                    "OLTP throughput barely move. The spill column does."},
            ],
            "docs": [("Resource consumption", "https://www.postgresql.org/docs/17/runtime-config-resource.html"), ("Using Dynatune", DYNA)],
            "steps": [
                {"id": "4.1", "title": "Load a reporting table", "done": lambda s: bool(cl(s) and (cl(s)["rows"] or 0) >= 1500000),
                 "why": "2 million rows, about 200 MB: big enough that a <code>GROUP BY</code> over 200 000 customers and a window sort over every row do not fit in 4 MB of "
                        "<code>work_mem</code>, but do once Dynatune has sized it. Takes about half a minute.",
                 "cmd": f"{PRIMARY}\nkubectl exec -i $PRIMARY -c postgres -- psql -U postgres -d app <<'SQL'\n{SALES_SQL}\nSQL"},
                {"id": "4.2", "title": "A reporting query, and did it spill?",
                 "why": "Two analytic queries on the primary, with only the lines of the plan that matter. Run it now, resize the machine in step 3.6 (or turn the dial in 3.7), "
                        "run it again, and compare <code>work_mem</code>, the sort method and the time.",
                 "cmd": f"""{PRIMARY}
kubectl exec -i $PRIMARY -c postgres -- psql -U postgres -d app -X <<'SQL' | grep -E 'work_mem|dynatune|Sort Method|Batches|Execution Time|^ *(Group|Hash|Sort|Window)Agg|Disk'
select 'edb_dynatune=' || current_setting('edb_dynatune') || '  work_mem=' || current_setting('work_mem') as setting;
explain (analyze, costs off, timing off)
  select customer_id, count(*), sum(amount) from sales group by customer_id order by 3 desc limit 5;
explain (analyze, costs off, timing off)
  select id, customer_id, amount, rank() over (partition by region_id order by amount desc) from sales order by region_id, amount desc limit 5;
SQL""",
                 "note": "At 2 GiB (5 MB <code>work_mem</code>) the sorts and the hash aggregate spill to disk: <code>external merge  Disk</code>, <code>Batches</code> above 1. With a bigger machine the spill shrinks and then disappears."},
                {"id": "4.3", "title": "OLTP with pgbench",
                 "why": "<code>pgbench</code>, shipped in the EPAS image, on the primary: 8 clients for 15 seconds. The data set is small and fits in cache at any sizing, "
                        "so expect throughput to stay roughly flat while you resize. What changes is how much memory Postgres is allowed to use for it.",
                 "cmd": f"{PRIMARY}\nkubectl exec $PRIMARY -c postgres -- pgbench -U postgres -i -s 10 -q app\n"
                        "kubectl exec $PRIMARY -c postgres -- pgbench -U postgres -c 8 -j 4 -T 15 -P 5 app",
                 "note": "Running this while a roll is in progress is instructive too: the number drops, and recovers once the primary has moved."},
            ],
        },
        # ═══════════════════════════ 5 · WRAP-UP ═══════════════════════════
        {
            "id": "wrapup", "nav": "Wrap-up", "icon": "governance",
            "eyebrow": "Step 5 · What to take away",
            "title": "Wrap-up: how to think about Dynatune on Kubernetes",
            "lede": "Dynatune is a start-time calculation. On a VM that is a reboot. On Kubernetes it is a rolling restart, which the operator already knows how to do safely.",
            "concepts": [
                {"h": "The pod is the machine", "p": "Size the pod and you size the database: the limit is the input, Dynatune the function. The shim in this demo stands in for an "
                    "environment where the pod's limit is what Postgres sees."},
                {"h": "Rolling, not downtime", "p": "Replicas restart one at a time, then the primary switches over to an updated replica. Applications behind <code>-rw</code> see a short "
                    "gap at the switchover, and with quorum synchronous replication no commit is lost."},
                {"h": "Know who owns what", "p": "The EDB operator owns <code>edb_dynatune</code> (it is pinned to 0), so turning it on is an out-of-band edit. "
                    "Anything declarative (profile, pinned values, pod size) stays in the <code>Cluster</code> and survives a rebuild. Decide before production which of the two you want."},
            ],
            "docs": [("Using Dynatune", DYNA), ("EDB Postgres for Kubernetes", DOCS + "/"), ("Rolling updates", DOCS + "/rolling_update/")],
            "steps": [
                {"id": "5.1", "title": "What did the operator do?",
                 "why": "Every restart you triggered is in the cluster's event stream: the operator's reasoning, in order.",
                 "cmd": f"kubectl get events --field-selector involvedObject.name={C} --sort-by=.lastTimestamp | tail -25"},
                {"id": "5.2", "title": "Back to the starting point", "danger": True,
                 "why": "Removes the writer and the cluster, with its volumes. The operator, the images and the shim stay, so you can run the tab 2 steps again.",
                 "cmd": f"kubectl delete deployment app-writer --ignore-not-found\nkubectl delete cluster {C} --wait=true --timeout=300s\nkubectl delete pvc --all --wait=false"},
            ],
        },
    ]


_TABS = None


def all_tabs():
    global _TABS
    if _TABS is None:
        _TABS = tabs()
    return _TABS


def render():
    out = []
    for t in all_tabs():
        steps = [{k: v for k, v in s.items() if not callable(v)} | {"has_done": callable(s.get("done"))} for s in t["steps"]]
        out.append({**{k: v for k, v in t.items() if k != "steps"}, "steps": steps})
    return {"tabs": out}


_DONE = None


def evaluate_done(state):
    global _DONE
    if _DONE is None:
        _DONE = [(s["id"], s["done"]) for t in all_tabs() for s in t["steps"] if callable(s.get("done"))]
    res = {}
    for sid, fn in _DONE:
        try:
            res[sid] = bool(fn(state))
        except Exception:  # noqa: BLE001
            res[sid] = False
    return res
