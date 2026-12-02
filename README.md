# Dynatune on EDB CloudNativePG Studio

An interactive, GUI-driven demo of **EPAS Dynatune running on Kubernetes**, managed by the **EDB Postgres for Kubernetes** operator (the EDB build of CloudNativePG), on a local **kind** cluster.

Dynatune sizes `shared_buffers`, `work_mem`, `maintenance_work_mem`, `effective_cache_size` and friends **once, when the server starts**, from the RAM of the machine. On Kubernetes the machine is the pod, and "start" is a **rolling restart** by the operator. This demo lets you resize the pod and turn the dials, and shows what the operator does to apply them while an application keeps writing.

It is the Kubernetes sibling of [`../dynatune`](../dynatune) (one container, a GUI over `pg_ctl`) and uses the look and feel of [`../cnpg-new`](../cnpg-new): every step shows the exact command, lets you edit it, and runs it, and a **Live cluster graph** next to the steps shows what Kubernetes and Dynatune make of it.

```
./00-provision.sh      # kind + EDB images + host shim + web UI (about 3 minutes the first time)
open http://localhost:8091
./99-deprovision.sh    # remove everything
```

## What you do

| Tab | Teaches | Features |
|---|---|---|
| 00 Intro | The story, the architecture, environment checks | **Reset the demo** |
| 01 Platform | Install the EDB operator, see the machine Dynatune measures | pull secret, `kubectl cnp`, CRDs, the host shim |
| 02 Cluster | A 3-instance EPAS cluster from one manifest | quorum sync replication, the -rw/-ro/-r services, NodePort, a writer application |
| 03 Dynatune | **The point of the demo** | who owns `edb_dynatune`, what machine Dynatune sees, switch it on, rolling restart, resize the pod, turn the dial, workload profile, pin a parameter |
| 04 Workload | Does the sizing matter? | 2M-row reporting table, `EXPLAIN ANALYZE` spill check, `pgbench` |
| 05 Wrap-up | What to take away | operator events, cleanup |

Steps that choose a value (pod size, `edb_dynatune`, profile) have a row of **chips** above the command: click one, it rewrites the first line of the command, press Run.

## What is real, what is simulated, and one thing you should know

| | |
|---|---|
| **Real** | the EDB operator (1.30.1), EPAS 17.12, the rolling restarts and switchovers, quorum synchronous replication, Dynatune itself, every number in the tables |
| **Simulated** | the **machine size**. A pod sees the RAM of its *node*, not its memory limit, and so would Dynatune: all pods would be sized for the whole kind node. `shim/fakehost.c` is a small `LD_PRELOAD` library that answers `sysinfo(2)` and `/proc/meminfo` with `DT_FAKE_MEM_MB`, which the Cluster manifest fills from the pod's own `limits.memory` through the Downward API. So **the pod spec is the machine spec**. Step 3.3 shows the four views side by side. |
| **Worked around** | **the EDB operator owns `edb_dynatune`.** It writes `edb_dynatune = '0'` into its own `custom.conf` and its admission webhook rejects the parameter in `spec.postgresql.parameters` (`Can't set fixed configuration parameter`, step 3.2). Out of the box Dynatune is therefore **off** in an operator-managed EPAS pod. This demo turns it on by writing `edb_dynatune` into `postgresql.auto.conf` on every instance, which Postgres reads after `custom.conf` (step 3.4), and commenting `shared_buffers` and `max_connections` out of `postgresql.conf` so Dynatune may size them. That edit is **not declarative**: the operator does not know about it, and a replica cloned later inherits it from the primary's volume. `edb_dynatune_profile`, pinned parameters and the pod size *are* declarative. Say this out loud in the demo; it is a design decision to take before production. |

## Architecture

```mermaid
flowchart LR
  B["Browser<br/>localhost:8091"] --> S["Studio server<br/>(Python, on the host)"]
  S -- "kubectl, kubectl proxy" --> K
  subgraph K["kind cluster: dynatune-demo (1 control plane, 3 PostgreSQL nodes)"]
    direction LR
    OP["postgresql-operator-system<br/>EDB Postgres for Kubernetes 1.30.1"]
    subgraph PG["Cluster pg-epas: 3 x EPAS 17"]
      P1["pg-epas-1 primary<br/>limits.memory 8Gi"]
      P2["pg-epas-2 replica"]
      P3["pg-epas-3 replica"]
    end
    CM["ConfigMap fakehost<br/>fakehost.so"]
    APP["app-writer<br/>INSERT via pg-epas-rw"]
  end
  OP -- "rolling restart: replicas, then switchover" --> PG
  CM -. "LD_PRELOAD, DT_FAKE_MEM_MB = limits.memory" .-> PG
  APP --> P1
  P1 -- "quorum sync replication" --> P2
  P1 --> P3
```

