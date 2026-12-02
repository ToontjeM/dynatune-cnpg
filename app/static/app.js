/* Dynatune on EDB CloudNativePG Studio: front end. Plain JS, no build step. */
const S = { content: null, state: null, tab: "intro", ran: {}, jobs: {} };

/* ─────────────── boot ─────────────── */
async function boot() {
  $("#sql-open").addEventListener("click", openSqlConsole);
  $("#bash-open").addEventListener("click", openBashConsole);
  $("#live-toggle").addEventListener("click", () => setLive(!$("#layout").classList.contains("nolive") ? false : true));
  Live.mount($("#live"));
  try { setLive(localStorage.getItem("live") !== "off"); } catch { setLive(true); }
  S.content = await api("/api/content");
  buildTabs();
  const want = location.hash.slice(1);
  show(S.content.tabs.some((t) => t.id === want) ? want : "intro");
  await refresh();
  setInterval(refresh, 1200);
  if (new URLSearchParams(location.search).has("bash")) openBashConsole();
  if (new URLSearchParams(location.search).has("sql")) openSqlConsole();   // deep link, also handy for screenshots
  const fit = () => document.documentElement.style.setProperty("--top-h", $(".top").offsetHeight + "px");
  fit(); window.addEventListener("resize", fit);
}

function setLive(on) {
  $("#layout").classList.toggle("nolive", !on);
  $("#live-toggle").setAttribute("aria-pressed", String(on));
  try { localStorage.setItem("live", on ? "on" : "off"); } catch { /* private window */ }
  if (on && S.state) Live.update(S.state);
}

async function refresh() {
  try { S.state = await api("/api/state"); } catch { S.state = { connected: false, nodes: [], pods: [], clusters: [], backups: [], done: {} }; }
  renderPills(); markTabs(); markSteps(); fillChecks();
  if (!$("#layout").classList.contains("nolive")) Live.update(S.state);
}

function renderPills() {
  const st = S.state, box = $("#pills"); box.innerHTML = "";
  const pill = (cls, text) => box.append(h("span", { class: "pill " + cls }, h("i"), text));
  if (!st || !st.connected) return pill("bad", "kind cluster unreachable");
  pill("ok", `kind · ${st.nodes.length} nodes`);
  pill(st.ops.operator ? "ok" : "warn", st.ops.operator ? "EDB operator" : "operator not installed");
  const c = st.clusters[0];
  if (c) {
    const ok = c.phase.startsWith("Cluster in healthy state");
    pill(ok ? "ok" : "warn", ok ? "EPAS cluster healthy" : "cluster rolling…");
    const t = st.pods.filter((p) => p.kind === "pg" && p.tune).map((p) => p.tune);
    if (t.length) pill(t.every((x) => x.dt > 0) ? "ok" : "warn", t.every((x) => x.dt > 0) ? `Dynatune ${t[0].dt}%` : "Dynatune off");
  }
}

/* ─────────────── tabs ─────────────── */
function buildTabs() {
  const nav = $("#tabs"); nav.innerHTML = "";
  const add = (id, n, label) => nav.append(h("button", {
    class: "tab", role: "tab", id: "tab-" + id, "aria-selected": "false", onclick: () => show(id),
  }, h("span", { class: "n" }, n), label, h("span", { class: "tick", title: "all steps done" })));
  add("intro", "00", "Intro");
  S.content.tabs.forEach((t, i) => add(t.id, String(i + 1).padStart(2, "0"), t.nav));
}
function markTabs() {
  if (!S.content || !S.state) return;
  for (const t of S.content.tabs) {
    const need = t.steps.filter((s) => s.has_done);
    const ok = need.length && need.every((s) => S.state.done[s.id]);
    $("#tab-" + t.id)?.classList.toggle("done", !!ok);
  }
}
function markSteps() {
  if (!S.state) return;
  document.querySelectorAll(".step[data-id]").forEach((e) => {
    const id = e.dataset.id, derived = e.dataset.derived === "1";
    const d = derived ? S.state.done[id] : S.ran[id];
    e.classList.toggle("done", !!d);
    if (e.gate && S.state.connected) e.gate((S.state.blocked || {})[id] || []);   // a dropped poll keeps the last answer instead of blocking everything
    const l = $(".state span", e); if (l) l.textContent = d ? (derived ? "done" : "ran") : (derived ? "to do" : "");
  });
}
function show(id) {
  S.tab = id; location.hash = id;
  document.querySelectorAll(".tab").forEach((b) => b.setAttribute("aria-selected", b.id === "tab-" + id ? "true" : "false"));
  const main = $("#main"); main.innerHTML = "";
  main.append(id === "intro" ? introPage() : tabPage(S.content.tabs.find((t) => t.id === id)));
  markSteps(); fillChecks(); window.scrollTo({ top: 0 });
  $("#tab-" + id)?.scrollIntoView({ block: "nearest", inline: "center" });
}

