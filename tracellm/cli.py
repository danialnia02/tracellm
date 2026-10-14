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
from tracellm.record import Record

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


def hash_folder(folder):
    """SHA-256 every file under folder. Returns {relative_posix_path: hash}."""
    folder = Path(folder)
    manifest = {}
    for f in sorted(folder.rglob("*")):
        if f.is_file():
            try:
                manifest[f.relative_to(folder).as_posix()] = hash_file(f)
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


def write_html(records, hash_before, hash_after, path):
    records = sorted(records, key=_sort_key)
    changed = {f for f in hash_before if hash_before.get(f) != hash_after.get(f)}
    added = set(hash_after) - set(hash_before)
    removed = set(hash_before) - set(hash_after)
    intact = not changed and not added and not removed

    rows_html = []
    for r in records:
        ts = r.timestamp.strftime("%Y-%m-%d %H:%M:%S") if r.timestamp else ""
        content = (r.content[:300]
                   .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        rows_html.append(
            f'<tr class="{r.status}"><td>{ts}</td><td>{r.app}</td>'
            f'<td>{r.type}</td><td><span class="badge {r.status}">{r.status}</span></td>'
            f'<td class="content">{content}</td><td>{r.source_file}</td></tr>')

    integrity_msg = ("No files modified during analysis" if intact
                     else f"{len(changed)} modified, {len(added)} added, {len(removed)} removed")
    integrity_cls = "ok" if intact else "warn"

    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>TraceLLM Report</title>
<style>
:root {{ --bg:#111; --fg:#eee; --border:#333; --head:#222; }}
body {{ font-family:system-ui,sans-serif; margin:2rem; background:var(--bg); color:var(--fg); }}
h1 {{ border-bottom:2px solid var(--border); padding-bottom:.5rem; }}
table {{ border-collapse:collapse; width:100%; font-size:.85rem; }}
th,td {{ border:1px solid var(--border); padding:.4rem .6rem; text-align:left; vertical-align:top; }}
th {{ background:var(--head); position:sticky; top:0; z-index:1; }}
.content {{ max-width:40vw; word-break:break-word; white-space:pre-wrap; }}
tr.live {{ background:#1a2a1a; }}
tr.hidden {{ background:#2a2a1a; }}
tr.deleted_recovered {{ background:#2a1a1a; }}
.badge {{ padding:2px 6px; border-radius:3px; font-size:.75rem; }}
.badge.live {{ background:#2a5a2a; }}
.badge.hidden {{ background:#5a5a2a; }}
.badge.deleted_recovered {{ background:#5a2a2a; }}
.integrity {{ margin:1rem 0; padding:1rem; border:1px solid var(--border); border-radius:4px; }}
.ok {{ color:#6f6; }} .warn {{ color:#f66; }}
summary {{ cursor:pointer; font-weight:bold; }}
.meta {{ color:#999; font-size:.9rem; }}
</style></head><body>
<h1>TraceLLM &mdash; Forensic Report</h1>
<p class="meta">Generated {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")}
&bull; {len(records)} record(s)</p>
<details class="integrity"><summary>Integrity Verification</summary>
<p>Files hashed: {len(hash_before)} before, {len(hash_after)} after</p>
<p class="{integrity_cls}">{"&#10003;" if intact else "&#9888;"} {integrity_msg}</p>
</details>
<table><thead><tr>
<th>Timestamp</th><th>App</th><th>Type</th><th>Status</th><th>Content</th><th>Source</th>
</tr></thead><tbody>
{"".join(rows_html) or '<tr><td colspan="6">No records found</td></tr>'}
</tbody></table></body></html>"""

    Path(path).write_text(html, encoding="utf-8")


def main():
    p = argparse.ArgumentParser(
        prog="tracellm",
        description="Forensic recovery of chats and documents from local LLM apps")
    p.add_argument("evidence", nargs="?",
                   help="evidence folder (app data dir, or parent containing them)")
    p.add_argument("-o", "--output", default="tracellm-output", help="output directory")
    args = p.parse_args()

    # --- detect ---
    if args.evidence:
        apps = detect(Path(args.evidence))
        if not apps:
            sys.exit(f"No LLM app data found in: {args.evidence}")
    else:
        apps = auto_detect()
        if not apps:
            sys.exit("No LLM app data found in default locations. Pass a folder explicitly.")

    for app, path in apps.items():
        print(f"  [{app}] {path}")

    # --- hash before ---
    print("Hashing evidence files ...")
    hash_before = {}
    for app, folder in apps.items():
        for rel, h in hash_folder(folder).items():
            hash_before[f"{app}/{rel}"] = h
    print(f"  {len(hash_before)} file(s) hashed")

    # --- parse ---
    print("Parsing ...")
    records = run_parsers(apps, hash_before)

    # --- hash after ---
    hash_after = {}
    for app, folder in apps.items():
        for rel, h in hash_folder(folder).items():
            hash_after[f"{app}/{rel}"] = h

    # --- output ---
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    with open(out / "hashes_before.json", "w") as f:
        json.dump(hash_before, f, indent=2)
    with open(out / "hashes_after.json", "w") as f:
        json.dump(hash_after, f, indent=2)

    write_csv(records, out / "timeline.csv")
    write_html(records, hash_before, hash_after, out / "report.html")

    print(f"\nDone: {len(records)} records -> {out}")


if __name__ == "__main__":
    main()