### What happens when you resize the pod

```mermaid
sequenceDiagram
  actor U as Presenter
  participant K as kubectl
  participant OP as EDB operator
  participant R as Replicas
  participant P as Primary
  U->>K: patch Cluster: limits.memory 2Gi -> 8Gi
  K->>OP: spec changed, pod template differs
  loop each replica, one at a time
    OP->>R: delete pod, recreate with the new limit
    R->>R: postmaster starts: Dynatune reads 8 GiB (shim), sizes shared_buffers, work_mem, ...
    R-->>OP: ready, streaming again
  end
  OP->>R: switchover: promote an updated replica
  OP->>P: demote, recreate with the new limit
  Note over P,R: the writer saw a gap of a second or two at the switchover, no lost commit (quorum sync)
```

* **The UI** is a small Python server (standard library only) with a static front end. It runs on your machine, not in a container, because it drives `kubectl` and `kind`. It listens on `127.0.0.1` only and rejects requests that do not come from `localhost` with its own header, because it executes the commands you see.
* **The demo's kubeconfig** is private: `state/kubeconfig`, with `demo` as default namespace. Your own `~/.kube/config` is never touched. To use the same `kubectl` in a terminal: `export KUBECONFIG="$PWD/state/kubeconfig"`.
* **Nothing about progress is stored.** A step is marked *done* when the cluster says so. Steps without a derived state show *ran* after a successful run in the current page session.

### The Live cluster graph

* **Pod cards**: role (primary in dark blue, replicas light), the EPAS version and the pod's RAM, what Dynatune sized (`shared_buffers`, `work_mem`), replication lag or LSN. A pod that is shutting down is red, one that is starting pulses orange. A promoted replica flashes. Pinned values carry a `◆`.
* **Dynatune card** (right): the machine (pod limit), `edb_dynatune`, the profile, and four parameters as bars with a tick for the community default. It turns gold and says **RESTART PENDING** between "you changed the dial" and "the operator restarted Postgres".
* **Table** underneath: one row per instance with RAM, dials and sizes. A value that just changed is highlighted for five seconds, so you see the roll move through the instances.
* Animated lines show streaming replication (thicker when synchronous) and the application's writes through `-rw`.
* **SQL Console** (top bar): `psql` on any live instance. **Bash Console**: a real shell with the demo's `kubectl`.

## Prerequisites