/* ─────────────── intro ─────────────── */
const ICON = (n, w) => h("img", { src: `icons/${n}${w ? "_w" : ""}.svg`, alt: "", "aria-hidden": "true" });

function introPage() {
  const tabs = S.content.tabs;
  const page = h("div");
  page.append(h("section", { class: "hero" }, h("div", { class: "wrap" },
    h("div", {},
      h("div", { class: "bar" }),
      h("div", { class: "eyebrow", style: "color:var(--mist)" }, "EDB Postgres AI · Dynatune · CloudNativePG"),
      h("h1", { style: "margin-top:12px" }, "Dynatune on Kubernetes:", h("br"), "size the pod, roll the cluster"),
      h("p", { class: "lede" }, "EPAS Dynatune sizes the memory parameters of Postgres from the machine it starts on. Here the machine is a pod, managed by the EDB " +
        "CloudNativePG operator. Resize the pod, turn the dials, and watch the operator do a rolling restart that applies the new sizing, while an application keeps writing. " +
        "Every step is a real command you can read, edit and run."),
      h("div", { class: "cta" },
        h("button", { class: "btn gold", onclick: () => show("platform") }, "Start the demo"),
        h("button", { class: "btn ghost-light", onclick: () => document.getElementById("arch").scrollIntoView() }, "See the architecture")),
    ),
    h("div", { class: "hero-art", "aria-hidden": "true" },
      ["platform", "relational", "runtime", "machine_learning", "postgresql", "network"].map((n, i) =>
        h("div", { class: "ico" + (i === 2 ? " hi" : "") }, ICON(n, true)))),
  )));

  const wrap = h("div", { class: "wrap" });
  wrap.append(h("section", { class: "block" },
    h("div", { class: "seclabel" }, "What you will do"),
    h("div", { class: "pillars" }, tabs.map((t, i) => h("div", { class: "pillar" },
      h("div", { class: "num" }, String(i + 1).padStart(2, "0")),
      h("h3", {}, t.nav),
      h("p", {}, t.lede.replace(/<[^>]+>/g, "")),
      h("button", { class: "go", onclick: () => show(t.id) }, "Open " + t.nav.toLowerCase()))))));

  wrap.append(h("section", { class: "block", id: "arch" },
    h("div", { class: "seclabel" }, "How it fits together"),
    h("div", { class: "arch", html: ARCH_SVG }),
    h("div", { class: "strip blue" }, h("b", {}, "The idea: "),
      "Dynatune is a start-time calculation: RAM of the machine, times a percentage, shaped by a profile. In Kubernetes the machine is the pod and \"start\" is a rolling restart, "
      + "so changing the pod's memory limit is all it takes to re-tune the database.")));

  wrap.append(h("section", { class: "block" },
    h("div", { class: "seclabel" }, "What to watch for"),
    h("div", { class: "facts" }, h("ul", {},
      [["Nothing changes until restart", "Dynatune is read by the postmaster at start. After you change an input the Live graph shows RESTART PENDING, and the numbers stay put."],
       ["Replicas first", "A rolling restart takes the replicas one at a time, then switches the primary over to an updated replica. The writer rides through the -rw service."],
       ["Explicit wins", "Pin one parameter in the Cluster and Dynatune leaves exactly that one alone, and keeps sizing the rest."]]
        .map(([a, b]) => h("li", { html: `<b>${a}.</b> ${b}` }))),
      h("ul", {},
      [["The operator owns edb_dynatune", "It pins the parameter to 0 and rejects it in the Cluster. The demo turns Dynatune on out-of-band, and says so. Profile, pins and pod size are declarative."],
       ["One simulated part", "A pod sees the node's RAM, not its limit. A tiny LD_PRELOAD shim hands Postgres the limit instead. Everything else is the real operator, the real EPAS, the real Dynatune."],
       ["No lost commits", "Quorum synchronous replication means a restart costs a short gap at the switchover, never a transaction."]]
        .map(([a, b]) => h("li", { html: `<b>${a}.</b> ${b}` }))))));

  wrap.append(h("section", { class: "block" },
    h("div", { class: "seclabel" }, "This environment"),
    h("div", { class: "checks", id: "checks" }),
    h("div", { style: "margin-top:20px;display:flex;gap:10px;flex-wrap:wrap;align-items:center" },
      h("button", { class: "btn", id: "reset-btn", onclick: resetDemo }, "Reset the demo"),
      h("span", { style: "color:var(--slate);font-size:13px;flex:1;min-width:260px" },
        "Removes the cluster, the writer and the operator, and returns to the freshly provisioned platform. About a minute.")),
    h("p", { class: "footnote", html: "Your own terminal: <code>export KUBECONFIG=\"$PWD/state/kubeconfig\"</code> in the repository folder gives you the same <code>kubectl</code> the steps use." })));

  wrap.append(h("footer", { class: "foot" }, "©EDB 2026 — ALL RIGHTS RESERVED."));
  page.append(wrap);
  return page;
}

