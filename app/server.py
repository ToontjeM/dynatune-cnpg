#!/usr/bin/env python3
"""Dynatune on EDB CloudNativePG Studio: tutorial server.

Serves the web UI, runs the commands you see in each step (what the browser shows is exactly what executes),
and keeps a live picture of the kind cluster for the "Live cluster graph". Nothing about progress is stored:
"done" is derived from the live cluster, so the UI always reflects reality.

Standard library only. It talks to Kubernetes through `kubectl proxy` for the cheap, frequent reads and runs
`kubectl` itself for everything a step does. Listens on 127.0.0.1 only.
"""
import json
import os
import re
import signal
import subprocess
import threading
import time
import codecs
import base64
import fcntl
import pty
import select
import struct
import termios
import mimetypes
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import urllib.request
import urllib.error

import content

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.dirname(HERE)
STATIC = os.path.join(HERE, "static")
PORT = int(os.environ.get("UI_PORT", "8091"))
KUBECONFIG = os.environ.get("KUBECONFIG") or os.path.join(DEMO, "state", "kubeconfig")
ENV = {**os.environ, "KUBECONFIG": KUBECONFIG, "NO_COLOR": "1", "TERM": "dumb",
       "PATH": ":".join([os.path.join(DEMO, "app", "bin"), "/opt/homebrew/bin", "/usr/local/bin",
                         os.path.expanduser("~/.local/bin"), os.environ.get("PATH", "")]),
       "PG_HOST_PORT": os.environ.get("PG_HOST_PORT", "15433")}
NS_DEMO, NS_OPERATOR = "demo", "postgresql-operator-system"
API = "/apis/postgresql.k8s.enterprisedb.io/v1"      # the EDB build of CloudNativePG: same shapes, different API group
LABEL = "k8s.enterprisedb.io"                         # ... and different label / annotation prefix


