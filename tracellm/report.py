"""The HTML report: one self-contained file, no internet needed. Owner: Danial.

All records and hashes are embedded as JSON and drawn by the page's own script, so the
report opens on an offline forensic workstation and shows every recovered byte (nothing is
truncated). Tabs: Overview, Chats, Documents, Timeline, Integrity.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

TOOL_VERSION = "0.1.0"


def _json_default(o):
    return o.hex() if isinstance(o, (bytes, bytearray)) else str(o)


def _record(n, r):
    return {
        "n": n,
        "ts": r.timestamp.isoformat() if r.timestamp else None,
        "app": r.app, "type": r.type, "status": r.status,
        "content": r.content or "",
        "source": r.source_file, "sha256": r.sha256,
        "details": r.details or {},
    }


def render(records, hash_before, hash_after, path, meta=None):
    meta = dict(meta or {})
    meta.setdefault("generated", datetime.now(timezone.utc).isoformat())
    meta.setdefault("tool", f"TraceLLM {TOOL_VERSION}")
    files = sorted(set(hash_before) | set(hash_after))
    data = {
        "meta": meta,
        "integrity": [{"path": f, "before": hash_before.get(f), "after": hash_after.get(f)}
                      for f in files],
        "records": [_record(n, r) for n, r in enumerate(records)],
    }
    # "</" would end the <script> block early; "<\/" is the same JSON string
    blob = json.dumps(data, default=_json_default, ensure_ascii=False).replace("</", "<\\/")
    Path(path).write_text(TEMPLATE.replace("/*__DATA__*/", blob), encoding="utf-8")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TraceLLM Report</title>
<style>
:root {
  --bg:#f5f6f8; --surface:#fff; --surface2:#f0f2f5; --border:#dde1e6; --text:#16191d;
  --muted:#5b6573; --accent:#1f56d1; --accent-bg:#e8eefc;
  --live:#17703f; --live-bg:#e3f3e9; --hidden:#8a5600; --hidden-bg:#fcefd4;
  --del:#b3261e; --del-bg:#fce6e4; --part:#6b3fc4; --part-bg:#efe8fb;
  --user:#e8eefc; --bot:#f0f2f5; --shadow:0 1px 2px rgba(16,24,40,.06);
}
:root[data-theme="dark"] {
  --bg:#0f1216; --surface:#171b21; --surface2:#1f242c; --border:#2c333d; --text:#e7eaee;
  --muted:#9aa4b1; --accent:#7aa2ff; --accent-bg:#1c2a4a;
  --live:#5fd394; --live-bg:#14321f; --hidden:#f2c25b; --hidden-bg:#3a2d10;
  --del:#ff8a80; --del-bg:#3d1a18; --part:#c3a6ff; --part-bg:#2c2145;
  --user:#1c2a4a; --bot:#1f242c; --shadow:none;
}
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text);
  font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }
code, .mono { font-family:ui-monospace,"Cascadia Mono",Consolas,monospace; font-size:12.5px; }
header { background:var(--surface); border-bottom:1px solid var(--border); }
.wrap { max-width:1280px; margin:0 auto; padding:0 20px; }
.top { display:flex; align-items:center; gap:16px; padding:14px 0 10px; flex-wrap:wrap; }
.brand { font-size:18px; font-weight:700; letter-spacing:-.01em; }
.brand small { font-weight:500; color:var(--muted); font-size:13px; margin-left:6px; }
.top .meta { color:var(--muted); font-size:12.5px; }
.spacer { flex:1; }
button { font:inherit; color:inherit; }
.btn { border:1px solid var(--border); background:var(--surface); border-radius:8px;
  padding:5px 10px; cursor:pointer; }
.btn:hover { background:var(--surface2); }
nav.tabs { display:flex; gap:2px; overflow-x:auto; }
nav.tabs button { background:none; border:0; border-bottom:2px solid transparent; padding:10px 14px;
  cursor:pointer; color:var(--muted); font-weight:600; white-space:nowrap; }
nav.tabs button[aria-selected="true"] { color:var(--accent); border-bottom-color:var(--accent); }
nav.tabs .n { font-weight:500; font-size:12px; margin-left:4px; color:var(--muted); }
main { padding:20px 0 60px; }
section.panel { display:none; } section.panel.on { display:block; }
h2 { font-size:17px; margin:0 0 12px; } h3 { font-size:14px; margin:0 0 8px; }
.muted { color:var(--muted); }
.card { background:var(--surface); border:1px solid var(--border); border-radius:10px;
  box-shadow:var(--shadow); }
.pad { padding:16px; }
.grid { display:grid; gap:12px; }
.stats { grid-template-columns:repeat(auto-fill,minmax(180px,1fr)); margin-bottom:16px; }
.stat { padding:14px 16px; }
.stat .v { font-size:26px; font-weight:700; line-height:1.1; }
.stat .l { color:var(--muted); font-size:12.5px; margin-top:4px; }
.stat.del .v { color:var(--del); } .stat.hid .v { color:var(--hidden); } .stat.ok .v { color:var(--live); }
.two { grid-template-columns:1fr 1fr; } @media (max-width:860px){ .two{grid-template-columns:1fr;} }
.badge { display:inline-flex; align-items:center; gap:4px; border-radius:999px; padding:1px 8px;
  font-size:11.5px; font-weight:600; white-space:nowrap; vertical-align:middle; }
.b-live { color:var(--live); background:var(--live-bg); }
.b-hidden { color:var(--hidden); background:var(--hidden-bg); }
.b-deleted_recovered { color:var(--del); background:var(--del-bg); }
.b-partial { color:var(--part); background:var(--part-bg); }
.b-plain { color:var(--muted); background:var(--surface2); }
.pills { display:flex; gap:6px; margin-bottom:14px; flex-wrap:wrap; }
.pill { border:1px solid var(--border); background:var(--surface); border-radius:999px; padding:5px 12px;
  cursor:pointer; font-weight:600; }
.pill[aria-pressed="true"] { background:var(--accent-bg); color:var(--accent); border-color:transparent; }
.pill .n { font-weight:500; color:var(--muted); margin-left:4px; }
time b { font-weight:600; } time .local { color:var(--muted); margin-left:6px; font-size:12px; }
.unk { color:var(--del); font-style:italic; }
/* chats */
.chatlayout { display:grid; grid-template-columns:320px 1fr; gap:14px; align-items:start; }
@media (max-width:860px){ .chatlayout{ grid-template-columns:1fr; } }
.convlist { max-height:calc(100vh - 210px); overflow-y:auto; position:sticky; top:10px; }
.conv { display:block; width:100%; text-align:left; background:none; border:0;
  border-bottom:1px solid var(--border); padding:11px 14px; cursor:pointer; }
.conv:hover { background:var(--surface2); }
.conv[aria-current="true"] { background:var(--accent-bg); box-shadow:inset 3px 0 var(--accent); }
.conv .t { font-weight:600; } .conv .p { color:var(--muted); font-size:12.5px; margin:2px 0 4px;
  overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.conv .r { font-size:12px; color:var(--muted); display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
.convhead { padding:14px 18px; border-bottom:1px solid var(--border); }
.msgs { padding:18px; display:flex; flex-direction:column; gap:16px; }
.msg { max-width:82%; } .msg.user { align-self:flex-end; } .msg.bot { align-self:flex-start; }
.msg .h { display:flex; gap:8px; align-items:center; flex-wrap:wrap; font-size:12.5px; margin-bottom:4px; }
.msg.user .h { justify-content:flex-end; }
.msg .who { font-weight:700; }
.bubble { border-radius:12px; padding:10px 14px; white-space:pre-wrap; word-break:break-word; border:1px solid transparent; }
.msg.user .bubble { background:var(--user); } .msg.bot .bubble { background:var(--bot); }
.msg.deleted_recovered .bubble { border:1px dashed var(--del); }
.msg.hidden .bubble { border:1px dashed var(--hidden); }
.prov { font-size:12px; color:var(--muted); margin-top:4px; }
.msg.user .prov { text-align:right; }
.srcs { margin-top:6px; display:flex; gap:6px; flex-wrap:wrap; }
.src { font-size:12px; border:1px solid var(--border); border-radius:8px; padding:3px 8px; background:var(--surface);
  cursor:pointer; }
.src:hover { border-color:var(--accent); }
.callout { border-radius:10px; padding:12px 14px; margin:0 0 14px; border:1px solid; }
.callout.del { background:var(--del-bg); border-color:transparent; }
.callout.ok { background:var(--live-bg); border-color:transparent; }
.callout.warn { background:var(--hidden-bg); border-color:transparent; }
.callout b { display:block; margin-bottom:2px; }
/* documents */
.doc { margin-bottom:14px; } .doc > .hd { padding:14px 16px; border-bottom:1px solid var(--border);
  display:flex; gap:10px; align-items:center; flex-wrap:wrap; }
.doc .title { font-weight:700; font-size:15px; }
.item { padding:12px 16px; border-bottom:1px solid var(--border); }
.item:last-child { border-bottom:0; }
.item .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
.facts { display:grid; grid-template-columns:max-content 1fr; gap:2px 14px; font-size:12.5px; margin-top:6px; }
.facts dt { color:var(--muted); } .facts dd { margin:0; }
pre.text { white-space:pre-wrap; word-break:break-word; background:var(--surface2); border-radius:8px;
  padding:10px 12px; margin:8px 0 0; font:13px/1.5 ui-monospace,"Cascadia Mono",Consolas,monospace; }
details > summary { cursor:pointer; color:var(--accent); font-size:12.5px; margin-top:6px; }
.flash { animation:flash 1.6s ease-out; }
@keyframes flash { 0%{ box-shadow:0 0 0 3px var(--accent); } 100%{ box-shadow:0 0 0 0 transparent; } }
/* tables */
.filters { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px; }
input[type=search], select { font:inherit; color:inherit; background:var(--surface); border:1px solid var(--border);
  border-radius:8px; padding:6px 10px; }
input[type=search] { min-width:240px; flex:1; }
.tbl { width:100%; border-collapse:collapse; }
.tbl th, .tbl td { text-align:left; padding:8px 12px; border-bottom:1px solid var(--border); vertical-align:top; }
.tbl th { position:sticky; top:0; background:var(--surface2); font-size:12px; color:var(--muted);
  text-transform:uppercase; letter-spacing:.04em; }
.tbl tr.click { cursor:pointer; } .tbl tr.click:hover td { background:var(--surface2); }
.tbl td.c { word-break:break-word; } .tbl td.t { white-space:nowrap; }
.tblwrap { overflow-x:auto; }
.hash { font-family:ui-monospace,Consolas,monospace; font-size:11.5px; word-break:break-all; }
.verdict { display:flex; gap:14px; align-items:center; }
.verdict .ic { font-size:30px; line-height:1; }
.steps { display:grid; grid-template-columns:repeat(3,1fr); gap:10px; margin:14px 0 0; }
@media (max-width:760px){ .steps{ grid-template-columns:1fr; } }
.step { background:var(--surface2); border-radius:8px; padding:10px 12px; font-size:13px; }
.step b { display:block; }
ul.plain { margin:0; padding-left:18px; } ul.plain li { margin:3px 0; }
a.jump { color:var(--accent); cursor:pointer; text-decoration:none; } a.jump:hover { text-decoration:underline; }
.empty { padding:30px; text-align:center; color:var(--muted); }
@media print { nav.tabs, .pills, .filters, #theme { display:none; } section.panel { display:block; page-break-after:always; }
  .convlist { max-height:none; position:static; } }
</style></head>
<body>
<header><div class="wrap">
  <div class="top">
    <div class="brand">TraceLLM <small>Forensic report</small></div>
    <div class="meta" id="hdrmeta"></div>
    <div class="spacer"></div>
    <span id="hdrint"></span>
    <button class="btn" id="theme" title="Switch light / dark">◐ Theme</button>
  </div>
  <nav class="tabs" role="tablist" id="tabs"></nav>
</div></header>
<main><div class="wrap">
  <section class="panel" id="p-overview"></section>
  <section class="panel" id="p-chats"></section>
  <section class="panel" id="p-docs"></section>
  <section class="panel" id="p-timeline"></section>
  <section class="panel" id="p-integrity"></section>
</div></main>
<script type="application/json" id="data">/*__DATA__*/</script>
<script>
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const R = D.records;
const APP = { anythingllm: "AnythingLLM", openwebui: "Open WebUI", ollama: "Ollama" };
const ALL_APPS = ["anythingllm", "openwebui", "ollama"];
const STATUS = {
  live: ["Live", "Still visible in the app"],
  hidden: ["Hidden by app", "Still in the database, but the app no longer shows it (e.g. /reset)"],
  deleted_recovered: ["Deleted · recovered", "The user deleted this; TraceLLM recovered it"],
};
const EVENT = {
  workspace_created: "Workspace created", document_uploaded: "Document uploaded to library",
  workspace_documents_added: "Document embedded into workspace",
  workspace_documents_removed: "Document removed from workspace",
  workspace_thread_created: "Chat thread created", sent_chat: "Chat message sent",
  workspace_vectors_reset: "Workspace vectors reset", workspace_deleted: "Workspace deleted",
  update_llm_provider: "LLM provider changed", update_embedding_engine: "Embedding engine changed",
  update_vector_db: "Vector database changed",
};

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const pad = n => String(n).padStart(2, "0");
function utc(iso) {
  const d = new Date(iso);
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())} UTC`;
}
function local(iso) {
  return new Date(iso).toLocaleString(undefined, { day: "2-digit", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZoneName: "short" });
}
const when = (iso, unknown = "Time unknown") => iso
  ? `<time datetime="${esc(iso)}"><b>${esc(utc(iso))}</b><span class="local">${esc(local(iso))}</span></time>`
  : `<span class="unk">${esc(unknown)}</span>`;
const byTime = (a, b) => (a.ts ? Date.parse(a.ts) : Infinity) - (b.ts ? Date.parse(b.ts) : Infinity) || a.n - b.n;
const badge = st => `<span class="badge b-${st}" title="${esc(STATUS[st][1])}">${esc(STATUS[st][0])}</span>`;
const badges = r => badge(r.status) + (r.details.partial ? ` <span class="badge b-partial" title="Some bytes of this row were overwritten; what survived is shown">Partial${r.details.damaged ? " · " + esc(r.details.damaged) : ""}</span>` : "");
function method(r) {
  const f = String(r.details.recovered_from || "");
  if (/^(free space|freelist)/.test(f)) return "SQLite deleted-record recovery";
  if (f.startsWith("LanceDB version")) return "LanceDB version history";
  if (f.startsWith("vector-cache")) return "Orphaned vector cache";
  if (f === "disk image") return "Disk image: deleted file";
  if (f === "raw carve") return "Disk image: raw carving";
  return f || null;
}
function provenance(r) {
  const f = r.details.recovered_from;
  if (!f) return `Source: <code>${esc(r.source)}</code>`;
  return `Recovered by ${esc(method(r))} — ${esc(f)} of <code>${esc(r.source)}</code>`;
}
const appsIn = recs => ALL_APPS.filter(a => recs.some(r => r.app === a));
const short = id => String(id || "").slice(0, 8);

/* ---------- lookups ---------- */
const wsName = {}, threadName = {}, owTitle = {};
for (const r of R) {
  const d = r.details;
  if (r.app === "anythingllm" && d.kind === "workspace" && d.workspace_id != null) wsName[d.workspace_id] = r.content.replace(/^workspace: /, "");
  if (r.app === "anythingllm" && d.kind === "thread" && d.thread_id != null) threadName[d.thread_id] = r.content.replace(/^thread: /, "");
  if (r.app === "openwebui" && r.type === "event" && d.chat_id && r.content.startsWith("chat: ")) owTitle[d.chat_id] = r.content.slice(6);
}
const chunkById = {};
for (const r of R) if (r.type === "document_chunk" && r.details.chunk_id) (chunkById[r.details.chunk_id] ||= []).push(r);

/* ---------- conversations ---------- */
function convKey(r) {
  const d = r.details;
  if (r.app === "anythingllm") return d.thread_id != null ? `t${d.thread_id}` : `w${d.workspace_id}`;
  if (r.app === "openwebui") return `c${d.chat_id}`;
  return "history";
}
const convs = [];
{
  const map = {};
  for (const r of R.filter(r => r.type === "prompt" || r.type === "chat")) {
    const k = r.app + ":" + convKey(r);
    if (!map[k]) convs.push(map[k] = { id: "conv" + convs.length, app: r.app, key: convKey(r), msgs: [] });
    map[k].msgs.push(r);
  }
  for (const c of convs) {
    c.msgs.sort((a, b) => byTime(a, b) || (a.details.chat_id ?? 0) - (b.details.chat_id ?? 0) || (a.type === "prompt" ? -1 : 1));
    const first = c.msgs.find(m => m.type === "prompt" && m.content) || c.msgs[0];
    const d = first.details;
    if (c.app === "anythingllm") {
      c.ws = wsName[d.workspace_id] || (d.workspace_id != null ? `Workspace #${d.workspace_id}` : "Unknown workspace");
      c.title = d.thread_id != null ? (threadName[d.thread_id] || `Thread #${d.thread_id}`) : "Default thread";
      if (d.thread_id != null && !threadName[d.thread_id]) c.note = "thread name not recovered";
    } else if (c.app === "openwebui") { c.title = owTitle[d.chat_id] || "Untitled chat"; c.ws = ""; }
    else { c.title = "CLI prompt history"; c.ws = "ollama run"; }
    c.preview = first.content;
    const times = c.msgs.filter(m => m.ts).map(m => m.ts);
    c.start = times[0]; c.end = times[times.length - 1];
    c.count = { deleted_recovered: 0, hidden: 0, live: 0 };
    for (const m of c.msgs) c.count[m.status]++;
  }
  convs.sort((a, b) => (a.start ? Date.parse(a.start) : Infinity) - (b.start ? Date.parse(b.start) : Infinity));
}

/* ---------- documents ---------- */
function docTitle(r) {
  if (r.details.title) return r.details.title;
  const c = r.content.split(/[\\/]/).pop();
  return c.replace(/-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.json$/i, "");
}
const docs = [];
{
  const map = {};
  for (const r of R.filter(r => ["document", "document_chunk", "file"].includes(r.type))) {
    const k = r.app + ":" + docTitle(r);
    if (!map[k]) docs.push(map[k] = { id: "doc" + docs.length, app: r.app, title: docTitle(r), items: [] });
    map[k].items.push(r);
  }
  for (const d of docs) {
    d.items.sort(byTime);
    d.citedBy = [];
    for (const c of convs) for (const m of c.msgs) for (const s of (m.details.sources || []))
      if (d.items.some(i => i.details.chunk_id && i.details.chunk_id === s.id) && !d.citedBy.some(x => x.m === m)) d.citedBy.push({ c, m });
  }
}

/* ---------- integrity ---------- */
const I = D.integrity;
const changed = I.filter(f => f.before && f.after && f.before !== f.after).length;
const added = I.filter(f => !f.before).length, removed = I.filter(f => !f.after).length;
const intact = !changed && !added && !removed;

/* ---------- shell ---------- */
const TABS = [
  ["overview", "Overview", null], ["chats", "Chats", convs.reduce((s, c) => s + c.msgs.length, 0)],
  ["docs", "Documents", docs.length], ["timeline", "Timeline", R.length], ["integrity", "Integrity", I.length],
];
document.getElementById("tabs").innerHTML = TABS.map(([id, label, n]) =>
  `<button role="tab" data-tab="${id}" aria-selected="false">${label}${n != null ? `<span class="n">${n}</span>` : ""}</button>`).join("");
function show(tab) {
  for (const b of document.querySelectorAll("#tabs button")) b.setAttribute("aria-selected", b.dataset.tab === tab);
  for (const p of document.querySelectorAll("section.panel")) p.classList.toggle("on", p.id === "p-" + tab);
  try { history.replaceState(null, "", "#" + tab); } catch (e) {}
  window.scrollTo(0, 0);
}
document.getElementById("tabs").onclick = e => { const b = e.target.closest("button"); if (b) show(b.dataset.tab); };
document.getElementById("hdrmeta").innerHTML = `Generated ${esc(utc(D.meta.generated))} · ${esc(D.meta.tool)}`;
document.getElementById("hdrint").innerHTML = intact
  ? `<span class="badge b-live" title="Every evidence file has the same SHA-256 before and after analysis">✓ Evidence unchanged</span>`
  : `<span class="badge b-deleted_recovered">⚠ Evidence changed during analysis</span>`;
{
  const root = document.documentElement;
  let t = null; try { t = localStorage.getItem("tracellm-theme"); } catch (e) {}
  if (t) root.dataset.theme = t;
  document.getElementById("theme").onclick = () => {
    root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
    try { localStorage.setItem("tracellm-theme", root.dataset.theme); } catch (e) {}
  };
}
function flash(el) { if (!el) return; el.scrollIntoView({ block: "center" }); el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
function pills(host, apps, recsFor, current, onpick) {
  host.innerHTML = apps.map(a => `<button class="pill" data-app="${a}" aria-pressed="${a === current}">${APP[a]}<span class="n">${recsFor(a)}</span></button>`).join("")
    + ALL_APPS.filter(a => !apps.includes(a)).map(a => `<span class="badge b-plain" title="No data for this app in the evidence">${APP[a]}: not found</span>`).join("");
  host.onclick = e => { const b = e.target.closest(".pill"); if (b) onpick(b.dataset.app); };
}

/* ---------- Overview ---------- */
(function overview() {
  const del = R.filter(r => r.status === "deleted_recovered"), hid = R.filter(r => r.status === "hidden");
  const msgDel = del.filter(r => r.type === "prompt" || r.type === "chat").length;
  const chunkDel = del.filter(r => r.type === "document_chunk").length;
  const methods = {};
  for (const r of del) { const m = method(r) || "Other"; methods[m] = (methods[m] || 0) + 1; }
  const sources = Object.entries(D.meta.apps || {});
  const linked = docs.filter(d => d.citedBy.length && d.items.some(i => i.status === "deleted_recovered"));
  const findings = del.filter(r => r.type !== "event").sort(byTime);
  document.getElementById("p-overview").innerHTML = `
  ${linked.length ? linked.map(d => {
      // removal time of the chunks the answers actually cited, not of later re-uploads
      const cited = new Set(d.citedBy.flatMap(({ m }) => (m.details.sources || []).map(s => s.id)));
      const gone = [...new Set(d.items.filter(i => i.status === "deleted_recovered" && cited.has(i.details.chunk_id) && i.ts).map(i => utc(i.ts)))];
      return `<div class="callout del"><b>Deleted document was used to answer chats</b>
      <span><b style="display:inline">${esc(d.title)}</b> was cited as a source in ${d.citedBy.length} AI answer(s)${gone.length ? `; the cited text was removed from the workspace at ${esc(gone.join(", "))}` : ""}.
      <a class="jump" data-doc="${d.id}">See the document →</a></span></div>`; }).join("") : ""}
  <div class="grid stats">
    <div class="card stat"><div class="v">${convs.length}</div><div class="l">Conversations</div></div>
    <div class="card stat del"><div class="v">${msgDel}</div><div class="l">Chat messages recovered after deletion</div></div>
    <div class="card stat hid"><div class="v">${hid.filter(r => r.type === "prompt" || r.type === "chat").length}</div><div class="l">Chat messages hidden by the app</div></div>
    <div class="card stat del"><div class="v">${chunkDel}</div><div class="l">Document chunks recovered after removal</div></div>
    <div class="card stat"><div class="v">${R.filter(r => r.type === "event").length}</div><div class="l">App events</div></div>
    <div class="card stat ${intact ? "ok" : "del"}"><div class="v">${I.length}</div><div class="l">Files hashed · ${intact ? "all unchanged" : "CHANGES FOUND"}</div></div>
  </div>
  <div class="grid two">
    <div class="card pad"><h3>Evidence examined</h3>
      ${sources.length ? `<dl class="facts">${sources.map(([a, p]) => `<dt>${esc(APP[a] || a)}</dt><dd class="mono">${esc(p)}</dd>`).join("")}</dl>` : `<p class="muted">—</p>`}
      ${D.meta.evidence ? `<dl class="facts"><dt>Input</dt><dd class="mono">${esc(D.meta.evidence)}</dd></dl>` : ""}
      <dl class="facts"><dt>Generated</dt><dd>${when(D.meta.generated)}</dd><dt>Tool</dt><dd>${esc(D.meta.tool)}</dd></dl>
    </div>
    <div class="card pad"><h3>How deleted data was recovered</h3>
      ${Object.keys(methods).length ? `<table class="tbl">${Object.entries(methods).map(([m, n]) => `<tr><td>${esc(m)}</td><td style="text-align:right"><b>${n}</b></td></tr>`).join("")}</table>` : `<p class="muted">Nothing deleted was found.</p>`}
    </div>
    <div class="card pad"><h3>What the labels mean</h3>
      <ul class="plain">${Object.keys(STATUS).map(s => `<li>${badge(s)} ${esc(STATUS[s][1])}</li>`).join("")}
      <li><span class="badge b-partial">Partial</span> Part of the record was overwritten later; only what survived is shown</li></ul>
    </div>
    <div class="card pad"><h3>Recovered after deletion</h3>
      ${findings.length ? `<ul class="plain">${findings.slice(0, 12).map(r => `<li><a class="jump" data-rec="${r.n}">${esc(r.type === "document_chunk" ? "Document text: " + docTitle(r) : r.type === "document" ? "Document link: " + docTitle(r) : (r.type === "prompt" ? "Prompt: " : r.type === "chat" ? "Reply: " : "") + r.content.slice(0, 70))}</a> <span class="muted">· ${r.ts ? esc(utc(r.ts)) : "time unknown"}</span></li>`).join("")}</ul>${findings.length > 12 ? `<p class="muted">…and ${findings.length - 12} more in the Timeline tab.</p>` : ""}` : `<p class="muted">Nothing.</p>`}
    </div>
  </div>`;
})();

/* ---------- Chats ---------- */
let chatApp = appsIn(convs.flatMap(c => c.msgs))[0], chatSel = null;
function renderChats() {
  const host = document.getElementById("p-chats");
  const apps = appsIn(convs.flatMap(c => c.msgs));
  if (!apps.length) { host.innerHTML = `<div class="card empty">No chats found in the evidence.</div>`; return; }
  host.innerHTML = `<div class="pills" id="chatpills"></div><div class="chatlayout"><div class="card convlist" id="convlist"></div><div class="card" id="convview"></div></div>`;
  pills(document.getElementById("chatpills"), apps, a => convs.filter(c => c.app === a).length, chatApp, a => { chatApp = a; chatSel = null; renderChats(); });
  const list = convs.filter(c => c.app === chatApp);
  if (!list.some(c => c.id === chatSel)) chatSel = list[0]?.id;
  document.getElementById("convlist").innerHTML = list.map(c => `
    <button class="conv" data-conv="${c.id}" aria-current="${c.id === chatSel}">
      <div class="t">${esc(c.title)}</div>
      <div class="p">${esc(c.preview)}</div>
      <div class="r">${c.start ? esc(utc(c.start)) : '<span class="unk">time unknown</span>'}</div>
      <div class="r">${c.ws ? `<span>${esc(c.ws)}</span>` : ""}<span>· ${c.msgs.length} msg</span>
        ${c.count.deleted_recovered ? badge("deleted_recovered") : ""}${c.count.hidden ? badge("hidden") : ""}</div>
    </button>`).join("");
  document.getElementById("convlist").onclick = e => { const b = e.target.closest(".conv"); if (b) { chatSel = b.dataset.conv; renderChats(); } };
  renderConv(convs.find(c => c.id === chatSel));
}
function renderConv(c) {
  const v = document.getElementById("convview");
  if (!c) { v.innerHTML = `<div class="empty">Pick a conversation.</div>`; return; }
  const usedDeleted = [];
  const msgs = c.msgs.map(m => {
    const d = m.details, user = m.type === "prompt";
    const srcs = (d.sources || []).map(s => {
      const hit = (chunkById[s.id] || [])[0];
      if (hit && hit.status === "deleted_recovered" && !usedDeleted.includes(s.title)) usedDeleted.push(s.title);
      return `<span class="src" ${hit ? `data-rec="${hit.n}"` : ""} title="${esc(s.text || "")}">📄 ${esc(s.title || "source")} <span class="muted">#${esc(short(s.id))}</span>${hit ? " " + badge(hit.status) : ""}</span>`;
    }).join("");
    return `<div class="msg ${user ? "user" : "bot"} ${m.status}" id="rec${m.n}">
      <div class="h"><span class="who">${user ? "User" : "Assistant"}${d.model ? " · " + esc(d.model) : ""}</span>${when(m.ts, "Time unknown (damaged)")} ${badges(m)}</div>
      <div class="bubble">${esc(m.content) || '<span class="muted">(empty)</span>'}</div>
      ${srcs ? `<div class="srcs">${srcs}</div>` : ""}
      ${m.status !== "live" || d.recovered_from ? `<div class="prov">${provenance(m)}</div>` : ""}
    </div>`;
  }).join("");
  v.innerHTML = `<div class="convhead">
      <h2 style="margin:0 0 4px">${esc(c.title)} ${c.note ? `<span class="muted" style="font-weight:400;font-size:13px">(${esc(c.note)})</span>` : ""}</h2>
      <div class="muted">${c.ws ? esc(c.ws) + " · " : ""}${c.msgs.length} messages ·
        ${c.start ? `${esc(utc(c.start))} → ${esc(utc(c.end))}` : "time unknown"}</div>
    </div>
    <div class="msgs">
      ${usedDeleted.length ? `<div class="callout del"><b>Answers here used a document that was later removed</b>${usedDeleted.map(esc).join(", ")} — click a 📄 source to see the recovered text.</div>` : ""}
      ${c.count.deleted_recovered ? `<div class="callout warn"><b>${c.count.deleted_recovered} of ${c.msgs.length} messages were deleted by the user</b>They are no longer in the app; TraceLLM rebuilt them from unused space inside the database file. Dashed bubbles = recovered.</div>` : ""}
      ${msgs}
    </div>`;
}
document.getElementById("p-chats").addEventListener("click", e => { const s = e.target.closest(".src[data-rec]"); if (s) goRec(+s.dataset.rec); });

/* ---------- Documents ---------- */
let docApp = appsIn(docs.flatMap(d => d.items))[0];
function itemHTML(r, open) {
  const d = r.details, rows = [];
  let label;
  if (r.type === "document_chunk") {
    label = `Text chunk <span class="mono muted">#${esc(short(d.chunk_id))}</span>`;
    if (d.workspace_table) rows.push(["Vector table", `<code>${esc(d.workspace_table)}</code>`]);
    if (d.added_at) rows.push(["Embedded", when(d.added_at)]);
    if (r.status === "deleted_recovered" && d.removed_in_version != null) rows.push(["Removed", `${when(r.ts)} <span class="muted">(LanceDB version ${esc(d.removed_in_version)})</span>`]);
    if (d.lance_version != null) rows.push(["In current version", esc(d.lance_version)]);
  } else if (r.type === "document" && r.source.endsWith(".db")) {
    label = "Workspace attachment";
    rows.push(["Workspace", esc(wsName[d.workspace_id] || (d.workspace_id != null ? "#" + d.workspace_id : "?"))]);
    rows.push(["Attached", when(r.ts)]);
    if (d.doc_path) rows.push(["Stored as", `<code>${esc(d.doc_path)}</code>`]);
  } else if (r.type === "file") {
    label = "File recovered from disk image";
    rows.push(["Path", `<code>${esc(d.image_path || r.content)}</code>`]);
    if (d.size) rows.push(["Size", esc(d.size) + " bytes"]);
    rows.push(["Time", when(r.ts)]);
  } else {
    label = "Document text file";
    if (d.attachment) rows.push(["Workspace", esc(d.attachment)]);
    if (d.doc_source) rows.push(["Origin", esc(d.doc_source)]);
  }
  rows.push(["Evidence", provenance(r)]);
  if (r.sha256) rows.push(["SHA-256", `<span class="hash">${esc(r.sha256)}</span>`]);
  const text = r.type === "document_chunk" || (r.type === "document" && !r.source.endsWith(".db")) ? r.content : "";
  return `<div class="item" id="rec${r.n}">
    <div class="row"><b>${label}</b> ${badges(r)}</div>
    <dl class="facts">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>
    ${text ? `<details ${open ? "open" : ""}><summary>Show recovered text (${text.length} characters)</summary><pre class="text">${esc(text)}</pre></details>` : ""}
  </div>`;
}
function renderDocs() {
  const host = document.getElementById("p-docs");
  const apps = appsIn(docs.flatMap(d => d.items));
  if (!apps.length) { host.innerHTML = `<div class="card empty">No documents found in the evidence.</div>`; return; }
  host.innerHTML = `<div class="pills" id="docpills"></div><div id="doclist"></div>`;
  pills(document.getElementById("docpills"), apps, a => docs.filter(d => d.app === a).length, docApp, a => { docApp = a; renderDocs(); });
  document.getElementById("doclist").innerHTML = docs.filter(d => d.app === docApp).map(d => {
    const st = ["deleted_recovered", "hidden", "live"].filter(s => d.items.some(i => i.status === s));
    const chunks = d.items.filter(i => i.type === "document_chunk").length;
    let firstText = true;
    return `<div class="card doc" id="${d.id}">
      <div class="hd"><span class="title">📄 ${esc(d.title)}</span>${st.map(badge).join(" ")}
        <span class="muted">${d.items.length} piece(s) of evidence${chunks ? ` · ${chunks} text chunk(s)` : ""}</span></div>
      ${d.citedBy.length ? `<div class="item"><b>Used in chat answers</b><ul class="plain">${d.citedBy.map(({ c, m }) => {
        const q = c.msgs.filter(x => x.type === "prompt" && x.details.chat_id === m.details.chat_id)[0];
        return `<li><a class="jump" data-rec="${m.n}">“${esc((q || m).content.slice(0, 90))}”</a> <span class="muted">· ${m.ts ? esc(utc(m.ts)) : "time unknown"} · ${badge(m.status)}</span></li>`; }).join("")}</ul></div>` : ""}
      ${d.items.map(i => { const h = itemHTML(i, firstText && i.type === "document_chunk"); if (i.type === "document_chunk") firstText = false; return h; }).join("")}
    </div>`;
  }).join("");
}
function goRec(n) {
  const r = R[n];
  if (r.type === "prompt" || r.type === "chat") {
    const c = convs.find(c => c.msgs.includes(r)); chatApp = c.app; chatSel = c.id; renderChats(); show("chats");
  } else if (["document", "document_chunk", "file"].includes(r.type)) { docApp = r.app; renderDocs(); show("docs"); }
  else { show("timeline"); setTimeout(() => flash(document.getElementById("tl" + n)), 30); return; }
  setTimeout(() => flash(document.getElementById("rec" + n)), 30);
}
document.addEventListener("click", e => {
  const a = e.target.closest("a.jump"); if (!a) return;
  if (a.dataset.rec) goRec(+a.dataset.rec);
  if (a.dataset.doc) { const d = docs.find(x => x.id === a.dataset.doc); docApp = d.app; renderDocs(); show("docs"); setTimeout(() => flash(document.getElementById(d.id)), 30); }
});

/* ---------- Timeline ---------- */
function renderTimeline() {
  const host = document.getElementById("p-timeline");
  const types = [...new Set(R.map(r => r.type))].sort();
  host.innerHTML = `<p class="muted" style="margin-top:0">Every record TraceLLM found, in time order. Click a row to see all of its details.</p>
    <div class="filters">
      <input type="search" id="tq" placeholder="Search text, file, id…">
      <select id="tapp"><option value="">All apps</option>${appsIn(R).map(a => `<option value="${a}">${APP[a]}</option>`).join("")}</select>
      <select id="tst"><option value="">All statuses</option>${Object.keys(STATUS).map(s => `<option value="${s}">${STATUS[s][0]}</option>`).join("")}</select>
      <select id="tty"><option value="">All types</option>${types.map(t => `<option>${t}</option>`).join("")}</select>
    </div>
    <div class="card tblwrap"><table class="tbl"><thead><tr><th>Time</th><th>App</th><th>Type</th><th>Status</th><th>What</th><th>Source</th></tr></thead><tbody id="tbody"></tbody></table></div>`;
  const draw = () => {
    const q = document.getElementById("tq").value.toLowerCase(), fa = document.getElementById("tapp").value,
      fs = document.getElementById("tst").value, ft = document.getElementById("tty").value;
    const rows = R.slice().sort(byTime).filter(r => (!fa || r.app === fa) && (!fs || r.status === fs) && (!ft || r.type === ft)
      && (!q || (r.content + " " + r.source + " " + JSON.stringify(r.details)).toLowerCase().includes(q)));
    document.getElementById("tbody").innerHTML = rows.map(r => {
      const what = r.type === "event" && EVENT[r.content] ? `${esc(EVENT[r.content])} <span class="muted mono">${esc(r.content)}</span>` : esc(r.content.slice(0, 160)) + (r.content.length > 160 ? "…" : "");
      return `<tr class="click" data-n="${r.n}" id="tl${r.n}"><td class="t">${when(r.ts, "unknown")}</td><td>${esc(APP[r.app] || r.app)}</td><td>${esc(r.type)}</td><td>${badges(r)}</td><td class="c">${what}</td><td class="mono">${esc(r.source)}</td></tr>`;
    }).join("") || `<tr><td colspan="6" class="empty">No records match.</td></tr>`;
  };
  host.querySelector(".filters").oninput = draw;
  document.getElementById("tbody").onclick = e => {
    const tr = e.target.closest("tr.click"); if (!tr) return;
    const nx = tr.nextElementSibling;
    if (nx && nx.classList.contains("more")) { nx.remove(); return; }
    const r = R[+tr.dataset.n];
    tr.insertAdjacentHTML("afterend", `<tr class="more"><td colspan="6"><pre class="text">${esc(r.content)}</pre>
      <pre class="text">${esc(JSON.stringify(r.details, null, 2))}</pre>
      ${r.sha256 ? `<div class="muted" style="margin-top:6px">SHA-256 of source file: <span class="hash">${esc(r.sha256)}</span></div>` : ""}</td></tr>`);
  };
  draw();
}

/* ---------- Integrity ---------- */
function renderIntegrity() {
  const host = document.getElementById("p-integrity");
  host.innerHTML = `
    <div class="card pad" style="margin-bottom:14px">
      <div class="verdict"><div class="ic">${intact ? "✅" : "⚠️"}</div><div>
        <h2 style="margin:0">${intact ? "The evidence was not changed by this analysis" : "The evidence changed while it was being analysed"}</h2>
        <div class="muted">${I.length} files fingerprinted · ${changed} modified · ${added} appeared · ${removed} disappeared</div></div></div>
      <div class="steps">
        <div class="step"><b>1 · Fingerprint before</b>TraceLLM computes a SHA-256 hash of every evidence file. A hash is a 64-character fingerprint: change one byte of the file and the fingerprint changes completely.</div>
        <div class="step"><b>2 · Analyse read-only</b>The databases are opened read-only and recovery reads raw bytes; nothing is written back to the evidence.</div>
        <div class="step"><b>3 · Fingerprint after &amp; compare</b>Every file is hashed again. Identical fingerprints prove the files are exactly as they were (ISO/IEC 27037 preservation).</div>
      </div>
      <p class="muted" style="margin:12px 0 0">The full lists are also saved next to this report as <code>hashes_before.json</code> and <code>hashes_after.json</code>. Every record in this report carries the hash of the file it came from, so any finding can be checked against these lists.</p>
    </div>
    <div class="filters"><input type="search" id="iq" placeholder="Filter files…"></div>
    <div class="card tblwrap"><table class="tbl"><thead><tr><th>File</th><th>SHA-256 before</th><th>SHA-256 after</th><th>Result</th></tr></thead><tbody id="ibody"></tbody></table></div>`;
  const draw = () => {
    const q = document.getElementById("iq").value.toLowerCase();
    document.getElementById("ibody").innerHTML = I.filter(f => !q || f.path.toLowerCase().includes(q)).map(f => {
      const ok = f.before && f.before === f.after;
      const res = ok ? `<span class="badge b-live">✓ Match</span>` : !f.before ? `<span class="badge b-hidden">Appeared</span>` : !f.after ? `<span class="badge b-deleted_recovered">Disappeared</span>` : `<span class="badge b-deleted_recovered">✗ Changed</span>`;
      return `<tr><td class="mono c">${esc(f.path)}</td><td class="hash">${esc(f.before || "—")}</td><td class="hash">${esc(f.after || "—")}</td><td>${res}</td></tr>`;
    }).join("");
  };
  document.getElementById("iq").oninput = draw;
  draw();
}

renderChats(); renderDocs(); renderTimeline(); renderIntegrity();
{
  const start = location.hash.slice(1);
  show(TABS.some(t => t[0] === start) ? start : "overview");
}
</script>
</body></html>
"""