function fillChecks() {
  const box = $("#checks"); if (!box) return;
  const st = S.state; box.innerHTML = "";
  const row = (cls, a, b) => box.append(h("div", { class: "check " + cls }, h("span", { class: "dot" }), h("span", {}, h("b", {}, a), " ", h("small", {}, b))));
  if (!st || !st.connected) return row("bad", "kind cluster", "not reachable right now");
  const kinds = (k) => st.nodes.filter((n) => n.kind === k).length;
  const node = st.nodes.find((n) => n.kind === "postgres");
  row("ok", "kind cluster", `${st.nodes.length} nodes: ${kinds("postgres")} for PostgreSQL, 1 control plane. Each node sees ${node && node.memMb ? Math.round(node.memMb / 1024) + " GiB" : "all of Docker's"} RAM`);
  row(st.ops.shim ? "ok" : "bad", "Host shim (fakehost.so)", st.ops.shim ? "ConfigMap fakehost: lets Dynatune see a pod's memory limit instead of the node's RAM" : "missing: run ./00-provision.sh");
  row(st.ops.pullsecret ? "ok" : "warn", "EDB pull secret", st.ops.pullsecret ? "edb-pull-secret exists" : "not created yet: you do that in the Platform tab");
  row(st.ops.operator ? "ok" : "warn", "EDB Postgres for Kubernetes operator", st.ops.operator ? "installed" : "not installed yet: Platform tab");
  row("ok", "PostgreSQL from your laptop", `NodePort published on localhost:${st.ports.pg} once the cluster exists (user app)`);
}

async function resetDemo() {
  if (!confirm("Remove everything the demo created and return to the freshly provisioned platform?")) return;
  const b = $("#reset-btn"); b.disabled = true; b.textContent = "Resetting…";
  const { id } = await api("/api/reset", {});
  const out = h("pre", { class: "psqlout" }, "");
  const modal = openModal("Reset the demo", "removes the cluster, the writer and the operator. You can close this when it is done", out);
  modal.lock(true);                                      // closing only makes sense once the reset has finished
  let off = 0, text = "";
  try {
    for (;;) {
      const r = await api(`/api/job?id=${id}&from=${off}`); text += r.text; off = r.next;
      out.innerHTML = ansi(text); out.scrollTop = out.scrollHeight;
      if (r.done) { out.append(document.createTextNode(r.rc === 0 ? "\n✔ Reset complete. Start again in the Platform tab." : `\n✘ Reset failed (exit ${r.rc}).`)); out.scrollTop = out.scrollHeight; break; }
      await new Promise((r2) => setTimeout(r2, 500));
    }
  } catch (e) { out.append(document.createTextNode("\n[lost contact with the demo server] " + e)); }
  finally { modal.lock(false); }
  b.disabled = false; b.textContent = "Reset the demo"; S.ran = {};
  refresh();
}

