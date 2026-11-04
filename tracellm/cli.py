"""Entry point: tracellm <evidence folder> -o <output folder>. Owner: Danial.

Flow: find app folders -> hash every file -> run each parser -> hash again -> write HTML + CSV.
"""
import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from tracellm.detect import auto_detect, detect

PARSERS = {
    "anythingllm": "tracellm.parsers.anythingllm",
    "openwebui": "tracellm.parsers.openwebui",
    "ollama": "tracellm.parsers.ollama",
}


def hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# Bundled application files that are never evidence (AnythingLLM Desktop ships a 5 GB Ollama
# runtime and an embedding model). Skipped from hashing only; Ollama's own models/ is evidence.
NOT_EVIDENCE = {"anythingllm": {"engines", "models"}}


def hash_folder(folder, skip=()):
    """SHA-256 every file under folder. Returns {relative_posix_path: hash}."""
    folder = Path(folder)
    manifest = {}
    for f in sorted(folder.rglob("*")):
        rel = f.relative_to(folder)
        if rel.parts[0] in skip:
            continue
        try:
            if f.is_file():
                manifest[rel.as_posix()] = hash_file(f)
        except OSError:
            pass
    return manifest


def run_parsers(apps, hash_before):
    records = []
    for app, folder in apps.items():
        mod_name = PARSERS.get(app)
        if not mod_name:
            continue
        print(f"  {app} ...", end=" ", flush=True)
        try:
            mod = __import__(mod_name, fromlist=["parse"])
            result = mod.parse(str(folder))
            for r in result:
                r.sha256 = hash_before.get(f"{app}/{r.source_file}", "")
            records.extend(result)
            print(f"{len(result)} record(s)")
        except NotImplementedError:
            print("(not implemented yet)")
        except Exception as e:
            print(f"ERROR: {e}")
    return records


def _sort_key(r):
    return r.timestamp or datetime.min.replace(tzinfo=timezone.utc)


def write_csv(records, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "app", "type", "status", "content",
                     "source_file", "sha256", "details"])
        for r in sorted(records, key=_sort_key):
            w.writerow([
                r.timestamp.isoformat() if r.timestamp else "",
                r.app, r.type, r.status, r.content[:1000],
                r.source_file, r.sha256,
                json.dumps(r.details) if r.details else "",
            ])


