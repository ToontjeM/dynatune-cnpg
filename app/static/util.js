/* Small shared helpers. Plain JS, no build step. */
const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
}
const api = async (path, body) => {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json", "X-Demo": "1" }, body: JSON.stringify(body) } : {});
  return r.json();
};
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 3200);
}
const fmtKB = (kb) => kb == null ? "–" : kb >= 1048576 ? (kb / 1048576).toFixed(1) + " GiB" : kb >= 1024 ? (kb / 1024).toFixed(1) + " MiB" : kb + " KiB";
const fmtN = (n) => n == null ? "–" : Number(n).toLocaleString("en-US");
const lsnNum = (s) => { if (!s) return 0; const [a, b] = s.split("/"); return parseInt(a, 16) * 4294967296 + parseInt(b, 16); };
const shortTime = (iso) => { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleString("en-GB", { hour12: false, month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }); };

/* ANSI SGR colours -> spans (kubectl and friends); everything is escaped first */
function ansi(text) {
  let html = "", open = false;
  esc(text).split(/\x1b\[([0-9;]*)m/).forEach((s, i) => {
    if (i % 2 === 0) { html += s; return; }          // even: text; odd: the SGR codes in front of the next text
    if (open) { html += "</span>"; open = false; }
    const cls = s.split(";").filter((c) => c && c !== "0").map((c) => (c === "1" ? "a1" : "c" + c)).join(" ");
    if (cls) { html += `<span class="${cls}">`; open = true; }
  });
  return html + (open ? "</span>" : "");
}