const ARCH_SVG = (() => {
  const C = "#28495a", SL = "#567f8d", MI = "#a8c2ca", FR = "#e8f2f5", GO = "#e7c568", GOD = "#b8921f", GR = "#05825f", TE = "#1d9a9a", BL = "#2f7fd0", WA = "#fbf3e1";
  const mk = (c) => `<marker id="ia-${c.slice(1)}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="${c}"/></marker>`;
  const ar = (d, c, flow, w = 1.8, dash) => `<path d="${d}" fill="none" stroke="${c}" stroke-width="${w}" ${flow ? 'class="gflow"' : dash ? `stroke-dasharray="${dash}"` : ""} marker-end="url(#ia-${c.slice(1)})"/>`;
  const pill = (x, l) => `<rect x="${x}" y="12" width="124" height="24" rx="12" fill="#fff" stroke="${C}" stroke-width="1.4"/><text x="${x + 62}" y="28" text-anchor="middle" font-size="11.5" fill="${C}">${l}</text>`;
  const pod = (x, y, w, h, name, tag, l1, l2, l3, dark) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="9" fill="${dark ? C : FR}" stroke="${dark ? C : MI}" stroke-width="1.6"/>
    <circle cx="${x + 14}" cy="${y + 16}" r="5" fill="${GR}"/><text x="${x + 26}" y="${y + 20}" font-size="13" font-weight="700" fill="${dark ? "#fff" : C}">${name}</text>
    <text x="${x + 12}" y="${y + 42}" font-size="10" font-weight="700" letter-spacing=".1em" fill="${dark ? GO : SL}">${tag}</text>
    <text x="${x + 12}" y="${y + 62}" font-size="12" fill="${dark ? "#cfe0e6" : SL}">${l1}</text><text x="${x + 12}" y="${y + 78}" font-size="12" font-weight="700" fill="${dark ? "#fff" : C}">${l2}</text><text x="${x + 12}" y="${y + 94}" font-size="12" fill="${dark ? "#cfe0e6" : SL}">${l3}</text>
    <g transform="translate(${x + 12},${y + h - 20})"><rect width="11" height="8" rx="2" fill="none" stroke="${dark ? "#cfe0e6" : SL}" stroke-width="1.1"/><text x="16" y="7.5" font-size="9.5" fill="${dark ? "#cfe0e6" : SL}">PVC data + WAL</text></g>`;
  return `<svg viewBox="0 0 780 400" role="img" aria-label="Architecture: the EDB operator manages a three-instance EPAS cluster on three nodes. Each pod's memory limit is passed to Postgres through the Downward API and a shim, so Dynatune sizes shared_buffers and work_mem for it. Changing the limit makes the operator do a rolling restart.">
  <defs>${[C, SL, GOD, GR, TE, BL].map(mk).join("")}</defs>
  <text x="14" y="28" font-size="11" font-weight="700" letter-spacing=".12em" fill="${SL}">KIND CLUSTER</text>
  <rect x="190" y="12" width="124" height="24" rx="12" fill="#fff" stroke="${GR}" stroke-width="1.4"/><text x="252" y="28" text-anchor="middle" font-size="11.5" fill="${GR}">app-writer</text>${ar("M314 24 L328 24", GR, true, 1.8)}${pill(330, "pg-epas-rw")}${pill(480, "pg-epas-ro")}${pill(630, "pg-epas-r")}
  <rect x="14" y="120" width="170" height="104" rx="9" fill="#fff" stroke="${C}" stroke-width="1.6"/><text x="26" y="142" font-size="10" font-weight="700" letter-spacing=".1em" fill="${SL}">OPERATOR</text>
  <text x="26" y="164" font-size="13" font-weight="700" fill="${C}">EDB Postgres for K8s</text><text x="26" y="182" font-size="11.5" fill="${SL}">rolling restart:</text><text x="26" y="198" font-size="11.5" fill="${SL}">replicas, then switchover</text><circle cx="168" cy="138" r="5" fill="${GR}"/>
  <rect x="14" y="250" width="170" height="104" rx="9" fill="${WA}" stroke="${GO}" stroke-width="1.6"/><text x="26" y="272" font-size="10" font-weight="700" letter-spacing=".1em" fill="${SL}">YOU CHANGE</text>
  <text x="26" y="294" font-size="12" font-weight="700" fill="${C}">limits.memory</text><text x="26" y="312" font-size="12" font-weight="700" fill="${C}">edb_dynatune</text><text x="26" y="330" font-size="12" font-weight="700" fill="${C}">edb_dynatune_profile</text>
  ${ar("M184 172 L214 172", SL, false, 1.4, "4 4")}${ar("M99 250 L99 226", GOD, true, 2)}
  <rect x="216" y="58" width="560" height="326" rx="12" fill="none" stroke="${MI}" stroke-dasharray="6 5"/>
  <text x="228" y="78" font-size="10" font-weight="700" letter-spacing=".12em" fill="${SL}">PG-EPAS · EPAS 17</text><text x="762" y="78" text-anchor="end" font-size="11" font-weight="500" fill="${GR}">Cluster in healthy state</text>
  ${ar("M392 36 L306 118", C, false, 1.8)}${ar("M542 36 L486 118", SL, false, 1.3)}${ar("M542 36 L666 118", SL, false, 1.3)}
  ${pod(230, 120, 160, 128, "pg-epas-1", "PRIMARY", "limit 8 GiB →", "Dynatune sizes:", "shared_buffers 2 GB", true)}${pod(410, 120, 160, 128, "pg-epas-2", "REPLICA", "limit 8 GiB →", "Dynatune sizes:", "shared_buffers 2 GB", false)}${pod(590, 120, 160, 128, "pg-epas-3", "REPLICA", "limit 8 GiB →", "Dynatune sizes:", "shared_buffers 2 GB", false)}
  ${ar("M310 248 Q352 284 416 250", BL, true, 2.4)}${ar("M300 248 Q440 312 600 250", BL, true, 2.4)}
  <rect x="230" y="316" width="520" height="62" rx="9" fill="#fff" stroke="${SL}" stroke-width="1.4"/>
  <text x="244" y="335" font-size="10" font-weight="700" letter-spacing=".1em" fill="${SL}">INSIDE EVERY POD</text>
  <text x="244" y="354" font-size="11.5" fill="${C}">limits.memory → Downward API → DT_FAKE_MEM_MB → fakehost.so (LD_PRELOAD)</text>
  <text x="244" y="370" font-size="11.5" fill="${C}">→ Dynatune sizes shared_buffers, work_mem, ... at postmaster start</text>
  ${ar("M670 316 L670 252", GOD, true, 1.8)}
  </svg>`;
})();