_APP_LABELS = {"anythingllm": "AnythingLLM", "openwebui": "Open WebUI", "ollama": "Ollama"}


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def write_html(records, hash_before, hash_after, path):
    records = sorted(records, key=_sort_key)
    changed = {f for f in hash_before if hash_before.get(f) != hash_after.get(f)}
    added = set(hash_after) - set(hash_before)
    removed = set(hash_before) - set(hash_after)
    intact = not changed and not added and not removed
    integrity_msg = ("No files modified during analysis" if intact
                     else f"{len(changed)} modified, {len(added)} added, {len(removed)} removed")
    integrity_cls = "ok" if intact else "warn"

    by_app = {}
    for r in records:
        by_app.setdefault(r.app, []).append(r)

    # chat titles from Open WebUI meta events ("chat: Title")
    chat_titles = {}
    for r in records:
        if r.type == "event" and r.app == "openwebui":
            cid = (r.details or {}).get("chat_id")
            if cid and r.content.startswith("chat: "):
                chat_titles[cid] = r.content[6:]

    nav_links = []
    sections = []
    for app in sorted(by_app):
        recs = by_app[app]
        label = _APP_LABELS.get(app, app)
        nav_links.append(f'<a href="#{app}">{label}</a>')
        chat_recs = [r for r in recs if r.type in ("chat", "prompt")]
        other_recs = [r for r in recs if r.type not in ("chat", "prompt")]
        parts = [f'<div class="app-section" id="{app}"><h2>{label}'
                 f' <span class="count">({len(recs)})</span></h2>']

        if chat_recs:
            convs = {}
            for r in chat_recs:
                d = r.details or {}
                if app == "openwebui":
                    key = d.get("chat_id", "?")
                elif app == "anythingllm":
                    key = str(d.get("thread_id") or d.get("workspace_id") or "default")
                else:
                    key = "all"
                convs.setdefault(key, []).append(r)

            for cid, msgs in convs.items():
                title = chat_titles.get(cid)
                if not title:
                    fp = next((m for m in msgs if m.type == "prompt" and m.content), None)
                    title = (fp.content[:60] + "...") if fp and len(fp.content) > 60 else (
                        fp.content[:60] if fp else "Conversation")
                has_hidden = any(m.status != "live" for m in msgs)
                badge = ' <span class="badge hidden">hidden</span>' if has_hidden else ""
                parts.append(
                    f'<details class="conv" open><summary>{_esc(title)}'
                    f' <span class="count">({len(msgs)})</span>{badge}</summary>'
                    f'<div class="chatbox">')
                for m in msgs:
                    role = "user" if m.type == "prompt" else "assistant"
                    ts = m.timestamp.strftime("%Y-%m-%d %H:%M:%S") if m.timestamp else ""
                    content = _esc(m.content[:2000])
                    model = (m.details or {}).get("model", "")
                    model_s = f" &middot; {_esc(model)}" if model else ""
                    parts.append(
                        f'<div class="msg {role} {m.status}">'
                        f'<div class="bubble">{content}</div>'
                        f'<div class="msg-meta">{ts}{model_s}</div></div>')
                parts.append('</div></details>')

        if other_recs:
            parts.append(
                f'<details><summary>Events, documents &amp; other ({len(other_recs)})</summary>'
                '<table><thead><tr><th>Time</th><th>Type</th><th>Status</th>'
                '<th>Content</th><th>Source</th></tr></thead><tbody>')
            for r in other_recs:
                ts = r.timestamp.strftime("%Y-%m-%d %H:%M:%S") if r.timestamp else ""
                note = (r.details or {}).get("attachment")
                note_html = (f'<div style="color:#8b949e;font-size:.8rem">{_esc(note)}</div>'
                             if note else "")
                parts.append(
                    f'<tr class="{r.status}"><td>{ts}</td><td>{r.type}</td>'
                    f'<td><span class="badge {r.status}">{r.status}</span></td>'
                    f'<td class="content">{note_html}{_esc(r.content[:300])}</td>'
                    f'<td>{r.source_file}</td></tr>')
            parts.append('</tbody></table></details>')

        parts.append('</div>')
        sections.append("\n".join(parts))

    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>TraceLLM Report</title>
