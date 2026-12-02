/* Live cluster graph: one band per PostgreSQL cluster (services, pods, replication, the writer application and what Dynatune
   made of every instance), redrawn from /api/state every ~1.2 s. Pods are keyed SVG groups that slide and fade, arrows are only
   replaced when they change, so CSS animations never restart. */
const Live = (() => {
  const COAL = "#28495a", SLATE = "#567f8d", MIST = "#a8c2ca", FROST = "#e8f2f5", GOLD = "#e7c568", CORAL = "#e96f4c", GREEN = "#05825f", TEAL = "#1d9a9a", BLUE = "#2f7fd0", WARM = "#fbf3e1", PINK = "#fbeeea", GOLDD = "#b8921f";
  const NS = "http://www.w3.org/2000/svg", W = 760, BAND = 348;
  let root, head, ctrl, ctrlPods, svg, tbl, legend, gStatic, gArrows, gPods;
  const prev = { role: {}, lsn: {}, busy: {}, sig: {}, tune: {}, chg: {} }, pods = {}, podEls = new Map();
  let state = null;

  const svgEl = (tag, attrs = {}) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; };

  /* bytes the way Postgres prints them: 640MB, 2GB, 20MB */
  const MB = 1048576;
  const fmtB = (b) => b == null ? "–" : b >= 1073741824 ? +(b / 1073741824).toFixed(2) + " GB" : b >= MB ? +(b / MB).toFixed(1) + " MB" : Math.round(b / 1024) + " kB";
  const fmtMem = (mb) => mb == null ? "–" : mb >= 1024 ? +(mb / 1024).toFixed(1) + " GiB" : mb + " MiB";
  const fmtUp = (s) => s == null ? "" : s < 90 ? s + "s" : s < 5400 ? Math.round(s / 60) + "m" : Math.round(s / 3600) + "h";

  function mount(el) {
    root = el;
    head = h("div", { class: "lhead" }, h("span", { class: "dot" }), h("span", {}, "Live cluster graph"), h("span", { class: "grow" }),
      h("button", { type: "button", id: "live-full", onclick: toggleFull }, "Expand"));
    ctrlPods = h("div", { style: "display:contents" });
    ctrl = h("div", { class: "ctrl" }, h("span", { class: "nl" }, "Platform"), ctrlPods);
    svg = svgEl("svg", { viewBox: `0 0 ${W} ${BAND}`, class: "graph", role: "img", "aria-label": "Live graph of the PostgreSQL cluster and its Dynatune settings" });
    const d = svgEl("defs");
    d.innerHTML = [COAL, SLATE, GOLD, CORAL, GREEN, TEAL, BLUE, GOLDD].map((c) => `<marker id="ah-${c.slice(1)}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="${c}"/></marker>`).join("");
    svg.append(d);
    gStatic = svgEl("g"); gArrows = svgEl("g"); gPods = svgEl("g");
    svg.append(gStatic, gArrows, gPods);
    tbl = h("div", { class: "tunewrap" });
    legend = h("div", { class: "legendrow", html:
      `<span><i style="border-color:${BLUE}"></i>replication</span><span><i style="border-color:${GREEN}"></i>application writes</span>` +
      `<span><i style="border-color:${GOLDD}"></i>restart pending</span><span><i style="border-color:${CORAL}"></i>pinned by hand</span>` });
    root.append(head, h("div", { class: "lbody" }, ctrl, svg, h("div", { class: "lsec" }, "What Dynatune made of each instance"), tbl, legend));
  }

  function toggleFull() {
    const full = root.classList.toggle("full");
    document.body.classList.toggle("live-full", full);
    $("#live-full").textContent = full ? "Close" : "Expand";
  }

  /* ── building blocks ── */
  const arrow = (d, color, flow, w = 1.8, dash) =>
    `<path d="${d}" fill="none" stroke="${color}" stroke-width="${w}" ${flow ? 'class="gflow"' : dash ? `stroke-dasharray="${dash}"` : ""} marker-end="url(#ah-${color.slice(1)})"/>`;
  const pill = (x, y, w, label, active, color = COAL) =>
    `<rect x="${x}" y="${y}" width="${w}" height="24" rx="12" fill="${active ? "#fff" : FROST}" stroke="${active ? color : MIST}" stroke-width="1.4"/>` +
    `<text x="${x + w / 2}" y="${y + 16}" text-anchor="middle" font-size="11" font-weight="500" fill="${active ? color : SLATE}">${esc(label)}</text>`;

  function podStyle(p) {
    if (p.kind === "job") return { fill: WARM, stroke: GOLD, tx: COAL, dash: "5 4", tag: "JOB · " + (p.job || "").toUpperCase() };
    if (p.deleting) return { fill: PINK, stroke: CORAL, tx: COAL, dash: "4 3", tag: "RESTARTING", op: 0.7 };
    if (!p.ready) return { fill: WARM, stroke: GOLD, tx: COAL, dash: "5 4", tag: p.status === "Pending" ? "PENDING" : "STARTING", blink: true };
    if (p.role === "primary") return { fill: COAL, stroke: COAL, tx: "#fff", tag: "PRIMARY", sub: "#cfe0e6" };
    return { fill: FROST, stroke: MIST, tx: COAL, tag: "REPLICA" };
  }

  function podHtml(p, c, w, ht) {
    const s = podStyle(p), sub = s.sub || SLATE, t = p.tune, lines = [];
    if (p.kind === "job") lines.push(p.phase === "Succeeded" ? "completed" : p.status || p.phase);
    else {
      lines.push(`EPAS ${p.image.split("-")[0]} · ${p.memLimit ? fmtMem(p.memMb) + " RAM" : "no limit"}`);
      if (p.ready && t) {
        const pin = (n) => (t.pinned || []).includes(n);
        lines.push(`${t.dt ? "dynatune " + t.dt + "% " + t.prof : "dynatune off"}`);
        lines.push(`shared_buffers ${fmtB(t.sb)}${pin("shared_buffers") ? " ◆" : ""}`);
        lines.push(`work_mem ${fmtB(t.wm)}${pin("work_mem") ? " ◆" : ""}`);
        const r = c && p.role === "replica" ? (c.repl || []).find((x) => x.app === p.name) : null;
        if (r) lines.push(`${r.sync || "async"} · lag ${r.lag >= 1048576 ? (r.lag / 1048576).toFixed(1) + " MiB" : r.lag >= 1024 ? Math.round(r.lag / 1024) + " KiB" : r.lag > 0 ? (r.lag | 0) + " B" : r.rlag ? r.rlag + " ms" : "0 B"}`);
        else if (p.role === "primary" && c && c.wal) lines.push(`LSN ${c.wal}`);
      } else if (!p.ready) lines.push(p.deleting ? "shutting down" : p.status || "starting");
      else lines.push("…");
    }
    const pend = p.tune && p.tune.pending && p.tune.pending.length;
    const dot = p.ready ? GREEN : p.deleting ? CORAL : GOLD;
    const node = (p.node || "").replace("dynatune-demo-", "") || "unscheduled";
    const title = p.kind === "job" ? p.name.replace(/-[a-z0-9]{5}$/, "") : p.name;
    return `<rect class="bg" width="${w}" height="${ht}" rx="9" fill="${s.fill}" stroke="${pend ? GOLDD : s.stroke}" stroke-width="${pend ? 2.4 : 1.6}" ${s.dash || pend ? `stroke-dasharray="${s.dash || "6 3"}"` : ""} ${s.op ? `opacity="${s.op}"` : ""}/>
      <circle cx="14" cy="16" r="5" fill="${dot}" class="${s.blink ? "blink" : ""}"/>
      <text x="26" y="20" font-size="${title.length > 16 ? 10.5 : 13}" font-weight="700" fill="${s.tx}">${esc(title)}</text>
      <text x="12" y="40" font-size="10" font-weight="700" letter-spacing=".1em" fill="${s.tx === "#fff" ? GOLD : s.stroke === CORAL ? CORAL : SLATE}">${esc(s.tag)}${pend ? " · RESTART PENDING" : ""}</text>
      ${lines.map((l, i) => `<text x="12" y="${58 + i * 15}" font-size="11" ${i === 1 && p.tune ? 'font-weight="700"' : ""} fill="${sub}">${esc(l)}</text>`).join("")}
      <text x="${w - 10}" y="${ht - 8}" text-anchor="end" font-size="9.5" fill="${sub}">${esc(node)}</text>
      <g transform="translate(12,${ht - 18})"><rect width="11" height="8" rx="2" fill="none" stroke="${sub}" stroke-width="1.1"/><text x="16" y="7.5" font-size="9.5" fill="${sub}">${p.kind === "job" ? "helper job" : "PVC data + WAL"}</text></g>`;
  }

  function showJob(p, st) {
    if (["Pending", "Running"].includes(p.phase)) return true;
    const mine = st.pods.filter((q) => q.kind === "job" && q.cluster === p.cluster && q.job === p.job);
    const newest = mine.reduce((a, b) => (a.created > b.created ? a : b));
    return newest === p && Date.now() - new Date(p.created) < 120000;
  }

  /* the Dynatune card: the machine, the two dials, and four parameters as bars against the community default */
  const BARS = [["shared_buffers", "sb", 128 * MB, 8192 * MB, "128 MB"], ["work_mem", "wm", 4 * MB, 64 * MB, "4 MB"],
                ["maintenance_work_mem", "mwm", 64 * MB, 1024 * MB, "64 MB"], ["effective_cache_size", "ecs", 4096 * MB, 65536 * MB, "4 GB"]];
  function dynaCard(c, members, x, y, w) {
    const prim = members.find((p) => p.role === "primary" && p.ready && p.tune) || members.find((p) => p.ready && p.tune);
    const t = prim && prim.tune, pend = members.some((p) => p.tune && p.tune.pending && p.tune.pending.length);
    const mem = prim ? prim.memMb : c.specMemMb, h0 = 252;
    let o = `<rect x="${x}" y="${y}" width="${w}" height="${h0}" rx="10" fill="${pend ? WARM : "#fff"}" stroke="${pend ? GOLDD : COAL}" stroke-width="1.6" ${pend ? 'stroke-dasharray="6 3"' : ""}/>
      <text x="${x + 12}" y="${y + 20}" font-size="10" font-weight="700" letter-spacing=".12em" fill="${SLATE}">DYNATUNE</text>
      <text x="${x + w - 12}" y="${y + 20}" text-anchor="end" font-size="10" font-weight="700" fill="${pend ? GOLDD : t && t.dt ? GREEN : SLATE}">${pend ? "RESTART PENDING" : t ? (t.dt ? "ACTIVE" : "OFF") : ""}</text>
      <text x="${x + 12}" y="${y + 44}" font-size="11" fill="${SLATE}">machine (pod limit)</text><text x="${x + w - 12}" y="${y + 44}" text-anchor="end" font-size="13" font-weight="700" fill="${COAL}">${esc(fmtMem(mem))}</text>
      <text x="${x + 12}" y="${y + 62}" font-size="11" fill="${SLATE}">edb_dynatune</text><text x="${x + w - 12}" y="${y + 62}" text-anchor="end" font-size="13" font-weight="700" fill="${COAL}">${t ? t.dt + " %" : "–"}</text>
      <text x="${x + 12}" y="${y + 80}" font-size="11" fill="${SLATE}">profile</text><text x="${x + w - 12}" y="${y + 80}" text-anchor="end" font-size="13" font-weight="700" fill="${COAL}">${t ? esc(t.prof) : "–"}</text>
      <line x1="${x + 12}" y1="${y + 92}" x2="${x + w - 12}" y2="${y + 92}" stroke="${MIST}" stroke-width="1"/>`;
    BARS.forEach(([name, key, def, max, defLabel], i) => {
      const yy = y + 112 + i * 34, bw = w - 24, v = t ? t[key] : null;
      const frac = (n) => Math.min(1, Math.sqrt(n / max));
      const pin = t && (t.pinned || []).includes(name);
      o += `<text x="${x + 12}" y="${yy}" font-size="10.5" fill="${SLATE}">${name.replace("maintenance_work_mem", "maint_work_mem").replace("effective_cache_size", "eff_cache_size")}${pin ? " ◆ pinned" : ""}</text>
        <text x="${x + w - 12}" y="${yy}" text-anchor="end" font-size="11.5" font-weight="700" fill="${pin ? CORAL : COAL}">${fmtB(v)}</text>
        <rect x="${x + 12}" y="${yy + 6}" width="${bw}" height="7" rx="3.5" fill="${FROST}"/>
        ${v != null ? `<rect x="${x + 12}" y="${yy + 6}" width="${Math.max(3, bw * frac(v))}" height="7" rx="3.5" fill="${pin ? CORAL : v > def ? BLUE : SLATE}" style="transition: width .6s ease"/>` : ""}
        <line x1="${x + 12 + bw * frac(def)}" y1="${yy + 3}" x2="${x + 12 + bw * frac(def)}" y2="${yy + 16}" stroke="${COAL}" stroke-width="1.6"><title>community default ${defLabel}</title></line>`;
    });
    o += `<text x="${x + 12}" y="${y + h0 - 8}" font-size="9" fill="${SLATE}">| = community default</text>`;
    return o;
  }

  /* ── one cluster band ── */
  function drawCluster(c, ci, st, S, A, wanted) {
    const y0 = ci * BAND + 8;
    const members = st.pods.filter((p) => p.cluster === c.name && p.ns === c.ns && (p.kind === "pg" || p.kind === "job") && (p.kind !== "job" || showJob(p, st)));
    members.sort((a, b) => (a.kind === "job") - (b.kind === "job") || a.name.localeCompare(b.name));
    const items = members.slice(0, 6);
    const n = Math.max(items.length, 1), cx0 = 10, cw = 540, gap = 10, ph = 152, py = y0 + 92;
    const pw = Math.min(170, (cw - 24 - (n - 1) * gap) / n);
    const sx = cx0 + 12 + (cw - 24 - (n * pw + (n - 1) * gap)) / 2;
    const cxOf = (i) => sx + i * (pw + gap) + pw / 2, yb = py + ph;
    const healthy = /healthy/i.test(c.phase);
    const col = healthy ? GREEN : /fail|error/i.test(c.phase + c.reason) ? CORAL : GOLDD;
    S.push(`<rect x="${cx0}" y="${y0 + 44}" width="${cw}" height="${ph + 100}" rx="12" fill="none" stroke="${MIST}" stroke-dasharray="6 5"/>
      <text x="${cx0 + 14}" y="${y0 + 63}" font-size="10" font-weight="700" letter-spacing=".12em" fill="${SLATE}">CLUSTER ${esc(c.name.toUpperCase())}</text>
      <text x="${cx0 + cw - 14}" y="${y0 + 63}" text-anchor="end" font-size="11" font-weight="500" fill="${col}">${esc(c.phase || "creating…")}${c.target && c.primary && c.target !== c.primary ? ` · switching to ${esc(c.target)}` : ""}</text>`);
    // services
    const real = members.filter((p) => p.kind === "pg"), idx = {};
    items.forEach((p, i) => { idx[p.name] = i; });
    const prim = real.find((p) => p.role === "primary" && p.ready && !p.deleting);
    const reps = real.filter((p) => p.role === "replica" && p.ready && !p.deleting);
    const SVC_X = 150, SVC_W = 116, SVC_GAP = 130, rwC = SVC_X + SVC_W / 2, roC = SVC_X + SVC_GAP + SVC_W / 2;
    [["rw", prim], ["ro", reps.length], ["r", prim || reps.length]].forEach(([s, active], i) => S.push(pill(SVC_X + i * SVC_GAP, y0 + 4, SVC_W, `${c.name}-${s}`, !!active)));
    if (prim && idx[prim.name] != null) A.push(arrow(`M${rwC} ${y0 + 28} L${cxOf(idx[prim.name])} ${py - 1}`, COAL, false, 1.8));
    reps.forEach((r) => { if (idx[r.name] != null) A.push(arrow(`M${roC} ${y0 + 28} L${cxOf(idx[r.name])} ${py - 1}`, SLATE, false, 1.3)); });
    // the writer application, in front of -rw
    const app = st.pods.find((p) => p.kind === "app" && p.ready);
    if (app) {
      S.push(pill(10, y0 + 4, 120, "app-writer", true, GREEN));
      A.push(arrow(`M130 ${y0 + 16} L${SVC_X - 2} ${y0 + 16}`, GREEN, true, 1.8));
    }
    // replication curves
    if (prim && idx[prim.name] != null) {
      const px = cxOf(idx[prim.name]);
      real.filter((p) => p.role === "replica").forEach((r, k) => {
        if (idx[r.name] == null) return;
        const rx = cxOf(idx[r.name]), flow = r.ready && !r.deleting, info = (c.repl || []).find((x) => x.app === r.name);
        const sync = info && info.sync && info.sync !== "async", dep = 20 + 12 * k;
        A.push(arrow(`M${px + (rx > px ? 14 : -14)} ${yb} Q${(px + rx) / 2} ${yb + dep * 1.8} ${rx + (rx > px ? -8 : 8)} ${yb + 2}`, flow ? (info && info.lag > 1048576 ? GOLDD : BLUE) : CORAL, flow, sync ? 2.8 : 1.8, flow ? null : "3 3"));
      });
    }
    S.push(dynaCard(c, real, 566, y0 + 4, 186));
    // pods
    items.forEach((p, i) => {
      const id = `p-${c.name}-${p.name}`; wanted.add(id);
      const x = sx + i * (pw + gap);
      let g = pods[id];
      if (!g) {
        g = svgEl("g", { class: "gpod" }); g.style.opacity = 0; g.style.transform = `translate(${x}px,${py}px)`;
        gPods.append(g); pods[id] = g; requestAnimationFrame(() => requestAnimationFrame(() => (g.style.opacity = 1)));
      }
      g.style.transform = `translate(${x}px,${py}px)`;
      const k = c.ns + "/" + p.name;
      if (p.kind === "pg") {
        if (prev.role[k] && prev.role[k] !== p.role && p.role === "primary") { g.classList.add("promoted"); setTimeout(() => g.classList.remove("promoted"), 1900); }
        prev.role[k] = p.role;
      }
      g.classList.toggle("busy", !!prev.busy[k] && Date.now() - prev.busy[k] < 2500);
      const html = podHtml(p, c, pw, ph);
      if (g.dataset.h !== html) { g.innerHTML = html; g.dataset.h = html; }
    });
    const bits = [`${c.ready}/${c.instances} ready`];
    if (c.ver) bits.push("EPAS " + c.ver);
    if (c.rows != null) bits.push(fmtN(c.rows) + " rows");
    if (c.specMem) bits.push("spec limit " + c.specMem);
    S.push(`<text x="${cx0 + 14}" y="${y0 + 44 + ph + 92}" font-size="10.5" fill="${SLATE}">${esc(bits.join(" · "))}</text>`);
  }

  function updatePlatformPod(e, p) {
    e.className = "pod operator" + (p.ready ? "" : " notready");
    const nm = p.name.replace(/-[a-z0-9]{8,10}-[a-z0-9]{5}$/, "");
    e.innerHTML = `<div class="pn" title="${esc(p.name)}"><span class="dotw"></span><span class="nm">${esc(nm)}</span></div>`;
  }

  /* the per-instance table; a value that changed since the last look is highlighted for a few seconds */
  function drawTable(st) {
    const rows = st.pods.filter((p) => p.kind === "pg").sort((a, b) => a.name.localeCompare(b.name));
    if (!rows.length) return `<span class="lempty" style="padding:0">no instance yet</span>`;
    const cell = (key, v, txt, pin) => {
      const was = prev.tune[key];
      if (was !== undefined && was !== v && v != null) prev.chg[key] = Date.now();
      if (v != null) prev.tune[key] = v;
      return `<td class="${Date.now() - (prev.chg[key] || 0) < 5000 ? "chg " : ""}${pin ? "pin" : ""}">${txt}${pin ? " ◆" : ""}</td>`;
    };
    const body = rows.map((p) => {
      const t = p.tune, pin = (n) => !!(t && (t.pinned || []).includes(n)), k = p.name;
      const up = !p.ready || p.deleting || !t;
      return `<tr class="${p.role === "primary" ? "pri" : ""}${up ? " down" : ""}"><td class="bn">${esc(p.name.replace(/^.*-(\d+)$/, "$&"))}</td><td>${p.deleting ? "stopping" : !p.ready ? "starting" : p.role}</td>` +
        cell(k + "m", p.memMb, esc(fmtMem(p.memMb))) +
        (t ? cell(k + "d", t.dt, t.dt ? t.dt + "% " + esc(t.prof) : "off") + cell(k + "s", t.sb, fmtB(t.sb), pin("shared_buffers")) + cell(k + "w", t.wm, fmtB(t.wm), pin("work_mem")) +
             cell(k + "x", t.mwm, fmtB(t.mwm), pin("maintenance_work_mem")) + cell(k + "e", t.ecs, fmtB(t.ecs), pin("effective_cache_size")) + `<td>${fmtUp(t.up)}</td>`
           : `<td colspan="6" class="dim">${p.deleting ? "shutting down…" : "waiting for Postgres…"}</td>`) + `</tr>`;
    }).join("");
    return `<table class="tunetbl"><thead><tr><th>Instance</th><th>Role</th><th>RAM</th><th>Dynatune</th><th>shared_buffers</th><th>work_mem</th><th>maint_wm</th><th>eff_cache</th><th>up</th></tr></thead><tbody>${body}</tbody></table>`;
  }

  /* ── main update ── */
  function update(st) {
    if (!root) return;
    state = st;
    head.classList.toggle("off", !st.connected);
    if (!st.connected) { gStatic.innerHTML = `<text x="${W / 2}" y="60" text-anchor="middle" font-size="14" fill="${SLATE}">The kind cluster is not reachable. Run ./00-provision.sh, then reload.</text>`; gArrows.innerHTML = ""; prev.sig = {}; return; }

    // platform strip
    const plat = st.pods.filter((p) => p.kind === "operator");
    const seen = new Set();
    plat.forEach((p) => {
      seen.add(p.name); let e = podEls.get(p.name);
      if (!e) { e = h("div"); podEls.set(p.name, e); ctrlPods.append(e); }
      updatePlatformPod(e, p);
    });
    for (const [k, e] of podEls) if (!seen.has(k)) { podEls.delete(k); e.remove(); }
    ctrl.style.display = plat.length ? "" : "none";

    // graph
    const cl = st.clusters.slice().sort((a, b) => a.name.localeCompare(b.name));
    const S = [], A = [], wanted = new Set();
    for (const c of cl) {
      const k = c.ns + "/" + c.name;
      if (prev.lsn[k] !== undefined && lsnNum(c.wal) > lsnNum(prev.lsn[k]) && c.primary) prev.busy[c.ns + "/" + c.primary] = Date.now();
      prev.lsn[k] = c.wal;
    }
    svg.setAttribute("viewBox", `0 0 ${W} ${Math.max(1, cl.length) * BAND}`);
    if (!cl.length) S.push(`<text x="${W / 2}" y="90" text-anchor="middle" font-size="14" fill="${SLATE}">${st.ops.operator ? "No PostgreSQL cluster yet. Deploy one in the Cluster tab." : "Install the EDB operator to begin."}</text>`);
    cl.forEach((c, i) => drawCluster(c, i, st, S, A, wanted));
    for (const id in pods) if (!wanted.has(id)) { const g = pods[id]; delete pods[id]; g.style.opacity = 0; setTimeout(() => g.remove(), 600); }
    const sset = (el, key, html) => { if (prev.sig[key] !== html) { prev.sig[key] = html; el.innerHTML = html; } };
    sset(gStatic, "s", S.join("")); sset(gArrows, "a", A.join(""));
    const t = drawTable(st);
    if (prev.sig.t !== t) { prev.sig.t = t; tbl.innerHTML = t; }
  }

  return { mount, update, toggleFull };
})();