/* ─────────────── modal ─────────────── */
function openModal(title, sub, ...body) {
  let locked = false;                                   // lock(true): ignore Escape, the backdrop and the x until lock(false)
  const tryClose = () => { if (!locked) close(); };
  let pinned = false;                                   // pin(true): Escape and the backdrop no longer close (a terminal needs Esc)
  const x = h("button", { class: "modal-x", "aria-label": "Close", onclick: tryClose }, "×");
  const modal = h("div", { class: "modal-back", onmousedown: (e) => { if (e.target === modal && !pinned) tryClose(); } },
    h("div", { class: "modal", role: "dialog", "aria-modal": "true" },
      h("div", { class: "modal-head" }, h("h2", {}, title), h("span", { class: "modal-sub" }, sub), x),
      h("div", { class: "modal-body" }, body)));
  const onkey = (e) => { if (e.key === "Escape" && !pinned) tryClose(); };
  const api2 = { close, lock, el: modal, pin: (v) => { pinned = v; }, onclose: null };
  function close() { if (api2.onclose) api2.onclose(); modal.remove(); document.removeEventListener("keydown", onkey); document.body.classList.remove("modal-open"); }
  function lock(on) { locked = on; x.disabled = on; x.title = on ? "available when the reset is complete" : ""; }
  document.addEventListener("keydown", onkey); document.body.classList.add("modal-open"); document.body.append(modal);
  return api2;
}