<style>
:root {{ --bg:#0d1117; --fg:#e6edf3; --border:#30363d; --head:#161b22; }}
body {{ font-family:system-ui,sans-serif; margin:0 auto; max-width:960px; padding:2rem 1rem; background:var(--bg); color:var(--fg); }}
h1 {{ border-bottom:2px solid var(--border); padding-bottom:.5rem; }}
h2 {{ color:#8b949e; font-size:1.1rem; border-bottom:1px solid var(--border); padding-bottom:.3rem; margin-top:1.5rem; }}
.count {{ font-weight:normal; font-size:.8rem; color:#484f58; }}
nav {{ margin:.8rem 0; font-size:.85rem; display:flex; gap:1rem; }}
nav a {{ color:#58a6ff; text-decoration:none; }} nav a:hover {{ text-decoration:underline; }}
.app-section {{ margin:1.5rem 0; }}
.conv {{ margin:.7rem 0; border:1px solid var(--border); border-radius:8px; overflow:hidden; }}
.conv > summary {{ padding:.5rem .8rem; background:var(--head); cursor:pointer; font-size:.88rem; }}
.chatbox {{ display:flex; flex-direction:column; gap:.5rem; padding:.8rem; max-height:70vh; overflow-y:auto; }}
.msg {{ display:flex; flex-direction:column; max-width:78%; }}
.msg.user {{ align-self:flex-end; }}
.msg.assistant {{ align-self:flex-start; }}
.bubble {{ padding:.5rem .8rem; border-radius:14px; white-space:pre-wrap; word-break:break-word; font-size:.86rem; line-height:1.4; max-height:300px; overflow-y:auto; }}
.msg.user .bubble {{ background:#1f3a5f; border-bottom-right-radius:4px; }}
.msg.assistant .bubble {{ background:#21262d; border-bottom-left-radius:4px; }}
.msg.hidden .bubble {{ opacity:.45; border:1px dashed #554; }}
.msg.deleted_recovered .bubble {{ opacity:.45; border:1px dashed #844; }}
.msg-meta {{ font-size:.68rem; color:#484f58; margin-top:2px; padding:0 .3rem; }}
.msg.user .msg-meta {{ text-align:right; }}
table {{ border-collapse:collapse; width:100%; font-size:.82rem; }}
th,td {{ border:1px solid var(--border); padding:.3rem .5rem; text-align:left; vertical-align:top; }}
th {{ background:var(--head); position:sticky; top:0; }}
.content {{ max-width:40vw; word-break:break-word; white-space:pre-wrap; }}
tr.live {{ background:#0d1f0d; }} tr.hidden {{ background:#1f1f0d; }} tr.deleted_recovered {{ background:#1f0d0d; }}
.badge {{ padding:1px 5px; border-radius:3px; font-size:.7rem; }}
.badge.live {{ background:#1a4a1a; }} .badge.hidden {{ background:#4a4a1a; }} .badge.deleted_recovered {{ background:#4a1a1a; }}
.integrity {{ margin:.8rem 0; padding:.7rem; border:1px solid var(--border); border-radius:6px; }}
.ok {{ color:#3fb950; }} .warn {{ color:#f85149; }}
summary {{ cursor:pointer; font-weight:bold; }}
.meta {{ color:#8b949e; font-size:.85rem; }}
details {{ margin:.4rem 0; }}
</style></head><body>
<h1>TraceLLM &mdash; Forensic Report</h1>
<p class="meta">Generated {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")} &bull; {len(records)} record(s)</p>
<nav>{" ".join(nav_links)}</nav>
<details class="integrity"><summary>Integrity Verification</summary>
<p>Files hashed: {len(hash_before)} before &middot; {len(hash_after)} after</p>
<p class="{integrity_cls}">{"&#10003;" if intact else "&#9888;"} {integrity_msg}</p>
</details>
{"".join(sections)}
</body></html>"""

    Path(path).write_text(html, encoding="utf-8")


def main():
    p = argparse.ArgumentParser(
        prog="tracellm",
        description="Forensic recovery of chats and documents from local LLM apps")
    p.add_argument("evidence", nargs="?",
                   help="evidence folder (app data dir, or parent containing them), "
                        "or a disk image (.dd/.raw/.E01/.vhd)")
    p.add_argument("-o", "--output", default="output", help="output directory")
    args = p.parse_args()

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    # --- detect ---
    image_records = []
    if args.evidence and Path(args.evidence).is_file():
        from tracellm.image import extract
        print(f"Disk image: {args.evidence}")
        apps, image_records = extract(args.evidence, out / "extracted")
        if not apps and not image_records:
            sys.exit(f"No LLM app data found in image: {args.evidence}")
    elif args.evidence:
        apps = detect(Path(args.evidence))
        if not apps:
            sys.exit(f"No LLM app data found in: {args.evidence}")
    else:
        apps = auto_detect()
        if not apps:
            sys.exit("No LLM app data found in default locations. Pass a folder explicitly.")

    if not image_records:
        for app, path in apps.items():
            print(f"  [{app}] {path}")

    # --- hash before ---
    print("Hashing evidence files ...")
    hash_before = {}
    for app, folder in apps.items():
        for rel, h in hash_folder(folder, NOT_EVIDENCE.get(app, ())).items():
            hash_before[f"{app}/{rel}"] = h
    print(f"  {len(hash_before)} file(s) hashed")

    # --- parse ---
    print("Parsing ...")
    records = image_records + run_parsers(apps, hash_before)

    # --- hash after ---
    hash_after = {}
    for app, folder in apps.items():
        for rel, h in hash_folder(folder, NOT_EVIDENCE.get(app, ())).items():
            hash_after[f"{app}/{rel}"] = h

    # --- output ---
    with open(out / "hashes_before.json", "w") as f:
        json.dump(hash_before, f, indent=2)
    with open(out / "hashes_after.json", "w") as f:
        json.dump(hash_after, f, indent=2)

    write_csv(records, out / "timeline.csv")
    write_html(records, hash_before, hash_after, out / "report.html")

    print(f"\nDone: {len(records)} records -> {out}")


if __name__ == "__main__":
    main()