# ═══════════════════════════ talking to Kubernetes ═══════════════════════════
class Proxy:
    """`kubectl proxy` on a random port: fast JSON reads without spawning kubectl for every poll."""
    def __init__(self):
        self.proc, self.base, self.lock = None, None, threading.Lock()

    def ensure(self):
        with self.lock:
            if self.proc and self.proc.poll() is None and self.base:
                return self.base
            if not os.path.exists(KUBECONFIG):
                return None
            try:
                self.proc = subprocess.Popen(["kubectl", "proxy", "--port=0", "--address=127.0.0.1"], env=ENV,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                             start_new_session=True)
                line = self.proc.stdout.readline()
                m = re.search(r"127\.0\.0\.1:(\d+)", line)
                self.base = f"http://127.0.0.1:{m.group(1)}" if m else None
            except Exception:  # noqa: BLE001
                self.base = None
            return self.base

    def get(self, path, timeout=4):
        base = self.ensure()
        if not base:
            raise ConnectionError("no kube proxy")
        try:
            with urllib.request.urlopen(base + path, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return {"items": []}        # CRD not installed yet (or no access): nothing to list
            raise

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except Exception:  # noqa: BLE001
                pass


PROXY = Proxy()


def sh(args, timeout=15, stdin=None):
    """Run a command with the demo's kubeconfig. Returns (rc, stdout+stderr)."""
    try:
        p = subprocess.run(args, env=ENV, capture_output=True, text=True, timeout=timeout, input=stdin, cwd=DEMO)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except Exception as e:  # noqa: BLE001
        return 1, str(e)



# ═══════════════════════════ live state ═══════════════════════════
STATE = {"connected": False, "t": 0}
HOLD = {}         # (ns, cluster, replica) -> last peak replication lag, kept a few seconds so a short burst stays visible
HOLD_SECS = 8
PROBES = {}       # "ns/cluster" -> {"t": time, ...}   what the primary itself says (LSN, replication)
TUNES = {}        # "ns/pod" -> {"t": time, ...}       what Dynatune made of every instance (settings it sized, uptime)
wake = threading.Event()
pool = ThreadPoolExecutor(max_workers=8)

PROBE_SQL = """SELECT json_build_object(
 'lsn', pg_current_wal_lsn()::text,
 'tl', (SELECT timeline_id FROM pg_control_checkpoint()),
 'ver', current_setting('server_version'),
 'repl', (SELECT coalesce(json_agg(json_build_object('app', application_name, 'state', state, 'sync', sync_state,
          'lag', pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn),
          'rlag', (extract(epoch from replay_lag) * 1000)::int)), '[]'::json) FROM pg_stat_replication),
 'rows', (SELECT coalesce(sum(n_live_tup), 0) FROM pg_stat_user_tables),
 'size', pg_database_size(current_database()))"""

# what Dynatune sizes (shared_buffers, work_mem, maintenance_work_mem, effective_cache_size, random_page_cost, max_connections,
# wal_buffers) plus the two dials, read from every instance. A value whose source is not "default" is set by hand ("pinned").
TUNE_SQL = """SELECT json_build_object(
 'dt', current_setting('edb_dynatune')::int, 'prof', current_setting('edb_dynatune_profile'),
 'sb', pg_size_bytes(current_setting('shared_buffers')), 'wm', pg_size_bytes(current_setting('work_mem')),
 'mwm', pg_size_bytes(current_setting('maintenance_work_mem')), 'ecs', pg_size_bytes(current_setting('effective_cache_size')),
 'wb', pg_size_bytes(current_setting('wal_buffers')), 'rpc', current_setting('random_page_cost')::float,
 'mc', current_setting('max_connections')::int,
 'pinned', (SELECT coalesce(json_agg(name), '[]'::json) FROM pg_settings WHERE source <> 'default'
            AND name IN ('shared_buffers','work_mem','maintenance_work_mem','effective_cache_size','random_page_cost','max_connections','wal_buffers')),
 'pending', (SELECT coalesce(json_agg(name), '[]'::json) FROM pg_settings WHERE pending_restart),
 'up', extract(epoch from now() - pg_postmaster_start_time())::int,
 'rec', pg_is_in_recovery())"""


def hold_lag_peaks(ns, cluster, d):
    """Replicas catch up in milliseconds, far faster than we sample. Keep the highest lag seen in the last few seconds
    (bytes behind, and Postgres' own replay_lag in ms) so a burst of writes is visible in the panel instead of always reading 0."""
    now = time.time()
    for r in d.get("repl", []):
        key = (ns, cluster, r["app"])
        cur = (r.get("lag") or 0, r.get("rlag") or 0)
        prev = HOLD.get(key)
        if prev and now - prev["t"] < HOLD_SECS and prev["v"] > cur:
            cur = prev["v"]
        else:
            HOLD[key] = {"v": cur, "t": now}
        r["lag"], r["rlag"] = cur


def psql_json(ns, pod, sql, timeout=8):
    for db in ("app", "postgres"):
        rc, out = sh(["kubectl", "-n", ns, "exec", pod, "-c", "postgres", "--", "psql", "-X", "-U", "postgres", "-d", db, "-Atc", sql], timeout=timeout)
        if rc == 0:
            try:
                return json.loads(out.strip().splitlines()[-1])
            except Exception:  # noqa: BLE001
                return None
        if "does not exist" not in out:
            return None
    return None


def probe(ns, cluster, pod):
    d = psql_json(ns, pod, PROBE_SQL)
    if d:
        d["t"] = time.time()
        hold_lag_peaks(ns, cluster, d)
        PROBES[f"{ns}/{cluster}"] = d
        return
    # keep a stale probe for a few seconds (a failover is not an error), then drop it
    old = PROBES.get(f"{ns}/{cluster}")
    if old and time.time() - old["t"] > 12:
        PROBES.pop(f"{ns}/{cluster}", None)


def probe_tune(ns, pod):
    d = psql_json(ns, pod, TUNE_SQL)
    if d:
        d["t"] = time.time()
        TUNES[f"{ns}/{pod}"] = d
    else:
        TUNES.pop(f"{ns}/{pod}", None)        # the instance is down or restarting: do not show stale numbers


def tag_of(image):
    return (image or "").rsplit(":", 1)[-1] if image and ":" in image.rsplit("/", 1)[-1] else (image or "")


def mem_mb(q):
    """'2Gi' / '512Mi' / '1073741824' -> MiB (None if unset)."""
    if not q:
        return None
    m = re.fullmatch(r"([0-9.]+)\s*([A-Za-z]*)", str(q))
    if not m:
        return None
    n, u = float(m.group(1)), m.group(2)
    f = {"": 1 / 1048576, "Ki": 1 / 1024, "Mi": 1, "Gi": 1024, "Ti": 1048576, "K": 1000 / 1048576, "M": 1e6 / 1048576, "G": 1e9 / 1048576}.get(u)
    return int(round(n * f)) if f else None


def jl(s, default=None):
    try:
        return json.loads(s)
    except Exception:  # noqa: BLE001
        return default


def app_target(deploys):
    """Which host the demo's writer application connects to."""
    for d in deploys:
        if d["metadata"]["namespace"] == NS_DEMO and d["metadata"]["name"] == "app-writer":
            for c in d["spec"]["template"]["spec"].get("containers", []):
                env = {e["name"]: e.get("value", "") for e in c.get("env", [])}
                host = env.get("PGHOST", "").split(".")[0]
                if host:
                    return {"host": host}
    return None


def build_state():
    g = PROXY.get
    nodes_j = g("/api/v1/nodes")["items"]
    pods_j = g("/api/v1/pods")["items"]
    pvcs_j = g("/api/v1/persistentvolumeclaims")["items"]
    clusters_j = g(API + "/clusters")["items"]
    deploys_j = g("/apis/apps/v1/deployments")["items"]
    secrets_j = g(f"/api/v1/namespaces/{NS_DEMO}/secrets")["items"]
    cms_j = g(f"/api/v1/namespaces/{NS_DEMO}/configmaps")["items"]

    nodes = []
    for n in sorted(nodes_j, key=lambda n: n["metadata"]["name"]):
        lab = n["metadata"].get("labels", {})
        kind = "control" if "node-role.kubernetes.io/control-plane" in lab else lab.get("workload", "worker")
        ready = any(c["type"] == "Ready" and c["status"] == "True" for c in n["status"].get("conditions", []))
        nodes.append({"name": n["metadata"]["name"], "short": n["metadata"]["name"].replace("dynatune-demo-", "") or "node",
                      "kind": kind, "ready": ready, "zone": lab.get("topology.kubernetes.io/zone", ""),
                      "memMb": mem_mb((n["status"].get("capacity") or {}).get("memory", "").replace("Ki", "Ki"))})

    pods = []
    for p in pods_j:
        ns, md, sp, st = p["metadata"]["namespace"], p["metadata"], p["spec"], p["status"]
        lab = md.get("labels", {})
        if ns in ("kube-system", "local-path-storage"):
            continue
        if lab.get(f"{LABEL}/podRole") == "instance":
            kind = "pg"
        elif lab.get(f"{LABEL}/jobRole"):
            kind = "job"
        elif ns == NS_OPERATOR:
            kind = "operator"
        elif ns == NS_DEMO and lab.get("app") == "app-writer":
            kind = "app"
        else:
            continue
        cs = st.get("containerStatuses", [])
        ready = st.get("phase") == "Running" and bool(cs) and all(c.get("ready") for c in cs)
        waiting = next((c["state"]["waiting"]["reason"] for c in cs if c.get("state", {}).get("waiting")), "")
        if not waiting:
            waiting = next((c["state"]["waiting"]["reason"] for c in st.get("initContainerStatuses", []) if c.get("state", {}).get("waiting")), "")
        deleting = bool(md.get("deletionTimestamp"))
        main = next((c for c in sp.get("containers", []) if c["name"] == "postgres"), (sp.get("containers") or [{}])[0])
        lim = ((main.get("resources") or {}).get("limits") or {}).get("memory", "")
        status = "Terminating" if deleting else (waiting or st.get("phase", ""))
        tune = TUNES.get(f"{ns}/{md['name']}")
        if tune and (time.time() - tune["t"] > 20 or not ready or deleting):
            tune = None                     # a pod that is starting or stopping shows no numbers, not stale ones
        pods.append({"ns": ns, "name": md["name"], "node": sp.get("nodeName", ""), "phase": st.get("phase", ""), "ready": ready, "deleting": deleting,
                     "status": status, "kind": kind, "cluster": lab.get(f"{LABEL}/cluster", ""),
                     "role": lab.get(f"{LABEL}/instanceRole", ""), "job": lab.get(f"{LABEL}/jobRole", ""), "image": tag_of(main.get("image", "")),
                     "memLimit": lim, "memMb": mem_mb(lim), "tune": tune,
                     "restarts": sum(c.get("restartCount", 0) for c in cs), "created": md.get("creationTimestamp", "")})

    pvcs = [{"ns": v["metadata"]["namespace"], "name": v["metadata"]["name"], "cluster": v["metadata"].get("labels", {}).get(f"{LABEL}/cluster", ""),
             "size": v["spec"]["resources"]["requests"].get("storage", ""), "bound": v["status"].get("phase") == "Bound"} for v in pvcs_j
            if v["metadata"].get("labels", {}).get(f"{LABEL}/cluster")]

    clusters = []
    for c in clusters_j:
        md, sp, st = c["metadata"], c["spec"], c.get("status", {})
        ns, name = md["namespace"], md["name"]
        pr = PROBES.get(f"{ns}/{name}")
        if pr and time.time() - pr["t"] > 15:
            pr = None
        res = (sp.get("resources") or {}).get("limits") or {}
        pins = {k: v for k, v in ((sp.get("postgresql") or {}).get("parameters") or {}).items()}
        clusters.append({
            "ns": ns, "name": name, "phase": st.get("phase", "Creating"), "reason": st.get("phaseReason", ""),
            "instances": sp.get("instances", 1), "ready": st.get("readyInstances", 0), "primary": st.get("currentPrimary", ""),
            "target": st.get("targetPrimary", ""), "image": tag_of(st.get("image") or sp.get("imageName", "")),
            "specMem": res.get("memory", ""), "specMemMb": mem_mb(res.get("memory", "")), "params": pins,
            "profile": pins.get("edb_dynatune_profile", ""),
            "wal": pr["lsn"] if pr else "", "tl": pr["tl"] if pr else None, "rows": int(pr["rows"]) if pr else None,
            "repl": pr["repl"] if pr else [], "size": pr["size"] if pr else None,
            "ver": pr["ver"].split(" ")[0] if pr else "",
        })

    poolers = []
    dep_ok = {f'{d["metadata"]["namespace"]}/{d["metadata"]["name"]}': (d.get("status", {}).get("availableReplicas") or 0) >= 1 for d in deploys_j}
    ops = {"operator": dep_ok.get(f"{NS_OPERATOR}/postgresql-operator-controller-manager", False),
           "pullsecret": any(s["metadata"]["name"] == "edb-pull-secret" for s in g(f"/api/v1/namespaces/{NS_OPERATOR}/secrets")["items"]),
           "shim": any(m["metadata"]["name"] == "fakehost" for m in cms_j)}
    names = {"clusters": {c["name"] for c in clusters}, "deployments": {k.split("/")[1] for k, v in dep_ok.items() if v},
             "secrets": {x["metadata"]["name"] for x in secrets_j}}
    state = {"connected": True, "t": time.time(), "nodes": nodes, "pods": pods, "pvcs": pvcs, "clusters": clusters, "poolers": poolers, "ops": ops,
             "app": app_target(deploys_j), "_names": names,
             "ports": {"pg": int(ENV["PG_HOST_PORT"]), "ui": PORT}}
    state["done"] = content.evaluate_done(state)
    state["blocked"] = content.evaluate_blocked(state)
    return state


def poller():
    last_probe = 0
    while True:
        try:
            st = build_state()
            now = time.time()
            if now - last_probe > 2.0:
                last_probe = now
                for c in st["clusters"]:
                    for p in st["pods"]:
                        if p["kind"] == "pg" and p["cluster"] == c["name"] and p["ready"] and not p["deleting"]:
                            pool.submit(probe_tune, p["ns"], p["name"])
                            if p["name"] == c["primary"]:
                                pool.submit(probe, c["ns"], c["name"], c["primary"])
            STATE.clear()
            STATE.update(st)
        except Exception as e:  # noqa: BLE001
            STATE.clear()
            STATE.update({"connected": False, "t": time.time(), "error": str(e)[:200], "nodes": [], "pods": [], "clusters": [], "done": {}})
            PROXY.stop()
        wake.wait(1.5)
        wake.clear()


def public_state():
    return {k: v for k, v in STATE.items() if not k.startswith("_")}


# ═══════════════════════════ running commands ═══════════════════════════
# `kubectl cnpg psql` runs `kubectl exec -it`; with a heredoc on stdin it prints this harmless warning on every call
NOISE = "Unable to use a TTY - input is not a terminal or the right kind of file\n"
JOBS = {}
JOB_SEQ = [0]
JOB_LOCK = threading.Lock()
MAX_OUT = 3_000_000


class Job:
    def __init__(self, cmd, step=""):
        with JOB_LOCK:
            JOB_SEQ[0] += 1
            self.id = JOB_SEQ[0]
        self.cmd, self.step, self.out, self.done, self.rc, self.t0, self.t1 = cmd, step, "", False, None, time.time(), None
        self.proc = None
        JOBS[self.id] = self
        for old in [k for k in JOBS if k < self.id - 40]:
            JOBS.pop(old, None)
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            self.proc = subprocess.Popen(["bash", "-c", self.cmd], cwd=DEMO, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, start_new_session=True)
            wake.set()
            while True:
                chunk = os.read(self.proc.stdout.fileno(), 4096)
                if not chunk:
                    break
                if len(self.out) < MAX_OUT:
                    self.out += dec.decode(chunk).replace(NOISE, "")
            self.proc.wait()
            self.rc = self.proc.returncode
        except Exception as e:  # noqa: BLE001
            self.out += f"\n[server error] {e}\n"
            self.rc = 1
        self.done, self.t1 = True, time.time()
        time.sleep(0.3)
        wake.set()

    def cancel(self):
        if self.proc and not self.done:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except Exception:  # noqa: BLE001
                pass


# ═══════════════════════════ SQL console ═══════════════════════════
def console_targets():
    out = []
    for c in STATE.get("clusters", []):
        pods = sorted([p for p in STATE.get("pods", []) if p["kind"] == "pg" and p["cluster"] == c["name"] and p["ns"] == c["ns"] and p["ready"] and not p["deleting"]], key=lambda p: p["name"])
        out.append({"ns": c["ns"], "cluster": c["name"], "primary": c["primary"],
                    "pods": [{"name": p["name"], "role": p["role"]} for p in pods]})
    return out


def run_psql(body):
    ns, pod, db, sql = body.get("ns", ""), body.get("pod", ""), body.get("db", "app"), body.get("sql", "")
    if not (re.fullmatch(r"[a-z0-9-]+", ns) and re.fullmatch(r"[a-z0-9-]+", pod) and re.fullmatch(r"[A-Za-z0-9_-]+", db)):
        return {"ok": False, "out": "bad target"}
    t0 = time.time()
    args = ["kubectl", "-n", ns, "exec", "-i", pod, "-c", "postgres", "--", "psql", "-X", "-U", "postgres", "-d", db, "-P", "pager=off", "-P", "null=∅"]
    try:
        p = subprocess.run(args, env=ENV, input=sql, capture_output=True, text=True, timeout=180)
        out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
        return {"ok": p.returncode == 0, "out": out.strip() or "(no output)", "ms": int((time.time() - t0) * 1000)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "out": "timed out after 180 s", "ms": 180000}


# ═══════════════════════════ Bash console (real pty) ═══════════════════════════
TERMS, TERM_LOCK, TERM_SEQ = {}, threading.Lock(), [0]
TERM_MAX = 2_000_000


class Term:
    """An interactive login-less bash on a pty. Output is kept in a buffer; the browser long-polls it by offset."""

    def __init__(self, cols, rows):
        with TERM_LOCK:
            TERM_SEQ[0] += 1
            self.id = TERM_SEQ[0]
            TERMS[self.id] = self
        env = {k: v for k, v in ENV.items() if k != "NO_COLOR"}
        env.update(TERM="xterm-256color", COLORTERM="truecolor", PS1=r"\[\e[1;33m\]dynatune\[\e[0m\] \w \$ ")
        self.buf, self.base, self.done, self.rc = bytearray(), 0, False, None
        self.cv = threading.Condition()
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            try:
                os.chdir(DEMO)
                os.execvpe("bash", ["bash", "--noprofile", "--norc", "-i"], env)
            finally:
                os._exit(127)
        self.resize(cols, rows)
        threading.Thread(target=self.pump, daemon=True).start()

    def resize(self, cols, rows):
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", max(2, rows), max(2, cols), 0, 0))
        except OSError:
            pass

    def pump(self):
        while True:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            if not data:
                break
            with self.cv:
                self.buf += data
                if len(self.buf) > TERM_MAX:
                    cut = len(self.buf) - TERM_MAX // 2
                    del self.buf[:cut]
                    self.base += cut
                self.cv.notify_all()
        try:
            _, st = os.waitpid(self.pid, 0)
            self.rc = os.waitstatus_to_exitcode(st)
        except Exception:  # noqa: BLE001
            self.rc = 0
        with self.cv:
            self.done = True
            self.cv.notify_all()

    def write(self, data):
        if not self.done:
            try:
                os.write(self.fd, data)
            except OSError:
                pass

    def read(self, off, wait=20.0):
        with self.cv:
            if off < self.base + len(self.buf) or self.done:
                pass
            else:
                self.cv.wait(wait)
            off = max(off, self.base)
            chunk = bytes(self.buf[off - self.base:])
            return {"data": base64.b64encode(chunk).decode(), "next": off + len(chunk), "done": self.done, "rc": self.rc}

    def close(self):
        if not self.done:
            try:
                os.killpg(self.pid, signal.SIGHUP)
            except Exception:  # noqa: BLE001
                try:
                    os.kill(self.pid, signal.SIGHUP)
                except Exception:  # noqa: BLE001
                    pass
        TERMS.pop(self.id, None)
        try:
            os.close(self.fd)
        except OSError:
            pass


# ═══════════════════════════ HTTP ═══════════════════════════
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _ok_host(self):
        # a local server that runs shell commands: refuse DNS-rebinding and cross-site requests
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("localhost", "127.0.0.1", "[::1]"):
            return False
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).hostname not in ("localhost", "127.0.0.1", "::1"):
            return False
        return True

    def _send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self._ok_host():
            return self._send(403, {"error": "forbidden"})
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/content":
            return self._send(200, content.render())
        if u.path == "/api/state":
            return self._send(200, public_state())
        if u.path == "/api/console":
            return self._send(200, console_targets())
        if u.path == "/api/term/read":
            t = TERMS.get(int(q.get("id", ["0"])[0]))
            if not t:
                return self._send(404, {"error": "unknown terminal"})
            return self._send(200, t.read(int(q.get("from", ["0"])[0])))
        if u.path == "/api/job":
            j = JOBS.get(int(q.get("id", ["0"])[0]))
            if not j:
                return self._send(404, {"error": "unknown job"})
            off = int(q.get("from", ["0"])[0])
            return self._send(200, {"text": j.out[off:], "next": len(j.out), "done": j.done, "rc": j.rc,
                                    "secs": round((j.t1 or time.time()) - j.t0, 1)})
        path = "/index.html" if u.path in ("/", "") else u.path
        fp = os.path.normpath(os.path.join(STATIC, path.lstrip("/")))
        if not fp.startswith(STATIC) or not os.path.isfile(fp):
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        with open(fp, "rb") as f:
            return self._send(200, f.read(), ctype + ("; charset=utf-8" if ctype.startswith("text/") or ctype.endswith("javascript") else ""))

    def do_POST(self):
        if not self._ok_host() or self.headers.get("X-Demo") != "1":
            return self._send(403, {"error": "forbidden"})
        ln = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(ln) or b"{}")
        u = urlparse(self.path)
        if u.path == "/api/run":
            cmd = body.get("cmd", "")
            if not cmd.strip():
                return self._send(400, {"error": "empty command"})
            return self._send(200, {"id": Job(cmd, body.get("step", "")).id})
        if u.path == "/api/reset":
            return self._send(200, {"id": Job("bash app/reset.sh", "reset").id})
        if u.path == "/api/cancel":
            j = JOBS.get(int(body.get("id", 0)))
            if j:
                j.cancel()
            return self._send(200, {})
        if u.path == "/api/term/open":
            return self._send(200, {"id": Term(int(body.get("cols", 80)), int(body.get("rows", 24))).id})
        if u.path.startswith("/api/term/"):
            t = TERMS.get(int(body.get("id", 0)))
            if not t:
                return self._send(404, {"error": "unknown terminal"})
            op = u.path.rsplit("/", 1)[1]
            if op == "input":
                t.write(base64.b64decode(body.get("data", "")))
            elif op == "resize":
                t.resize(int(body.get("cols", 80)), int(body.get("rows", 24)))
            elif op == "close":
                t.close()
            return self._send(200, {})
        if u.path == "/api/psql":
            return self._send(200, run_psql(body))
        self._send(404, {"error": "not found"})


def main():
    threading.Thread(target=poller, daemon=True).start()
    print(f"Dynatune on EDB CloudNativePG Studio on http://localhost:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()


if __name__ == "__main__":
    try:
        main()
    finally:
        for _t in list(TERMS.values()):
            _t.close()
        PROXY.stop()
