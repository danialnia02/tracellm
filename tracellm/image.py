"""Disk-image intake: pull app data folders out of a .dd/.E01 image. Owner: Danial.

Two things come out of an image that a plain folder copy cannot give you:
  1. the app folders as they were on the suspect machine, including files the user deleted
  2. those deleted files, carved back from their file-system records, each hashed

Allocated files land under <dest>/<app>/ so the normal parsers run on them unchanged.
Deleted files land under <dest>/<app>/_deleted/ (path separators flattened) and are
reported as `deleted_recovered` records, so a recovered file is never mistaken for a live one.

Content whose file-system record is gone entirely is picked up by carve.py, which runs
after the file-system pass. On a TRIM-enabled SSD freed blocks are erased within seconds,
so expect this to work on virtual disks and spinning drives.
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from tracellm.detect import SIGNATURES
from tracellm.record import Record

MAX_DEPTH = 16
CHUNK = 1 << 20

# Folders that never hold user LLM data, skipped to keep the search walk bounded.
SKIP_DIRS = {
    "$badclus", "$extend", "$recycle.bin", "system volume information",
    "windows", "winnt", "program files", "program files (x86)", "$orphanfiles",
}

_FILE_SIG = {f: app for app, s in SIGNATURES.items() for f in s.get("files", [])}
_DIR_SIG = {d: app for app, s in SIGNATURES.items() for d in s.get("dirs", [])}


def app_hit(full_path, is_dir):
    """Does this path identify an app data folder? Returns (app, app_dir) or None.

    Pure path logic, no file system access, so it is directly testable.
    """
    full_path = full_path.rstrip("/") or "/"
    name = full_path.rsplit("/", 1)[-1]
    if not is_dir and name in _FILE_SIG:
        parent = full_path[: -len(name) - 1] or "/"
        return _FILE_SIG[name], parent
    if is_dir:
        for suffix, app in _DIR_SIG.items():
            if full_path.lower().endswith("/" + suffix.lower()):
                parent = full_path[: -len(suffix) - 1].rstrip("/") or "/"
                return app, parent
    return None


def _mangle(rel):
    """Flatten a relative path into one file name for the _deleted folder."""
    return rel.replace("/", "_").replace("\\", "_") or "unnamed"


def filesystems(img):
    """Yield (partition_offset_bytes, FS_Info) for every readable file system."""
    import pytsk3

    starts = [0]
    try:
        starts = [p.start * 512 for p in pytsk3.Volume_Info(img) if p.len > 2048]
    except OSError:
        pass  # no partition table: treat the image as one file system
    for offset in starts:
        try:
            yield offset, pytsk3.FS_Info(img, offset=offset)
        except OSError:
            continue


def _entries(fs, path):
    """Yield (name, entry, is_dir, allocated) for one directory, skipping . and .."""
    import pytsk3

    try:
        directory = fs.open_dir(path=path)
    except OSError:
        return
    for entry in directory:
        name_info, meta = entry.info.name, entry.info.meta
        if not name_info or not name_info.name:
            continue
        name = name_info.name.decode(errors="replace")
        if name in (".", ".."):
            continue
        is_dir = bool(meta and meta.type == pytsk3.TSK_FS_META_TYPE_DIR)
        allocated = bool(meta and int(meta.flags) & pytsk3.TSK_FS_META_FLAG_ALLOC)
        yield name, entry, is_dir, allocated


def find_app_dirs(fs):
    """Walk a file system looking for app data folders. Returns {app: path}."""
    found = {}
    stack = [("/", 0)]
    while stack:
        path, depth = stack.pop()
        for name, _entry, is_dir, _alloc in _entries(fs, path):
            full = f"{path.rstrip('/')}/{name}"
            hit = app_hit(full, is_dir)
            if hit:
                found.setdefault(hit[0], hit[1])
            if is_dir and depth < MAX_DEPTH and name.lower() not in SKIP_DIRS:
                stack.append((full, depth + 1))
    return found


def _save(entry, dest):
    """Copy one file out of the image. Returns (bytes_written, sha256) or None."""
    import pytsk3

    meta = entry.info.meta
    if not meta or meta.type != pytsk3.TSK_FS_META_TYPE_REG or not meta.size:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    written = 0
    try:
        with open(dest, "wb") as f:
            while written < meta.size:
                data = entry.read_random(written, min(CHUNK, meta.size - written))
                if not data:
                    break
                f.write(data)
                h.update(data)
                written += len(data)
    except OSError:
        if not written:
            dest.unlink(missing_ok=True)
            return None
    return written, h.hexdigest()


def _when(meta):
    for field in ("crtime", "mtime"):
        t = getattr(meta, field, 0)
        if t:
            return datetime.fromtimestamp(t, timezone.utc)
    return None


def _copy_tree(fs, app, app_dir, target, offset):
    """Copy an app folder out of the image. Returns (live_count, deleted_records)."""
    live, records = 0, []
    stack = [(app_dir, 0)]
    while stack:
        path, depth = stack.pop()
        for name, entry, is_dir, allocated in _entries(fs, path):
            full = f"{path.rstrip('/')}/{name}"
            rel = full[len(app_dir.rstrip("/")):].lstrip("/")
            if is_dir:
                if depth < MAX_DEPTH and allocated:
                    stack.append((full, depth + 1))
                continue
            if allocated:
                if _save(entry, target / rel):
                    live += 1
                continue
            out = target / "_deleted" / _mangle(rel)
            saved = _save(entry, out)
            if not saved:
                continue
            size, digest = saved
            records.append(Record(
                timestamp=_when(entry.info.meta),
                app=app,
                type="file",
                status="deleted_recovered",
                content=rel,
                source_file=f"_deleted/{_mangle(rel)}",
                sha256=digest,
                details={"recovered_from": "disk image",
                         "image_path": full,
                         "size": size,
                         "partition_offset": offset},
            ))
    return live, records


def _names(f):
    """[(parent inode, parent sequence, namespace, name)] from a record's $FILE_NAME attributes."""
    import pytsk3

    out = []
    for attr in f:
        if attr.info.type == pytsk3.TSK_FS_ATTR_TYPE_NTFS_FNAME:
            raw = f.read_random(0, attr.info.size, attr.info.type, attr.info.id)
            ref = int.from_bytes(raw[:8], "little")
            out.append((ref & 0xFFFFFFFFFFFF, ref >> 48, raw[65],
                        raw[66:66 + 2 * raw[64]].decode("utf-16-le", "replace")))
    return out


