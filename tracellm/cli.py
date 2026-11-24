"""Entry point: tracellm [evidence ...] [--live] -o <output folder>. Owner: Danial.

Flow: find app folders -> hash every file -> run each parser -> hash again -> write HTML + CSV.

    tracellm                       the apps installed on this machine (default locations)
    tracellm <folder>              an evidence folder, or a parent folder holding several
    tracellm <folder> <folder>     several folders, one report
    tracellm --live <folder>       this machine's default locations AND the folders given
    tracellm disk.dd               a disk image
"""
import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from tracellm.detect import auto_detect, detect
from tracellm.report import TOOL_VERSION

PARSERS = {
    "anythingllm": "tracellm.parsers.anythingllm",
    "openwebui": "tracellm.parsers.openwebui",
    "ollama": "tracellm.parsers.ollama",
    "ollama_app": "tracellm.parsers.ollama",  # the Ollama desktop app's own data folder
}


def hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# Program files that are never evidence, skipped from hashing only: AnythingLLM Desktop ships a
# 5 GB Ollama runtime and an embedding model; Open WebUI downloads its embedding, speech and
# image models into cache/; Ollama's model weights are multi-gigabyte files already named by
# their own SHA-256 (the manifests that say which models are installed are hashed).
NOT_EVIDENCE = {"anythingllm": ("engines", "models"), "openwebui": ("cache",),
                "ollama": ("models/blobs",)}


def hash_folder(folder, skip=()):
    """SHA-256 every file under folder. Returns {relative_posix_path: hash}."""
    folder = Path(folder)
    manifest = {}
    for f in sorted(folder.rglob("*")):
        rel = f.relative_to(folder)
        if any(rel.as_posix() == s or rel.as_posix().startswith(s + "/") for s in skip):
            continue
        try:
            if f.is_file():
                manifest[rel.as_posix()] = hash_file(f)
        except OSError:
            pass
    return manifest


_APP_LABELS = {"anythingllm": "AnythingLLM", "openwebui": "Open WebUI", "ollama": "Ollama",
               "ollama_app": "Ollama app"}

# what the summary calls each record type, in the order it lists them
_KINDS = [("Chat messages", ("prompt", "chat")), ("Document text", ("document_chunk",)),
          ("Documents", ("document",)), ("Files", ("file",)), ("Events", ("event",)),
          ("Models", ("model",))]


def _base(app):
    """'openwebui#2' (a second Open WebUI folder in the same run) -> 'openwebui'."""
    return app.split("#")[0]


def _label(app):
    base, _, n = app.partition("#")
    return _APP_LABELS.get(base, base) + (f" ({n})" if n else "")


def _merge(found, more):
    """Add the app folders in `more` to `found`. A second folder of the same app is kept
    under 'app#2' so both are hashed and parsed."""
    for app, folder in more.items():
        if any(Path(f).resolve() == Path(folder).resolve() for f in found.values()):
            continue
        key, n = app, 1
        while key in found:
            n += 1
            key = f"{app}#{n}"
        found[key] = folder
    return found


def _counts(records):
    """'3 deleted-recovered, 1 hidden, 2 live' (zero counts left out)."""
    parts = []
    for status, word in (("deleted_recovered", "deleted-recovered"), ("hidden", "hidden"),
                         ("live", "live")):
        n = sum(r.status == status for r in records)
        if n:
            parts.append(f"{n} {word}")
    return ", ".join(parts) or "none"


def run_parsers(apps, hash_before):
    records = []
    for app, folder in apps.items():
        mod_name = PARSERS.get(_base(app))
        if not mod_name:
            continue
        line = f"      {_label(app):<12} "  # printed after parsing, below any warnings
        try:
            mod = __import__(mod_name, fromlist=["parse"])
            result = mod.parse(str(folder))
            for r in result:
                r.sha256 = hash_before.get(f"{app}/{r.source_file}", "")
            records.extend(result)
            print(f"{line}{len(result)} record(s): {_counts(result)}")
        except NotImplementedError:
            print(f"{line}parser not implemented yet")
        except Exception as e:
            print(f"{line}ERROR: {e}")
    return records


def _summary(records):
    """One line per kind of evidence, so the examiner sees at a glance what came back."""
    lines = []
    for name, types in _KINDS:
        recs = [r for r in records if r.type in types]
        if recs:
            lines.append(f"  {name:<15} {_counts(recs)}")
    return lines


def _sort_key(r):
    return r.timestamp or datetime.min.replace(tzinfo=timezone.utc)


def _json_default(o):
    """Recovered rows can hold raw bytes or other values json cannot write; never crash on them."""
    return o.hex() if isinstance(o, (bytes, bytearray)) else str(o)


def write_csv(records, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "app", "type", "status", "content",
                     "source_file", "sha256", "details"])
        for r in sorted(records, key=_sort_key):
            w.writerow([
                r.timestamp.isoformat() if r.timestamp else "",
                r.app, r.type, r.status, r.content,
                r.source_file, r.sha256,
                json.dumps(r.details, default=_json_default) if r.details else "",
            ])