/* ─────────────── SQL console ─────────────── */
const CONSOLE_DEFAULT = `-- Any SQL (and psql meta-commands such as \\dt) against a live instance
select version();
select pg_is_in_recovery() as is_replica, pg_postmaster_start_time() as started;
\\dt`;

async function openSqlConsole() {
  if ($("#sql-modal")) return;
  S.sql = S.sql || { text: CONSOLE_DEFAULT, db: "app", target: "", out: "", err: false, ms: null };
  const targets = await api("/api/console").catch(() => []);
  const opts = [];
  for (const t of targets) {
    for (const p of t.pods) opts.push({ v: `${t.ns}|${p.name}`, label: `${t.cluster} · ${p.name} (${p.role === "primary" ? "primary, read-write" : "replica, read-only"})`, primary: p.role === "primary" });
  }
  opts.sort((a, b) => (b.primary - a.primary) || a.label.localeCompare(b.label));
  const sel = h("select", { "aria-label": "run on" }, opts.length ? opts.map((o) => h("option", { value: o.v, selected: o.v === S.sql.target }, o.label)) : h("option", { value: "" }, "no cluster is running yet"));
  const db = h("input", { type: "text", value: S.sql.db, size: 8, "aria-label": "database", list: "dbs", style: "background:var(--abyss);color:#fff;border:1px solid var(--slate);border-radius:6px;padding:3px 6px;font:500 12px var(--mono)" });
  const ta = h("textarea", { class: "cmd", spellcheck: "false", rows: 8 }); ta.value = S.sql.text;
  const out = h("pre", { class: "psqlout" }); const meta = h("div", { class: "res-meta" }); const cmdl = h("div", { class: "cmdline" });
  const draw = () => {
    out.style.display = S.sql.out ? "" : "none"; out.textContent = S.sql.out; out.classList.toggle("err", !!S.sql.err);
    meta.textContent = S.sql.ms != null ? `${S.sql.ms} ms` : "";
    const [ns, pod] = (sel.value || "").split("|");
    cmdl.textContent = pod ? `kubectl exec -i -n ${ns} ${pod} -c postgres -- psql -U postgres -d ${db.value}` : "";
  };
  sel.addEventListener("change", () => { S.sql.target = sel.value; draw(); }); db.addEventListener("input", () => { S.sql.db = db.value; draw(); });
  const run = h("button", { class: "mini run" }, "Run");
  const go = async () => {
    const [ns, pod] = (sel.value || "").split("|");
    if (!pod) return toast("Deploy a cluster first (Cluster tab).");
    if (!ta.value.trim() || run.disabled) return;
    run.disabled = true; run.textContent = "Running…"; S.sql.text = ta.value;
    const r = await api("/api/psql", { ns, pod, db: db.value || "app", sql: ta.value }).catch((e) => ({ ok: false, out: String(e) }));
    run.disabled = false; run.textContent = "Run";
    Object.assign(S.sql, { out: r.out, err: !r.ok, ms: r.ms }); draw();
  };
  run.addEventListener("click", go);
  ta.addEventListener("keydown", (e) => { if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); go(); } });
  ta.addEventListener("input", () => { S.sql.text = ta.value; });
  const clear = h("button", { class: "mini", onclick: () => { ta.value = ""; S.sql.text = ""; S.sql.out = ""; draw(); ta.focus(); } }, "Clear");
  const m = openModal("SQL Console", "psql on a live instance · Ctrl+Enter runs · replicas are read-only",
    h("datalist", { id: "dbs" }, h("option", { value: "app" }), h("option", { value: "postgres" })),
    h("div", { class: "sqlbox", id: "sql-modal" },
      h("div", { class: "sqlbar" }, h("span", {}, "SQL"), h("span", { class: "grow" }), h("span", { class: "sel" }, "on", sel), h("span", { class: "sel" }, "db", db), clear, run), ta),
    meta, out, cmdl);
  draw(); ta.focus();
}