def _best_name(f):
    """The record's long name and its parent, or None. Prefers a non-DOS (8.3) name."""
    names = _names(f)
    if not names:
        return None
    parent, seq, _ns, name = min(names, key=lambda n: n[2] == 2)
    return parent, seq, name


def _dir_path(fs, inum, seq, cache):
    """Path of a directory record from its parent chain, or None if the chain is broken
    (a parent record that was reused no longer matches the sequence number stored in the child)."""
    import pytsk3

    if inum == 5:
        return ""
    if inum in cache:
        return cache[inum]
    cache[inum] = None  # also stops loops
    try:
        d = fs.open_meta(inum)
        meta = d.info.meta
        if (not meta or meta.type != pytsk3.TSK_FS_META_TYPE_DIR
                or not int(meta.flags) & pytsk3.TSK_FS_META_FLAG_ALLOC or meta.seq != seq):
            return None
        best = _best_name(d)
        up = best and _dir_path(fs, best[0], best[1], cache)
        cache[inum] = None if up is None else f"{up}/{best[2]}"
    except (OSError, IndexError):
        pass
    return cache[inum]


def _intact(path, rel):
    """True/False when the file's own format can be checked, None when it cannot.
    Freed space is often reused, and a record then reads back someone else's bytes."""
    name = rel.lower()
    try:
        if name.endswith(".json"):
            json.loads(path.read_bytes())
            return True
        if name.endswith(".lance"):
            from lance.file import LanceFileReader
            LanceFileReader(str(path)).read_all()
            return True
        if name.endswith((".db", ".sqlite", ".sqlite3")):
            return path.read_bytes()[:16] == b"SQLite format 3\x00"
    except Exception:
        return False
    return None