def write_html(records, hash_before, hash_after, path, meta=None):
    from tracellm.report import render
    render(sorted(records, key=_sort_key), hash_before, hash_after, path, meta)


def main():
    p = argparse.ArgumentParser(
        prog="tracellm",
        description="Forensic recovery of chats and documents from local LLM apps")
    p.add_argument("evidence", nargs="*",
                   help="evidence folder(s): an app data folder, or a parent folder holding "
                        "several, or one raw disk image (.dd/.raw, or a fixed .vhd). With none, the apps "
                        "installed on this machine are examined")
    p.add_argument("--live", action="store_true",
                   help="also examine the apps found in this machine's default install "
                        "locations, on top of the folders given")
    p.add_argument("-o", "--output", default="output", help="output directory")
    args = p.parse_args()

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    print(f"TraceLLM {TOOL_VERSION} - forensic recovery of local LLM app data\n")

    # --- detect ---
    image_records = []
    images = [e for e in args.evidence if Path(e).is_file()]
    if images:
        if len(args.evidence) > 1 or args.live:
            sys.exit("A disk image is examined on its own: pass just the image.")
        from tracellm.image import extract
        print(f"[1/5] Reading disk image {images[0]}")
        apps, image_records = extract(images[0], out / "extracted")
        if not apps and not image_records:
            sys.exit(f"No LLM app data found in image: {images[0]}")
    else:
        places = list(args.evidence)
        if args.live or not places:
            places.append("the default install locations")
        print(f"[1/5] Looking for LLM app data in {', '.join(places)}")
        apps = {}
        for folder in args.evidence:
            if not Path(folder).is_dir():
                print(f"      warning: {folder} is not a folder, skipped")
                continue
            found = detect(Path(folder))
            if not found:
                print(f"      warning: no LLM app data recognised in {folder}")
            _merge(apps, found)
        if args.live or not args.evidence:
            _merge(apps, auto_detect())
        if not apps:
            sys.exit("      Nothing found. Pass the app's data folder: "
                     "python -m tracellm.cli <folder>")
    for app in list(PARSERS) + [a for a in apps if a not in PARSERS]:
        print(f"      {_label(app):<12} {apps[app] if app in apps else 'not found'}")
    if not images and (args.live or not args.evidence) and "openwebui" not in apps:
        print("      (Open WebUI's data folder was not found: open Docker Desktop so it can be "
              "asked, or name the folder, e.g. --live D:\\my-owui-folder)")

    # --- hash before ---
    print("[2/5] Fingerprinting evidence files (SHA-256) ...", end=" ", flush=True)
    hash_before = {}
    for app, folder in apps.items():
        for rel, h in hash_folder(folder, NOT_EVIDENCE.get(_base(app), ())).items():
            hash_before[f"{app}/{rel}"] = h
    print(f"{len(hash_before)} file(s)")

    # --- parse ---
    print("[3/5] Recovering chats, documents and events")
    records = image_records + run_parsers(apps, hash_before)

    # --- hash after ---
    print("[4/5] Fingerprinting again to prove nothing changed ...", end=" ", flush=True)
    hash_after = {}
    for app, folder in apps.items():
        for rel, h in hash_folder(folder, NOT_EVIDENCE.get(_base(app), ())).items():
            hash_after[f"{app}/{rel}"] = h
    differ = sorted(f for f in set(hash_before) | set(hash_after) if hash_before.get(f) != hash_after.get(f))
    print(f"all {len(hash_after)} unchanged" if not differ else f"WARNING: {len(differ)} file(s) differ")
    for f in differ:
        print(f"      changed: {f}")
    if differ:
        print("      TraceLLM only reads; a file changes like this when its app is still running "
              "and writing to it. Quit the app (also from the system tray) and run again.")

    # --- output ---
    print("[5/5] Writing report")
    with open(out / "hashes_before.json", "w") as f:
        json.dump(hash_before, f, indent=2)
    with open(out / "hashes_after.json", "w") as f:
        json.dump(hash_after, f, indent=2)

    write_csv(records, out / "timeline.csv")
    given = [str(Path(e).resolve()) for e in args.evidence]
    if args.live or not given:
        given.append("(this machine's default install locations)")
    meta = {"evidence": ", ".join(given),
            "apps": {app: str(Path(folder).resolve()) for app, folder in apps.items()}}
    write_html(records, hash_before, hash_after, out / "report.html", meta)

    print(f"\nFound {len(records)} record(s)")
    print("\n".join(_summary(records)))
    print(f"\n  Report    {(out / 'report.html').resolve()}")
    print(f"  Timeline  {(out / 'timeline.csv').resolve()}")
    print(f"  Hashes    {(out / 'hashes_before.json').resolve()}  (+ hashes_after.json)")


if __name__ == "__main__":
    main()