/* ─────────────── Bash console: a real bash on a pty, drawn by xterm.js ─────────────── */
const b64enc = (str) => { const u = new TextEncoder().encode(str); let s = ""; for (const c of u) s += String.fromCharCode(c); return btoa(s); };
const b64dec = (b) => Uint8Array.from(atob(b), (c) => c.charCodeAt(0));

function openBashConsole() {
  if ($("#bash-modal")) return;
  const holder = h("div", { class: "termbox", id: "bash-modal" });
  const m = openModal("Bash Console", "interactive bash on this machine · type exit to close", holder);
  m.el.querySelector(".modal").classList.add("termmodal");
  const term = new Terminal({ cursorBlink: true, fontSize: 13, fontFamily: "'JetBrains Mono', ui-monospace, Menlo, monospace", scrollback: 5000,
    theme: { background: "#0a171d", foreground: "#cfe0e6", cursor: "#e7c568" } });
  const fit = new FitAddon.FitAddon(); term.loadAddon(fit); term.open(holder);
  let id = 0, alive = true, off = 0, sendQ = "", sending = false, rz = 0;
  m.pin(true);
  m.onclose = () => { alive = false; ro.disconnect(); if (id) api("/api/term/close", { id }).catch(() => {}); term.dispose(); };
  const closeAll = () => m.close();
  const flush = async () => {                       // keystrokes are batched so typing stays ordered and cheap
    if (sending || !id) return; sending = true;
    while (sendQ) { const d = sendQ; sendQ = ""; await api("/api/term/input", { id, data: b64enc(d) }).catch(() => {}); }
    sending = false;
  };
  term.onData((d) => { sendQ += d; flush(); });
  const doFit = () => { try { fit.fit(); } catch { return; } clearTimeout(rz); rz = setTimeout(() => id && api("/api/term/resize", { id, cols: term.cols, rows: term.rows }).catch(() => {}), 100); };
  const ro = new ResizeObserver(doFit); ro.observe(holder);
  (async () => {
    fit.fit();
    const o = await api("/api/term/open", { cols: term.cols, rows: term.rows }).catch(() => ({}));
    if (!o.id) { term.write("Could not start a shell: the server has no terminal support.\r\nRestart the demo server (app/server.py) and reload this page."); return; }
    id = o.id; flush(); term.focus();
    while (alive) {
      let r;
      try { r = await api(`/api/term/read?id=${id}&from=${off}`); } catch { await new Promise((x) => setTimeout(x, 800)); continue; }
      if (r.error) { term.write("\r\n[session lost]"); break; }
      if (r.data) term.write(b64dec(r.data));
      off = r.next;
      if (r.done) { term.write(`\r\n\x1b[2m[shell exited ${r.rc}]\x1b[0m`); setTimeout(() => alive && closeAll(), 700); break; }
    }
  })();
}

/* ─────────────── tab page ─────────────── */
function tabPage(t) {
  const page = h("div");
  page.append(h("div", { class: "wrap" },
    h("div", { class: "masthead" }, h("div", { class: "bar" }),
      h("div", {}, h("div", { class: "eyebrow" }, t.eyebrow), h("h1", {}, t.title), h("p", { class: "lede", html: t.lede }))),
    h("div", { class: "concepts" }, t.concepts.map((c) => h("div", { class: "concept" }, h("h4", {}, c.h), h("p", { html: c.p })))),
    t.steps.map((s) => stepCard(s)),
    h("div", { class: "docs" }, "Docs: ", t.docs.map(([n, u]) => h("a", { href: u, target: "_blank", rel: "noopener" }, n))),
    h("footer", { class: "foot" }, "©EDB 2026 — ALL RIGHTS RESERVED.")));
  return page;
}