def _recover_unlinked(fs, app, app_dir, target, offset, have):
    """Deleted NTFS files whose directory entry is gone but whose file-table (MFT) record is not.

    A directory walk only lists deleted names while they linger in the directory index, so
    this scans the table itself and rebuilds each path from the parent references. Windows
    reuses freed records and clusters quickly, so the data is checked: a file whose format
    does not read back is reported as overwritten, with its name, size and times, but no content.
    """
    import pytsk3

    if not fs.info.ftype & pytsk3.TSK_FS_TYPE_NTFS_DETECT:
        return []
    records, cache = [], {}
    prefix = app_dir.rstrip("/") + "/"
    for inum in range(fs.info.first_inum, fs.info.last_inum + 1):
        try:
            f = fs.open_meta(inum)
            meta = f.info.meta
            if (not meta or int(meta.flags) & pytsk3.TSK_FS_META_FLAG_ALLOC
                    or meta.type != pytsk3.TSK_FS_META_TYPE_REG or not meta.size):
                continue
            best = _best_name(f)
            up = best and _dir_path(fs, best[0], best[1], cache)
        except (OSError, IndexError):
            continue
        if up is None or not f"{up}/{best[2]}".startswith(prefix):
            continue
        full = f"{up}/{best[2]}"
        if full in have:
            continue
        rel = full[len(prefix):]
        out = target / "_deleted" / _mangle(rel)
        saved = _save(f, out)
        ok = _intact(out, rel) if saved else False
        if saved and ok is False:
            out.unlink(missing_ok=True)
        kept = bool(saved) and ok is not False
        records.append(Record(
            timestamp=_when(meta),
            app=app,
            type="file",
            status="deleted_recovered",
            content=rel,
            source_file=f"_deleted/{_mangle(rel)}" if kept else "",
            sha256=saved[1] if kept else "",
            details={"recovered_from": "disk image (file table record)",
                     "image_path": full,
                     "size": meta.size,
                     "data": "intact" if ok else "unverified" if kept else "overwritten",
                     "partition_offset": offset},
        ))
    return records


def extract(image_path, dest):
    """Extract every app data folder from a disk image.

    Returns ({app: folder}, [Record]) — folders ready for the normal parsers, plus one
    record per deleted file recovered.
    """
    import pytsk3

    dest = Path(dest)
    img = pytsk3.Img_Info(str(image_path))
    apps, records = {}, []

    for offset, fs in filesystems(img):
        for app, app_dir in find_app_dirs(fs).items():
            if app in apps:
                continue  # first partition that holds the app wins
            target = dest / app
            live, recovered = _copy_tree(fs, app, app_dir, target, offset)
            recovered += _recover_unlinked(fs, app, app_dir, target, offset,
                                           {r.details["image_path"] for r in recovered})
            if not live and not recovered:
                continue
            apps[app] = target
            records.extend(recovered)
            print(f"  [{app}] {app_dir} (partition @ {offset}) "
                  f"-> {live} file(s), {len(recovered)} deleted recovered")

    from tracellm.carve import carve
    known = {hashlib.sha256(f.read_bytes()).hexdigest() for f in dest.rglob("*") if f.is_file()}
    carved = carve(img, dest / "_carved", known)
    print(f"  raw carve: {len(carved)} chunk(s) from fragments with no file record")
    records.extend(carved)

    return apps, records


def _selftest():
    assert app_hit("/Users/bob/AppData/Roaming/anythingllm-desktop/storage/anythingllm.db", False) \
        == ("anythingllm", "/Users/bob/AppData/Roaming/anythingllm-desktop/storage")
    assert app_hit("/data/webui.db", False) == ("openwebui", "/data")
    assert app_hit("/anythingllm.db", False) == ("anythingllm", "/")
    assert app_hit("/home/bob/.ollama/models/manifests", True) == ("ollama", "/home/bob/.ollama")
    assert app_hit("/home/bob/.ollama/models/manifests", False) is None
    assert app_hit("/anythingllm.db", True) is None
    assert app_hit("/etc/passwd", False) is None
    assert _mangle("vector-cache/abc.json") == "vector-cache_abc.json"
    print("selftest ok")


if __name__ == "__main__":
    import sys

    if "--selftest" in sys.argv:
        _selftest()
    elif len(sys.argv) > 2:
        apps, records = extract(sys.argv[1], sys.argv[2])
        print(f"{len(apps)} app(s), {len(records)} deleted file(s) recovered")
    else:
        sys.exit("usage: python -m tracellm.image <image> <dest> | --selftest")
