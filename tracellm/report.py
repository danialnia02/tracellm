"""The HTML report: one self-contained file, no internet needed.

All records and hashes are embedded as JSON and drawn by the page's own script, so the
report opens on an offline forensic workstation and shows every recovered byte (nothing is
truncated). Tabs: Overview, Chats, Documents, Timeline, Integrity.

The Documents tab shows one entry per document, not per chunk: a list on the left, and for the
chosen document its full text (the original where it survives, else rebuilt from chunks), its
chunks in reading order, the evidence it rests on and the chats that used it. Open WebUI
knowledge bases and Ollama models have their own lists so they are not mistaken for documents.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

TOOL_VERSION = "0.2.0"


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
.src.plain { cursor:default; } .src.plain:hover { border-color:var(--border); }
.callout { border-radius:10px; padding:12px 14px; margin:0 0 14px; border:1px solid; }
.callout.del { background:var(--del-bg); border-color:transparent; }
.callout.ok { background:var(--live-bg); border-color:transparent; }
.callout.warn { background:var(--hidden-bg); border-color:transparent; }
.callout b { display:block; margin-bottom:2px; }
/* documents */
.sect { padding:9px 14px 6px; font-size:11.5px; font-weight:700; letter-spacing:.05em; text-transform:uppercase;
  color:var(--muted); background:var(--surface2); border-bottom:1px solid var(--border); }
.tag { display:inline-flex; align-items:center; border-radius:6px; padding:1px 7px; font-size:11.5px; font-weight:600;
  background:var(--surface2); color:var(--muted); border:1px solid var(--border); white-space:nowrap; }
.tag.kb { color:var(--accent); background:var(--accent-bg); border-color:transparent; }
.tag.gone { color:var(--del); background:var(--del-bg); border-color:transparent; }
.dochead { padding:14px 18px 0; }
.dochead .tags { display:flex; gap:6px; flex-wrap:wrap; margin:6px 0 2px; }
.nums { display:flex; gap:22px; flex-wrap:wrap; margin:10px 0 0; }
.nums div { font-size:12.5px; color:var(--muted); } .nums b { display:block; font-size:17px; color:var(--text); }
.subtabs { display:flex; gap:2px; border-bottom:1px solid var(--border); padding:0 12px; margin-top:12px; overflow-x:auto; }
.subtabs button { background:none; border:0; border-bottom:2px solid transparent; padding:8px 12px; cursor:pointer;
  color:var(--muted); font-weight:600; white-space:nowrap; }
.subtabs button[aria-selected="true"] { color:var(--accent); border-bottom-color:var(--accent); }
.subtabs .n { font-weight:500; font-size:12px; margin-left:4px; }
.docbody { padding:16px 18px; }
.seg { display:inline-flex; border:1px solid var(--border); border-radius:8px; overflow:hidden; margin-bottom:10px; }
.seg button { background:var(--surface); border:0; padding:5px 12px; cursor:pointer; font-weight:600; color:var(--muted); }
.seg button[aria-pressed="true"] { background:var(--accent-bg); color:var(--accent); }
pre.doctext { white-space:pre-wrap; word-break:break-word; background:var(--surface2); border-radius:8px;
  padding:14px 16px; margin:0; font:13.5px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  max-height:62vh; overflow-y:auto; }
details.ck { border:1px solid var(--border); border-radius:8px; margin-bottom:6px; background:var(--surface); }
details.ck[open] { border-color:var(--accent); }
details.ck > summary { list-style:none; display:flex; gap:10px; align-items:center; padding:7px 10px; margin:0;
  color:var(--text); font-size:13px; }
details.ck > summary::-webkit-details-marker { display:none; }
.ck .no { font-weight:700; color:var(--muted); min-width:34px; font-variant-numeric:tabular-nums; }
.ck .pv { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.ck .rt { display:flex; gap:5px; align-items:center; flex-shrink:0; }
.ck .in { padding:4px 12px 12px; border-top:1px solid var(--border); }
.copy { border-left:3px solid var(--border); padding:2px 0 2px 10px; margin-top:10px; }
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
/* timeline: the description gets the room, the time stacks UTC over local, a long source wraps */
.tl td.t time { display:flex; flex-direction:column; gap:2px; }
.tl td.t .local { margin-left:0; font-size:12px; }
.tl td.n { white-space:nowrap; }
.tl td.c { min-width:280px; width:40%; }
.tl td.s { min-width:200px; max-width:320px; overflow-wrap:anywhere; font-size:11.5px; color:var(--muted); }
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
  deleted_recovered: ["Deleted · recovered", "The user deleted this. TraceLLM recovered it"],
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
const badges = r => badge(r.status) + (r.details.partial ? ` <span class="badge b-partial" title="Some bytes of this row were overwritten. What survived is shown">Partial${r.details.damaged ? " · " + esc(r.details.damaged) : ""}</span>` : "");
function method(r) {
  const f = String(r.details.recovered_from || "");
  if (r.details.reconstructed) return "Rebuilt from recovered chunks";
  if (f.startsWith("named in a chat")) return "Named in a chat that used it";
  if (/^(free space|freelist)/.test(f)) return "SQLite deleted-record recovery";
  if (f.startsWith("LanceDB version")) return "LanceDB version history";
  if (f.startsWith("vector-cache")) return "Orphaned vector cache";
  if (f === "disk image") return "Disk image: deleted file";
  if (f === "raw carve") return "Disk image: raw carving";
  if (f.startsWith("earlier page version")) return "SQLite earlier page version (WAL)";
  if (f === "deleted thread") return "Kept by the app after its thread was deleted";
  return f || null;
}
function provenance(r) {
  const f = r.details.recovered_from;
  if (!f) return `Source: <code>${esc(r.source)}</code>`;
  if (f === "deleted thread") return `Its thread was deleted, but the app kept this message in <code>${esc(r.source)}</code>`;
  return `Recovered by ${esc(method(r))}: ${esc(f)} of <code>${esc(r.source)}</code>`;
}
const appsIn = recs => ALL_APPS.filter(a => recs.some(r => r.app === a));
// an evidence folder key: "ollama_app" is the Ollama desktop app's folder, "openwebui#2" a second folder
const appLabel = a => { const [base, n] = String(a).split("#"); return (base === "ollama_app" ? "Ollama app" : APP[base] || base) + (n ? ` (${n})` : ""); };
const short = id => String(id || "").slice(0, 8);

/* ---------- lookups ---------- */
const wsName = {}, wsBySlug = {}, threadName = {}, chatTitle = {};
for (const r of R) {
  const d = r.details;
  if (r.app === "anythingllm" && d.kind === "workspace" && d.workspace_id != null) wsName[d.workspace_id] = r.content.replace(/^workspace: /, "");
  if (r.app === "anythingllm" && d.kind === "workspace" && d.slug) wsBySlug[d.slug] = r.content.replace(/^workspace: /, "");
  if (r.app === "anythingllm" && d.kind === "thread" && d.thread_id != null) threadName[d.thread_id] = r.content.replace(/^thread: /, "");
  if (r.type === "event" && d.chat_id && r.content.startsWith("chat: ")) chatTitle[r.app + ":" + d.chat_id] ??= r.content.slice(6);
}
const chunkById = {};
for (const r of R) if (r.type === "document_chunk" && r.details.chunk_id) (chunkById[r.details.chunk_id] ||= []).push(r);

/* ---------- conversations ---------- */
function convKey(r) {
  const d = r.details;
  if (r.app === "anythingllm") return d.thread_id != null ? `t${d.thread_id}` : `w${d.workspace_id}`;
  if (d.chat_id) return `c${d.chat_id}`;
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
    } else if (c.app === "openwebui") { c.title = chatTitle["openwebui:" + d.chat_id] || "Untitled chat"; c.ws = ""; }
    else if (d.chat_id) {
      // the Ollama app keeps no title until it makes one; its own sidebar shows the first message
      c.title = d.chat_title || chatTitle["ollama:" + d.chat_id] || (first.content ? first.content.slice(0, 50) + (first.content.length > 50 ? "…" : "") : "Untitled chat");
      c.ws = "Ollama desktop app";
    }
    else { c.title = "Terminal prompt history"; c.ws = "typed at ollama run"; c.note = "Ollama keeps the prompts typed in the terminal, without times or replies"; }
    c.preview = first.content;
    const times = c.msgs.filter(m => m.ts).map(m => m.ts);
    c.start = times[0]; c.end = times[times.length - 1];
    c.count = { deleted_recovered: 0, hidden: 0, live: 0 };
    for (const m of c.msgs) c.count[m.status]++;
  }
  convs.sort((a, b) => (a.start ? Date.parse(a.start) : Infinity) - (b.start ? Date.parse(b.start) : Infinity));
}
const convOf = (app, chatId) => convs.find(c => c.app === app && c.key === "c" + chatId);

/* ---------- knowledge bases (Open WebUI) ---------- */
const kbs = [];
{
  const map = {};
  const get = (app, kid) => map[app + ":" + kid] ||= (kbs[kbs.length] = { id: "kb" + kbs.length, app, kid, rows: [], links: [], files: new Set(), index: null });
  for (const r of R.filter(r => r.type === "event")) {
    const d = r.details;
    if (d.kind === "knowledge" && d.knowledge_id) { const k = get(r.app, d.knowledge_id); k.rows.push(r); for (const f of d.files || []) k.files.add(f); }
    if (d.kind === "knowledge_index" && d.knowledge_id) get(r.app, d.knowledge_id).index = r;
    if (d.kind === "knowledge_file" && d.knowledge_id) { const k = get(r.app, d.knowledge_id); k.links.push(r); if (d.file_id) k.files.add(d.file_id); }
  }
  for (const r of R) {
    const d = r.details;
    if (r.type === "file") for (const kid of d.knowledge || []) get(r.app, kid).files.add(d.file_id);
    if (r.type === "document_chunk" && d.knowledge_id && d.file_id) get(r.app, d.knowledge_id).files.add(d.file_id);
  }
  for (const k of kbs) {
    const row = k.rows.find(r => r.status === "live") || k.rows[0];
    k.row = row;
    k.name = row ? (row.details.name || row.content.replace(/^knowledge base: /, "")) : k.index ? k.index.details.text.split("\n\n")[0] : `Knowledge base ${short(k.kid)}`;
    k.description = row ? row.details.description : k.index ? k.index.details.text.split("\n\n").slice(1).join("\n\n") : "";
    k.status = row ? row.status : "live";
    k.ts = row ? row.ts : k.index ? k.index.ts : null;
  }
}
const kbName = (app, kid) => (kbs.find(k => k.app === app && k.kid === kid) || {}).name || `knowledge base ${short(kid)}`;

/* ---------- documents ---------- */
const DOC_TYPES = ["document", "document_chunk", "file"];
const TEXT_KINDS = ["library_file", "extracted_text", "chat_attachment", "chat_source"];
function docTitle(r) {
  if (r.details.title) return r.details.title;
  const c = r.content.split(/[\\/]/).pop();
  return c.replace(/-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.json$/i, "");
}
const cleanChunk = t => t.replace(/^\s*<document_metadata>[\s\S]*?<\/document_metadata>\s*/, "").trim();
const normText = t => cleanChunk(t).replace(/\s+/g, " ");
const docs = [];
{
  const map = {};
  const add = (k, r) => { if (!map[k]) docs.push(map[k] = { id: "doc" + docs.length, app: r.app, title: docTitle(r), items: [] }); map[k].items.push(r); };
  const recs = R.filter(r => DOC_TYPES.includes(r.type));
  // a record that names its document goes with it; one that does not joins the only document
  // of that title, or starts its own
  for (const r of recs.filter(r => r.details.doc_key)) add(r.app + ":" + r.details.doc_key, r);
  for (const r of recs.filter(r => !r.details.doc_key)) {
    const same = docs.filter(d => d.app === r.app && d.title === docTitle(r));
    if (same.length === 1) same[0].items.push(r); else add(r.app + ":title:" + docTitle(r), r);
  }
  for (const d of docs) {
    d.items.sort(byTime);
    d.title = (d.items.find(i => i.details.title) || { details: { title: d.title } }).details.title;
    d.chunks = d.items.filter(i => i.type === "document_chunk");
    d.rebuilt = d.items.find(i => i.details.reconstructed) || null;
    d.evidence = d.items.filter(i => i.type !== "document_chunk" && !i.details.reconstructed);
    d.original = d.evidence.find(i => i.type === "document" && i.content && i.status === "live" && TEXT_KINDS.includes(i.details.kind))
      || d.evidence.find(i => i.type === "document" && i.content && TEXT_KINDS.includes(i.details.kind))
      || d.evidence.find(i => i.type === "document" && i.content && !i.details.kind && !i.source.endsWith(".db")) || null;
    d.ids = new Set();
    for (const i of d.items) for (const k of ["chunk_id", "file_id", "upload_id", "doc_id"]) if (i.details[k]) d.ids.add(i.details[k]);
    d.statuses = ["deleted_recovered", "hidden", "live"].filter(s => d.items.some(i => !i.details.reconstructed && i.status === s));
    // chunk groups in reading order: every stored copy of a chunk (same recorded position, or
    // same text) is one chunk, as in the rebuild; the copy the rebuild used is shown first
    const groups = new Map(), byText = new Map();
    const order = d.rebuilt ? d.rebuilt.details.chunk_order || [] : [];
    for (const c of d.chunks.filter(c => c.details.start != null)) {
      const k = "s" + c.details.start; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(c); byText.set(normText(c.content), groups.get(k));
    }
    const idGroup = id => [...groups.values()].find(g => g.some(c => c.details.chunk_id === id));
    for (const c of d.chunks.filter(c => c.details.start == null && !c.details.copy_of)) {
      const t = normText(c.content); if (!byText.has(t)) { byText.set(t, []); groups.set("t" + t, byText.get(t)); } byText.get(t).push(c);
    }
    // a row that came back only in part goes with the chunk it is a piece of
    for (const c of d.chunks.filter(c => c.details.start == null && c.details.copy_of)) {
      const g = idGroup(c.details.copy_of); if (g) g.push(c); else groups.set("p" + c.n, [c]);
    }
    const byId = {};
    for (const g of groups.values()) {
      g.sort((a, b) => (order.includes(b.details.chunk_id) - order.includes(a.details.chunk_id)) || a.n - b.n);
      for (const c of g) if (c.details.chunk_id) byId[c.details.chunk_id] ??= g;
    }
    const used = new Set();
    d.groups = [];
    for (const id of order) { const g = byId[id]; if (g && !used.has(g)) { used.add(g); d.groups.push(g); } }
    for (const g of groups.values()) if (!used.has(g)) d.groups.push(g);
    d.ts = (d.items.find(i => i.ts) || {}).ts || null;
    const stamp = (d.items.find(i => i.details.published) || { details: {} }).details.published;
    const up = d.evidence.find(i => i.type === "file" && i.ts) || d.chunks.find(i => i.details.added_at);
    d.whenLine = stamp ? `uploaded ${stamp} (local)` : up ? `added ${utc(up.type === "file" ? up.ts : up.details.added_at)}` : "";
  }
  const hits = (d, s) => d.ids.has(s.id) || (s.file_id && d.ids.has(s.file_id));
  for (const d of docs) {
    d.citedBy = []; d.attachedTo = [];
    for (const c of convs) if (c.app === d.app) for (const m of c.msgs) {
      if ((m.details.sources || []).some(s => hits(d, s))) d.citedBy.push({ c, m });
      if ((m.details.files || []).some(f => d.ids.has(f.id))) d.attachedTo.push({ c, m });
    }
    d.tags = docTags(d);
  }
  docs.sort((a, b) => (a.ts ? Date.parse(a.ts) : Infinity) - (b.ts ? Date.parse(b.ts) : Infinity));
}
function docTags(d) {
  const tags = [], add = (label, cls = "") => { if (!tags.some(t => t.label === label)) tags.push({ label, cls }); };
  const kinds = d.evidence.map(i => i.details.kind);
  if (d.app === "anythingllm") {
    if (kinds.includes("chat_attachment")) add("Attached in a chat (not embedded)");
    let unnamed = false;
    if (kinds.includes("library_file")) add("In the document library");
    if (kinds.includes("chat_source")) add("File gone: its text survives in a chat's saved sources", "gone");
    for (const i of d.evidence.filter(i => i.details.kind === "workspace_link" || (i.type === "document" && !i.details.kind && i.source.endsWith(".db")))) {
      const ws = wsName[i.details.workspace_id] || (i.details.workspace_id != null ? "#" + i.details.workspace_id : null);
      if (i.status === "live") add(`Embedded in workspace: ${ws || "unknown"}`, "kb");
      else if (ws) add(`Removed from workspace: ${ws}`, "gone");
      else unnamed = true;
    }
    // the LanceDB table a removed chunk was in is named after its workspace: that names it too
    for (const c of d.chunks) if (c.status === "deleted_recovered" && c.details.workspace_table)
      add(`Removed from workspace: ${wsBySlug[c.details.workspace_table] || c.details.workspace_table}`, "gone");
    if (unnamed && !tags.some(t => t.label.startsWith("Removed from workspace"))) add("Removed from a workspace", "gone");
    if (d.chunks.some(c => c.status === "deleted_recovered" && c.source.startsWith("vector-cache")))
      add("Chunks left behind in the vector cache", "gone");
  } else if (d.app === "openwebui") {
    for (const i of d.evidence.filter(i => i.type === "file")) {
      if ((i.details.chats || []).length) add("Uploaded in a chat");
      for (const kid of i.details.knowledge || []) add(`Knowledge base: ${kbName(d.app, kid)}`, "kb");
    }
    if (d.attachedTo.length) add("Uploaded in a chat");
    for (const c of d.chunks) if (c.details.knowledge_id) add(`Knowledge base: ${kbName(d.app, c.details.knowledge_id)}`, "kb");
    if (d.evidence.some(i => i.type === "file" && i.status === "deleted_recovered")) add("File deleted", "gone");
  } else if (kinds.includes("app_attachment")) add("Attached in an Ollama app chat");
  if (d.evidence.some(i => i.details.recovered_from === "disk image")) add("Deleted file recovered from the disk image", "gone");
  if (!d.evidence.length && d.chunks.length) add("Only chunks remain", "gone");
  return tags;
}
const docBySource = (app, s) => docs.find(d => d.app === app && (d.ids.has(s.id) || (s.file_id && d.ids.has(s.file_id))));
const docOfFile = (app, fileId) => docs.find(d => d.app === app && d.ids.has(fileId));
const models = R.filter(r => r.type === "model");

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
  const linked = docs.filter(d => d.citedBy.length && d.statuses.includes("deleted_recovered"));
  // one line per document for its chunks, not one line per chunk
  const chunkLine = {};
  const findings = del.filter(r => r.type !== "event").sort(byTime).filter(r => {
    if (r.type !== "document_chunk") return true;
    const k = r.app + ":" + docTitle(r);
    if (chunkLine[k]) { chunkLine[k].push(r); return false; }
    chunkLine[k] = [r]; return true;
  });
  const chunkCount = r => (chunkLine[r.app + ":" + docTitle(r)] || [r]).length;
  document.getElementById("p-overview").innerHTML = `
  ${linked.length ? linked.map(d => {
      // removal time of the chunks the answers actually cited, not of later re-uploads
      const cited = new Set(d.citedBy.flatMap(({ m }) => (m.details.sources || []).map(s => s.id)));
      const gone = [...new Set(d.chunks.filter(i => i.status === "deleted_recovered" && cited.has(i.details.chunk_id) && i.ts).map(i => utc(i.ts)))];
      return `<div class="callout del"><b>Deleted document was used to answer chats</b>
      <span><b style="display:inline">${esc(d.title)}</b> (${esc(APP[d.app])}) was given to the AI as a source for ${d.citedBy.length} answer(s)${gone.length ? `; the cited text was removed from the workspace at ${esc(gone.join(", "))}` : ""}.
      <a class="jump" data-doc="${d.id}">See the document →</a></span></div>`; }).join("") : ""}
  <div class="grid stats">
    <div class="card stat"><div class="v">${convs.length}</div><div class="l">Conversations</div></div>
    <div class="card stat del"><div class="v">${msgDel}</div><div class="l">Chat messages recovered after deletion</div></div>
    <div class="card stat hid"><div class="v">${hid.filter(r => r.type === "prompt" || r.type === "chat").length}</div><div class="l">Chat messages hidden by the app</div></div>
    <div class="card stat del"><div class="v">${chunkDel}</div><div class="l">Document chunks recovered after removal</div></div>
    <div class="card stat"><div class="v">${docs.length}</div><div class="l">Documents${docs.some(d => !d.original && d.rebuilt) ? ` · ${docs.filter(d => !d.original && d.rebuilt).length} rebuilt from chunks only` : ""}</div></div>
    <div class="card stat"><div class="v">${R.filter(r => r.type === "event").length}</div><div class="l">App events</div></div>
    <div class="card stat ${intact ? "ok" : "del"}"><div class="v">${I.length}</div><div class="l">Files hashed · ${intact ? "all unchanged" : "CHANGES FOUND"}</div></div>
  </div>
  <div class="grid two">
    <div class="card pad"><h3>Evidence examined</h3>
      ${sources.length ? `<dl class="facts">${sources.map(([a, p]) => `<dt>${esc(appLabel(a))}</dt><dd class="mono">${esc(p)}</dd>`).join("")}</dl>` : `<p class="muted">-</p>`}
      ${D.meta.evidence ? `<dl class="facts"><dt>Input</dt><dd class="mono">${esc(D.meta.evidence)}</dd></dl>` : ""}
      <dl class="facts"><dt>Generated</dt><dd>${when(D.meta.generated)}</dd><dt>Tool</dt><dd>${esc(D.meta.tool)}</dd></dl>
    </div>
    <div class="card pad"><h3>How deleted data was recovered</h3>
      ${Object.keys(methods).length ? `<table class="tbl">${Object.entries(methods).map(([m, n]) => `<tr><td>${esc(m)}</td><td style="text-align:right"><b>${n}</b></td></tr>`).join("")}</table>` : `<p class="muted">Nothing deleted was found.</p>`}
    </div>
    <div class="card pad"><h3>What the labels mean</h3>
      <ul class="plain">${Object.keys(STATUS).map(s => `<li>${badge(s)} ${esc(STATUS[s][1])}</li>`).join("")}
      <li><span class="badge b-partial">Partial</span> Part of the record was overwritten later. Only what survived is shown</li></ul>
    </div>
    <div class="card pad"><h3>Recovered after deletion</h3>
      ${findings.length ? `<ul class="plain">${findings.slice(0, 12).map(r => `<li><a class="jump" data-rec="${r.n}">${esc(r.type === "document_chunk" ? (chunkCount(r) > 1 ? `${chunkCount(r)} document chunks of ` : "Document chunk: ") + docTitle(r) : r.type === "document" ? (r.details.reconstructed ? "Document rebuilt from chunks: " : r.details.kind === "extracted_text" ? "Document text: " : "Document record: ") + docTitle(r) : r.type === "file" ? "File: " + r.content : (r.type === "prompt" ? "Prompt: " : r.type === "chat" ? "Reply: " : "") + r.content.slice(0, 70))}</a> <span class="muted">· ${r.ts ? esc(utc(r.ts)) : "time unknown"}</span></li>`).join("")}</ul>${findings.length > 12 ? `<p class="muted">…and ${findings.length - 12} more in the Timeline tab.</p>` : ""}` : `<p class="muted">Nothing.</p>`}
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
      const hit = (chunkById[s.id] || [])[0], doc = docBySource(m.app, s);
      const st = hit ? hit.status : doc ? doc.statuses[0] : null;
      if (st === "deleted_recovered" && !usedDeleted.includes(s.title)) usedDeleted.push(s.title);
      return `<span class="src ${doc ? "" : "plain"}" ${doc ? `data-doc="${doc.id}"` : ""} ${hit ? `data-rec="${hit.n}"` : ""} title="${esc((s.text || "").slice(0, 600))}">📄 ${esc(s.title || "source")} <span class="muted">#${esc(short(s.id))}</span>${st ? " " + badge(st) : ""}</span>`;
    }).join("") + (d.files || []).map(f => {
      const doc = docOfFile(m.app, f.id);
      return `<span class="src ${doc ? "" : "plain"}" ${doc ? `data-doc="${doc.id}"` : ""} title="File attached to this message">📎 ${esc(f.name || "file")}${doc && doc.statuses[0] ? " " + badge(doc.statuses[0]) : ""}</span>`;
    }).join("");
    return `<div class="msg ${user ? "user" : "bot"} ${m.status}" id="rec${m.n}">
      <div class="h"><span class="who">${user ? "User" : "Assistant"}${d.model ? " · " + esc(d.model) : ""}</span>${when(m.ts, m.status === "live" ? "Time not recorded" : "Time unknown (damaged)")} ${badges(m)}</div>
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
      ${usedDeleted.length ? `<div class="callout del"><b>Answers here used a document that was later removed</b>${usedDeleted.map(esc).join(", ")}. Click a 📄 source to see the recovered text.</div>` : ""}
      ${c.count.deleted_recovered ? `<div class="callout warn"><b>${c.count.deleted_recovered} of ${c.msgs.length} messages were deleted by the user</b>${c.msgs.every(m => m.status !== "deleted_recovered" || m.details.recovered_from === "deleted thread") ? "The user deleted their thread. The app removed the thread but kept these messages in its database, where TraceLLM found them." : "They are no longer in the app. TraceLLM rebuilt them from unused space inside the database file."} Dashed bubbles = recovered.</div>` : ""}
      ${c.count.hidden ? `<div class="callout warn"><b>${c.count.hidden} of ${c.msgs.length} messages are hidden by the app</b>The user cleared them from the chat (for example with /reset), so the app no longer shows them. They were never deleted: they are still in the database, marked as not shown.</div>` : ""}
      ${msgs}
    </div>`;
}
document.getElementById("p-chats").addEventListener("click", e => {
  const s = e.target.closest(".src"); if (!s) return;
  if (s.dataset.rec) goRec(+s.dataset.rec); else if (s.dataset.doc) goDoc(s.dataset.doc);
});

/* ---------- Documents ---------- */
const docSideApps = () => ALL_APPS.filter(a => docs.some(d => d.app === a) || kbs.some(k => k.app === a) || models.some(m => m.app === a));
let docApp = docSideApps()[0], docSel = null, docTab = "text", textMode = null;
const facts = rows => `<dl class="facts">${rows.filter(Boolean).map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>`;
const tagsHTML = tags => tags.map(t => `<span class="tag ${t.cls}">${esc(t.label)}</span>`).join("");
const pct = v => v == null ? "unknown" : (Math.round(v * 10) / 10) + "%";
function evidenceHTML(r) {
  const d = r.details, rows = [];
  let label;
  if (d.kind === "workspace_link" || (r.type === "document" && !d.kind && r.source.endsWith(".db"))) {
    label = "Workspace link (database row)";
    rows.push(["Workspace", esc(wsName[d.workspace_id] || (d.workspace_id != null ? "#" + d.workspace_id : "?"))]);
    rows.push(["Embedded", when(r.ts)]);
    if (d.doc_path) rows.push(["Stored as", `<code>${esc(d.doc_path)}</code>`]);
  } else if (d.kind === "chat_attachment") {
    label = "Chat attachment file";
    rows.push(["What it is", "A file the user attached straight to a chat message. AnythingLLM keeps its text in <code>direct-uploads/</code> and does not embed it, so it has no chunks."]);
    rows.push(["File time", when(r.ts)]);
  } else if (d.kind === "chat_source") {
    label = "Text kept with a chat answer";
    rows.push(["What it is", "AnythingLLM saves the text it gave the AI with each answer. The document itself is gone (a file attached to a chat is removed with its thread), so this copy is what remains." + (d.excerpt ? " AnythingLLM saved only the opening part: the rest was cut off when the answer was stored." : "")]);
    if (d.cited_in_thread != null) rows.push(["Kept in", `thread #${esc(d.cited_in_thread)} · the answer of ${when(r.ts)}`]);
  } else if (d.kind === "upload") {
    label = "Uploaded file (database row)";
    rows.push(["Uploaded", when(r.ts)]);
    if (d.size != null) rows.push(["Size", esc(d.size) + " bytes" + (d.content_type ? ` · ${esc(d.content_type)}` : "")]);
    if (d.upload_path) rows.push(["Original file", `<code>${esc(d.upload_path)}</code> ${d.upload_present ? '<span class="badge b-live">still on disk</span>' : '<span class="badge b-deleted_recovered">no longer on disk</span>'}`]);
    if (d.upload_sha256) rows.push(["File SHA-256", `<span class="hash">${esc(d.upload_sha256)}</span>`]);
    if ((d.chats || []).length) rows.push(["Uploaded in chat", d.chats.map(id => { const c = convOf(r.app, id); return c ? `<a class="jump" data-conv="${c.id}">${esc(c.title)}</a>` : `<code>${esc(short(id))}</code>`; }).join(", ")]);
    if ((d.knowledge || []).length) rows.push(["Knowledge base", d.knowledge.map(k => esc(kbName(r.app, k))).join(", ")]);
  } else if (d.kind === "extracted_text") {
    label = "Extracted text (kept in the file's database row)";
    rows.push(["What it is", "The text Open WebUI read out of the file when it was uploaded."]);
    rows.push(["Length", r.content.length + " characters"]);
  } else if (d.kind === "app_attachment") {
    label = "File attached in an Ollama app chat";
    if (d.size != null) rows.push(["Size", esc(d.size) + " bytes"]);
  } else if (r.type === "file") {
    label = "File recovered from disk image";
    rows.push(["Path", `<code>${esc(d.image_path || r.content)}</code>`]);
    if (d.size) rows.push(["Size", esc(d.size) + " bytes"]);
    rows.push(["Time", when(r.ts)]);
  } else {
    label = "Document library file";
    if (d.attachment) rows.push(["Workspace", esc(d.attachment)]);
  }
  if (d.doc_source) rows.push(["Origin", esc(d.doc_source)]);
  if (d.source_url) rows.push(["Original path", `<code>${esc(d.source_url)}</code>`]);
  if (d.published) rows.push(["Uploaded (app's stamp)", `${esc(d.published)} <span class="muted">local time of the machine</span>`]);
  rows.push(["Evidence", provenance(r)]);
  if (r.sha256) rows.push(["SHA-256 of that file", `<span class="hash">${esc(r.sha256)}</span>`]);
  return `<div class="item" id="rec${r.n}"><div class="row"><b>${label}</b> ${badges(r)}</div>${facts(rows)}</div>`;
}
function copyLabel(c) {
  const d = c.details;
  if (c.source.startsWith("vector-cache")) return "vector cache";
  if (d.workspace_table) return `LanceDB · added in v${d.added_in_version ?? "?"}`;
  if (d.collection_kind === "file") return "file collection";
  if (d.collection_kind === "knowledge") return `knowledge base: ${kbName(c.app, d.knowledge_id)}`;
  if (c.status === "deleted_recovered") return method(c) || "recovered";
  return d.collection || c.source;
}
function chunkHTML(g, n) {
  const text = cleanChunk(g[0].content);
  const st = ["deleted_recovered", "hidden", "live"].filter(s => g.some(c => c.status === s));
  const copies = g.map(c => {
    const d = c.details, rows = [["Stored in", `${esc(copyLabel(c))} <span class="muted">· <code>${esc(c.source)}</code></span>`]];
    if (d.chunk_id) rows.push(["Chunk id", `<code>${esc(d.chunk_id)}</code>`]);
    if (d.start != null) rows.push(["Position in file", `character ${esc(d.start)}`]);
    else if (d.start_recorded != null) rows.push(["Position in file", `recorded as ${esc(d.start_recorded)}, not used <span class="muted">(${esc(d.start_ignored)})</span>`]);
    if (d.document_matched_by) rows.push(["Document", `matched by ${esc(d.document_matched_by)} <span class="muted">(the rows naming it were not recovered)</span>`]);
    if (d.added_at) rows.push(["Embedded", when(d.added_at)]);
    if (c.status === "deleted_recovered" && d.removed_in_version != null) rows.push(["Removed", `${when(c.ts)} <span class="muted">(LanceDB version ${esc(d.removed_in_version)})</span>`]);
    if (d.recovered_from) rows.push(["Evidence", provenance(c)]);
    if (c.sha256) rows.push(["SHA-256 of that file", `<span class="hash">${esc(c.sha256)}</span>`]);
    return `<div class="copy" id="rec${c.n}"><div class="row">${badges(c)}</div>${facts(rows)}</div>`;
  }).join("");
  return `<details class="ck" data-recs="${g.map(c => c.n).join(" ")}">
    <summary><span class="no">#${n}</span><span class="pv">${esc(text.slice(0, 160))}</span>
      <span class="rt"><span class="muted">${text.length} chars</span>${g.length > 1 ? `<span class="tag">${g.length} copies</span>` : ""}${st.map(badge).join("")}</span></summary>
    <div class="in"><pre class="text">${esc(text)}</pre>${copies}</div></details>`;
}
function docView(d) {
  const rb = d.rebuilt ? d.rebuilt.details : null, o = d.original;
  const modes = [o && ["original", o.details.kind === "chat_attachment" ? "Attached file text" : o.details.kind === "chat_source" ? "Text kept in the chat" : "Original text"], d.rebuilt && ["rebuilt", "Rebuilt from chunks"]].filter(Boolean);
  if (!modes.some(m => m[0] === textMode)) textMode = modes[0] ? modes[0][0] : null;
  const used = d.citedBy.length + d.attachedTo.length;
  const tabs = [["text", "Full text", null], ["chunks", "Chunks", d.groups.length], ["evidence", "Evidence", d.evidence.length], ["chats", "Used in chats", used]];
  let body = "";
  if (docTab === "text") {
    const shown = textMode === "original" ? o : d.rebuilt;
    let note = "";
    if (o && d.rebuilt) note = `<div class="callout ok"><b>Rebuild check</b>The text put back together from the ${rb.total_chunks} chunk(s) matches <b style="display:inline">${pct(rb.percent_recovered)}</b> of the original, word for word. This shows the rebuild method works when the original is gone.</div>`;
    else if (d.rebuilt) note = `<div class="callout ${d.statuses.includes("deleted_recovered") ? "del" : "warn"}"><b>${d.rebuilt.status === "live" && d.evidence.some(i => i.status === "deleted_recovered")
      ? "The file was deleted, but the app kept its chunks: this text is rebuilt from them" : "The document itself was not found: this text is rebuilt from its chunks"}</b>${d.rebuilt.status === "live" && d.evidence.some(i => i.status === "deleted_recovered") ? "Deleting the file removed its record and its own copy of the text, but its chunks are still live in the app's vector database." : ""}${rb.total_chunks === 1 ? "It fits in one chunk, so that chunk is the whole text" : `${rb.total_chunks} chunks, put in order using ${esc(rb.order_method)}`}. Recovered: <b style="display:inline">${pct(rb.percent_recovered)}</b> <span class="muted">(measured against ${esc(rb.percent_basis)})</span>${rb.gaps ? `. ${rb.gaps} hole(s) where chunks are missing (about ${rb.missing_chars} characters)` : ""}.</div>`;
    if (o && o.details.kind === "chat_source") note += `<div class="callout ${o.status === "deleted_recovered" ? "del" : "warn"}"><b>The file is gone: this text was kept with a chat answer</b>AnythingLLM stored it in the chat ${o.status === "deleted_recovered" ? "that was later deleted. The chat row was recovered from the database" : "that used it"}.${o.details.excerpt ? " Only the opening part was kept, so the end of the file is missing." : ""}</div>`;
    if (rb && rb.suspect_joins) note += `<div class="callout warn"><b>${rb.suspect_joins} place(s) where neighbouring chunks disagree</b>Their recorded positions say they overlap, but the text does not match: part of a recovered chunk was overwritten after it was deleted. Treat the text around those joins with care and check the single chunks in the Chunks tab.</div>`;
    body = `${note}${modes.length > 1 ? `<div class="seg">${modes.map(([m, l]) => `<button data-mode="${m}" aria-pressed="${m === textMode}">${l}</button>`).join("")}</div>` : ""}
      ${shown ? `<div class="muted" style="margin-bottom:6px">${shown.content.length} characters · ${textMode === "original" ? provenance(shown) : "joined from the chunks in the Chunks tab, overlap removed"}</div><pre class="doctext" id="rec${shown.n}">${esc(shown.content)}</pre>` : `<div class="empty">No text of this document was found in the evidence. See the Evidence tab for what was.</div>`}`;
  } else if (docTab === "chunks") {
    body = d.groups.length ? `<p class="muted" style="margin:0 0 10px">The app cut the document into these pieces to search it. They are shown in reading order${rb && rb.total_chunks > 1 ? ` (decided from ${esc(rb.order_method)})` : ""}; click one to read it and see where each copy was found.</p>${d.groups.map((g, n) => chunkHTML(g, n + 1)).join("")}`
      : `<div class="empty">This document has no chunks${d.evidence.some(i => ["chat_attachment", "chat_source"].includes(i.details.kind)) ? ": a file attached straight to a chat is not embedded." : " in the evidence."}</div>`;
  } else if (docTab === "evidence") {
    body = d.evidence.length ? `<div class="card">${d.evidence.map(evidenceHTML).join("")}</div>` : `<div class="empty">Nothing but chunks is left of this document: no file, and no database row naming it.</div>`;
  } else {
    const li = ({ c, m }, what) => { let q = m; for (let i = c.msgs.indexOf(m); i >= 0; i--) if (c.msgs[i].type === "prompt") { q = c.msgs[i]; break; }
      return `<li>${what} <a class="jump" data-rec="${m.n}">“${esc((q.content || m.content).slice(0, 90))}”</a> <span class="muted">· ${esc(c.title)} · ${m.ts ? esc(utc(m.ts)) : "time unknown"}</span> ${badge(m.status)}</li>`; };
    body = used ? `<ul class="plain">${d.attachedTo.map(x => li(x, "Attached to the message")).join("")}${d.citedBy.map(x => li(x, "Given to the AI to answer")).join("")}</ul>`
      : `<div class="empty">No chat in the evidence cites this document.</div>`;
  }
  return `<div class="dochead"><h2 style="margin:0">📄 ${esc(d.title)} ${d.statuses.map(badge).join(" ")}</h2>
      <div class="tags">${tagsHTML(d.tags)}</div>
      <div class="nums"><div><b>${d.groups.length}</b>chunk(s)${d.chunks.length > d.groups.length ? ` · ${d.chunks.length} stored copies` : ""}</div>
        ${rb ? `<div><b>${pct(rb.percent_recovered)}</b>${o ? "rebuild matches original" : "recovered from chunks"}</div>` : ""}
        <div><b>${(o || d.rebuilt) ? (o || d.rebuilt).content.length : "-"}</b>characters of text</div>
        <div><b>${used}</b>chat message(s) used it</div></div></div>
    <div class="subtabs">${tabs.map(([id, l, n]) => `<button data-sub="${id}" aria-selected="${id === docTab}">${l}${n != null ? `<span class="n">${n}</span>` : ""}</button>`).join("")}</div>
    <div class="docbody">${body}</div>`;
}
function kbView(k) {
  const files = [...k.files].map(f => { const d = docOfFile(k.app, f); return d ? `<li><a class="jump" data-doc="${d.id}">📄 ${esc(d.title)}</a> ${d.statuses.map(badge).join(" ")}</li>` : `<li><code>${esc(f)}</code> <span class="muted">file not found in the evidence</span></li>`; }).join("");
  const rows = [["Description", esc(k.description || "none")], ["Created", when(k.ts)], ["Id", `<code>${esc(k.kid)}</code>`]];
  if (k.row) rows.push(["Evidence", provenance(k.row)]);
  if (k.index) rows.push(["Search entry", `Open WebUI also keeps the name and description as one entry in the vector database, to search for the knowledge base itself: <code>${esc(k.index.source)}</code>, collection <code>knowledge-bases</code>. It is not document text.`]);
  if (!k.row) rows.push(["Note", "The database row for this knowledge base was not found. What is shown comes from what still points at it."]);
  return `<div class="dochead"><h2 style="margin:0">📚 ${esc(k.name)} ${badge(k.status)}</h2>
      <div class="tags"><span class="tag kb">Knowledge base</span></div></div>
    <div class="docbody">${facts(rows)}
      <h3 style="margin-top:16px">Files in this knowledge base</h3>${files ? `<ul class="plain">${files}</ul>` : `<p class="muted">None found.</p>`}
      ${k.links.length ? `<h3 style="margin-top:16px">Deleted links recovered</h3><ul class="plain">${k.links.map(l => `<li><a class="jump" data-rec="${l.n}">${esc(l.content)}</a> ${badges(l)}</li>`).join("")}</ul>` : ""}
      <p class="muted" style="margin-top:14px">A file put in a knowledge base has its chunks stored twice: once under the file and once under the knowledge base. Both copies are listed in the file's Chunks tab.</p></div>`;
}
function modelsView(app) {
  const ms = models.filter(m => m.app === app);
  return `<div class="dochead"><h2 style="margin:0">🧠 Models installed</h2><div class="muted">Which AI models were downloaded to this machine, from the model manifests.</div></div>
    <div class="docbody"><div class="tblwrap"><table class="tbl"><thead><tr><th>Model</th><th>Downloaded</th><th>Size</th><th>Manifest</th></tr></thead><tbody>
    ${ms.map(m => `<tr id="rec${m.n}"><td><b>${esc(m.content)}</b> ${badges(m)}</td><td class="t">${when(m.ts)}</td><td class="t">${m.details.size ? (m.details.size / 1048576).toFixed(0) + " MB" : "-"}</td><td class="mono c">${esc(m.source)}${m.sha256 ? `<div class="hash muted">${esc(m.sha256)}</div>` : ""}</td></tr>`).join("")}
    </tbody></table></div></div>`;
}
function renderDocs() {
  const host = document.getElementById("p-docs");
  const apps = docSideApps();
  if (!apps.length) { host.innerHTML = `<div class="card empty">No documents found in the evidence.</div>`; return; }
  if (!apps.includes(docApp)) docApp = apps[0];
  host.innerHTML = `<div class="pills" id="docpills"></div><div class="chatlayout"><div class="card convlist" id="doclist"></div><div class="card" id="docview"></div></div>`;
  pills(document.getElementById("docpills"), apps, a => docs.filter(d => d.app === a).length || models.filter(m => m.app === a).length,
    docApp, a => { docApp = a; docSel = null; docTab = "text"; textMode = null; renderDocs(); });
  const ds = docs.filter(d => d.app === docApp), ks = kbs.filter(k => k.app === docApp), hasModels = models.some(m => m.app === docApp);
  const all = [...ds.map(d => d.id), ...ks.map(k => k.id), ...(hasModels ? ["models"] : [])];
  if (!all.includes(docSel)) docSel = all[0];
  document.getElementById("doclist").innerHTML =
    (ds.length ? `<div class="sect">Documents · ${ds.length}</div>` + ds.map(d => `
      <button class="conv" data-sel="${d.id}" aria-current="${d.id === docSel}">
        <div class="t">📄 ${esc(d.title)}</div>
        ${d.whenLine ? `<div class="r">${esc(d.whenLine)}</div>` : ""}
        <div class="r" style="margin:3px 0">${tagsHTML(d.tags.slice(0, 2))}</div>
        <div class="r">${d.statuses.map(badge).join("")}<span>${d.groups.length} chunk(s)${d.rebuilt ? " · " + pct(d.rebuilt.details.percent_recovered) : ""}</span></div>
      </button>`).join("") : "")
    + (ks.length ? `<div class="sect">Knowledge bases · ${ks.length}</div>` + ks.map(k => `
      <button class="conv" data-sel="${k.id}" aria-current="${k.id === docSel}">
        <div class="t">📚 ${esc(k.name)}</div><div class="p">${esc(k.description || "")}</div>
        <div class="r">${badge(k.status)}<span>${k.files.size} file(s)</span></div>
      </button>`).join("") : "")
    + (hasModels ? `<div class="sect">Models</div><button class="conv" data-sel="models" aria-current="${docSel === "models"}"><div class="t">🧠 Models installed</div><div class="r"><span>${models.filter(m => m.app === docApp).length} model(s)</span></div></button>` : "");
  const v = document.getElementById("docview");
  const d = ds.find(x => x.id === docSel), k = ks.find(x => x.id === docSel);
  v.innerHTML = d ? docView(d) : k ? kbView(k) : docSel === "models" ? modelsView(docApp) : `<div class="empty">Nothing to show for this app.</div>`;
}
document.getElementById("p-docs").addEventListener("click", e => {
  const b = e.target.closest("[data-sel]"); if (b) { docSel = b.dataset.sel; docTab = "text"; textMode = null; renderDocs(); return; }
  const t = e.target.closest("[data-sub]"); if (t) { docTab = t.dataset.sub; renderDocs(); return; }
  const m = e.target.closest("[data-mode]"); if (m) { textMode = m.dataset.mode; renderDocs(); }
});
function goDoc(id, tab = "text") {
  const d = docs.find(x => x.id === id) || kbs.find(x => x.id === id); if (!d) return;
  docApp = d.app; docSel = id; docTab = tab; textMode = null; renderDocs(); show("docs");
}
function goRec(n) {
  const r = R[n];
  if (r.type === "prompt" || r.type === "chat") {
    const c = convs.find(c => c.msgs.includes(r)); chatApp = c.app; chatSel = c.id; renderChats(); show("chats");
  } else if (DOC_TYPES.includes(r.type)) {
    const d = docs.find(d => d.items.includes(r));
    goDoc(d.id, r.type === "document_chunk" ? "chunks" : r.details.reconstructed || r === d.original ? "text" : "evidence");
    if (r.details.reconstructed) { textMode = "rebuilt"; renderDocs(); }
    const row = [...document.querySelectorAll("details.ck")].find(x => x.dataset.recs.split(" ").includes(String(n)));
    if (row) { row.open = true; setTimeout(() => flash(row), 30); return; }
  } else if (r.type === "model") { docApp = r.app; docSel = "models"; renderDocs(); show("docs"); }
  else { show("timeline"); setTimeout(() => flash(document.getElementById("tl" + n)), 30); return; }
  setTimeout(() => flash(document.getElementById("rec" + n)), 30);
}
document.addEventListener("click", e => {
  const a = e.target.closest("a.jump"); if (!a) return;
  if (a.dataset.rec) goRec(+a.dataset.rec);
  if (a.dataset.doc) goDoc(a.dataset.doc);
  if (a.dataset.conv) { const c = convs.find(x => x.id === a.dataset.conv); chatApp = c.app; chatSel = c.id; renderChats(); show("chats"); }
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
      <select id="tty"><option value="">All types</option>${types.map(t => `<option value="${t}">${t.replace("_", " ")}</option>`).join("")}</select>
    </div>
    <div class="card tblwrap"><table class="tbl tl"><thead><tr><th>Time</th><th>App</th><th>Type</th><th>Status</th><th>What</th><th>Source</th></tr></thead><tbody id="tbody"></tbody></table></div>`;
  const draw = () => {
    const q = document.getElementById("tq").value.toLowerCase(), fa = document.getElementById("tapp").value,
      fs = document.getElementById("tst").value, ft = document.getElementById("tty").value;
    const rows = R.slice().sort(byTime).filter(r => (!fa || r.app === fa) && (!fs || r.status === fs) && (!ft || r.type === ft)
      && (!q || (r.content + " " + r.source + " " + JSON.stringify(r.details)).toLowerCase().includes(q)));
    document.getElementById("tbody").innerHTML = rows.map(r => {
      const what = r.type === "event" && EVENT[r.content] ? `${esc(EVENT[r.content])} <span class="muted mono">${esc(r.content)}</span>` : esc(r.content.slice(0, 160)) + (r.content.length > 160 ? "…" : "");
      return `<tr class="click" data-n="${r.n}" id="tl${r.n}"><td class="t">${when(r.ts, "unknown")}</td><td class="n">${esc(APP[r.app] || r.app)}</td><td class="n">${esc(r.type.replace("_", " "))}</td><td class="n">${badges(r)}</td><td class="c">${what}</td><td class="s mono">${esc(r.source)}</td></tr>`;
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
        <div class="step"><b>2 · Analyse read-only</b>The databases are opened read-only and recovery reads raw bytes. Nothing is written back to the evidence.</div>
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
      return `<tr><td class="mono c">${esc(f.path)}</td><td class="hash">${esc(f.before || "-")}</td><td class="hash">${esc(f.after || "-")}</td><td>${res}</td></tr>`;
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