function stepCard(s) {
  const ta = h("textarea", { class: "cmd", spellcheck: "false", rows: Math.min(34, Math.max(2, s.cmd.split("\n").length + 1)), "aria-label": "command" });
  ta.value = s.cmd;
  const result = h("div", { class: "result", "aria-live": "polite" });
  const run = h("button", { class: "mini run" }, "Run");
  const stop = h("button", { class: "mini stop", style: "display:none" }, "Stop");
  const reset = h("button", { class: "mini", title: "restore the original command", onclick: () => { ta.value = s.cmd; syncChips(); } }, "Reset");
  let jobId = 0, card;
  // a missing prerequisite is told by the Run button alone: greyed out, and the reasons on hover
  const gate = (list) => {
    const text = list.map((r) => r.msg.replace(/<[^>]+>/g, "") + (r.step ? ` (step ${r.step})` : "")).join("; ");
    run.classList.toggle("blocked", list.length > 0);
    run.setAttribute("aria-disabled", String(list.length > 0));
    run.title = list.length ? "Can't run yet: " + text : "";
  };

  run.addEventListener("click", async () => {
    if (run.disabled || run.classList.contains("blocked")) return;
    run.disabled = true; stop.style.display = ""; card.classList.add("running");
    result.innerHTML = "";
    const bar = h("div", { class: "outbar" }, h("span", { class: "run" }, "running"), h("span", { class: "grow" }), h("span", { class: "t" }, "0s"));
    const out = h("pre", { class: "out" }, "");
    result.append(bar, out);
    const t0 = performance.now();
    const tick = setInterval(() => { bar.querySelector(".t").textContent = Math.round((performance.now() - t0) / 1000) + "s"; }, 500);
    let r = { rc: 1, text: "" };
    try {
      ({ id: jobId } = await api("/api/run", { cmd: ta.value, step: s.id }));
      let off = 0, text = "";
      for (;;) {
        r = await api(`/api/job?id=${jobId}&from=${off}`);
        if (r.text) {
          const stick = out.scrollTop + out.clientHeight >= out.scrollHeight - 30;
          text += r.text; out.innerHTML = ansi(text); if (stick) out.scrollTop = out.scrollHeight;
        }
        off = r.next;
        if (r.done) break;
        await new Promise((x) => setTimeout(x, 350));
      }
    } catch (e) { out.textContent += "\n[request failed] " + e; r.rc = 1; }
    clearInterval(tick);
    bar.innerHTML = ""; const okk = r.rc === 0;
    bar.append(h("span", { class: okk ? "ok" : "bad" }, okk ? "✔ finished" : `✘ exit ${r.rc}`), h("span", { class: "grow" }), h("span", {}, `${r.secs}s`));
    if (okk) S.ran[s.id] = true;
    run.disabled = false; stop.style.display = "none"; card.classList.remove("running");
    markSteps(); refresh();
  });
  stop.addEventListener("click", () => { if (jobId) api("/api/cancel", { id: jobId }); });

  // choices: a row of buttons that rewrites the VAR=value line at the top of the command, so the audience can pick a size and run
  const chipsBar = s.choices ? h("div", { class: "chips" }, h("span", { class: "chiplabel" }, s.choices.label),
    s.choices.options.map((o) => h("button", { class: "chip", type: "button", "data-v": o, onclick: () => {
      ta.value = ta.value.replace(new RegExp("^" + s.choices.var + "=.*$", "m"), `${s.choices.var}=${o}`); syncChips();
    } }, o))) : null;
  const syncChips = () => {
    if (!chipsBar) return;
    const m = ta.value.match(new RegExp("^" + s.choices.var + "=(\\S*)", "m"));
    chipsBar.querySelectorAll(".chip").forEach((b) => b.classList.toggle("on", !!m && m[1] === b.dataset.v));
  };
  if (chipsBar) { ta.addEventListener("input", syncChips); syncChips(); }

  const body = h("div", { class: "step-body" },
    h("p", { class: "why", html: s.why }),
    chipsBar,
    h("div", { class: "sqlbox" },
      h("div", { class: "sqlbar" }, h("span", {}, "Command"), h("span", { class: "grow" }), reset, stop, run), ta),
    result,
    s.note ? h("p", { class: "note", html: s.note }) : null);

  card = h("div", { class: "step" + (s.danger ? " danger" : ""), "data-id": s.id, "data-derived": s.has_done ? "1" : "0" },
    h("div", { class: "step-head" }, h("span", { class: "num" }, s.id), h("h3", {}, s.title),
      h("span", { class: "state" }, h("i"), h("span", {}, s.has_done ? "to do" : ""))),
    body);
  card.gate = gate;
  return card;
}

boot();