* Docker (about 6 GB free for images, a few GB of RAM for the kind nodes), `kind`, `kubectl`, `python3`
* The EDB `kubectl cnp` plugin (step 1.2 shows how to install it)
* **An EDB subscription token** in `~/.tokens/edb_subscription_token` (get it at <https://www.enterprisedb.com/accounts/profile>). It is used to pull the operator and EPAS images from `docker.enterprisedb.com` and is never written into this repository.
* Internet access: `docker.enterprisedb.com`, `get.enterprisedb.io` (operator manifest), `github.com` (plugin installer), Docker Hub (`almalinux:9`, used once to compile the shim)

Works natively on Apple Silicon and x86.

## Demo flow (about 30 minutes, plus waiting)

1. **Intro**: the story and the picture. Expand the Live cluster graph once so everybody knows what to look at.
2. **Platform** (4 min): pull secret, install the operator live. Show step 1.6, the shim, as the one simulated part.
3. **Cluster** (4 min): deploy `pg-epas`, watch the primary and replicas appear. Load data, start the writer.
4. **Dynatune** (15 min): 3.1 Dynatune is off, and who wrote the 0. 3.2 The webhook says no. 3.3 What machine Dynatune sees. 3.4 Switch it on and show **RESTART PENDING**. 3.5 Roll: replicas first, then the primary. 3.6 Resize the pod and watch the numbers follow. 3.7 Turn the dial. 3.8 Profile, declaratively. 3.9 and 3.10 Pin one parameter and release it.
5. **Workload** (5 min): load `sales`, run the reporting query at a small size, resize, run it again and compare the spill.

Each rolling restart takes about 45 to 60 seconds. Use that time to talk, and to point at the graph. **Reset the demo** on the Intro tab starts over in a few seconds (it keeps kind, the images and the shim).

## What we measured (EPAS 17.12, this setup)

Reproduce these with steps 3.6 to 3.8 (observations, not documented formulas). Every row is a real rolling restart.

| Pod limit | `edb_dynatune` | Profile | `shared_buffers` | `work_mem` | `maintenance_work_mem` | `effective_cache_size` | `random_page_cost` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2 GiB | 66 | oltp | 512 MB | 5 MB | 102 MB | 4 GB | 4 |
| 2 GiB | 100 | oltp | 512 MB | 5 MB | 102 MB | 4 GB | 3.5 |
| 8 GiB | 33 | oltp | 1.3 GB | 10 MB | 204 MB | 4 GB | 4 |
| 8 GiB | 66 and 100 | oltp | 2 GB | 20 MB | 409 MB | 4 GB | 4 |
| 8 GiB | 100 | reporting | 1.3 GB | 10 MB | 204 MB | 4 GB | 4 |
| 32 GiB | 66 | oltp | 8 GB | 64 MB | 1 GB | 5.8 GB | 4 |
| 64 GiB | 100 | oltp | 8 GB | 64 MB | 1 GB | 33.7 GB | 3.5 |
| 64 GiB | 100 | reporting | 8 GB | 64 MB | 1 GB | 5.8 GB | 4 |

* `shared_buffers` stops growing at **8 GB**, `work_mem` at **64 MB**, `maintenance_work_mem` at **1 GB**.
* `random_page_cost` only moved (to 3.5) at `edb_dynatune = 100` with `oltp`; `max_connections` never moved (100).
* Above 33, `oltp` sizes memory more generously than `reporting`; "reporting" does not mean more `work_mem`.
* `effective_cache_size` stays at 4 GB on small pods and only grows on large ones.
* A rolling restart took 35 to 60 seconds. With quorum synchronous replication, the writer logged no failed insert across the restarts.

## Files

```
00-provision.sh    kind, EDB images, pull and load, host shim ConfigMap, web UI
99-deprovision.sh  delete kind and stop the UI
config.env         versions, names, ports
kind-config.yaml   1 control plane, 3 postgres nodes
shim/fakehost.c    the LD_PRELOAD library behind "the pod is the machine"
app/server.py      the server: runs commands, polls the cluster, SQL console, bash console
app/content.py     the narrative and the command of every step
app/reset.sh       what the Reset button runs
app/static/        the front end (index.html, app.css, app.js, live.js)
state/             generated, git-ignored (kubeconfig, UI log, compiled shim)
```

## Credentials (local kind only)

| What | Value |
|---|---|
| PostgreSQL `app` user | generated by the operator, in secret `pg-epas-app` (`kubectl get secret pg-epas-app -o jsonpath='{.data.password}' \| base64 -d`) |
| PostgreSQL superuser `postgres` | secret `pg-epas-superuser`; inside a pod `psql -U postgres` works without a password |
| PostgreSQL from the host | `localhost:15433` (NodePort 30432 of the first worker), database `app` |

## Troubleshooting

* **The UI says "kind cluster unreachable"**: `./00-provision.sh` creates `state/kubeconfig`. Re-run it, it is safe to repeat.
* **`docker login to docker.enterprisedb.com failed`**: the token in `~/.tokens/edb_subscription_token` is missing or expired.
* **A pod stays `Pending` or `ImagePullBackOff`**: the pull secret (step 1.3) must exist in `postgresql-operator-system` *before* the cluster is created; the operator copies it into `demo`.
* **`Cluster ... invalid: Can't set fixed configuration parameter`**: that is step 3.2 doing its job. `edb_dynatune` cannot be set in the Cluster.
* **Dynatune shows 0 after step 3.4**: it only applies at start. Run the rolling restart in step 3.5.
* **Pod limits above what your Docker VM has** (the 32 and 64 GiB chips) are accepted by Kubernetes and fine for a demo: Postgres does not touch memory it is not asked to use.
* The UI log is `state/ui.log`.

## TODO / To fix

* Host simulation covers RAM only (CPU count is not simulated).
* Making `edb_dynatune` declarative would need operator support (or a custom image that carries the setting): today it is an out-of-band edit.
