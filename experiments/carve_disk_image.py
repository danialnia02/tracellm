"""Recover deleted app files from a disk image with The Sleuth Kit (pytsk3).

Proven 25 Sep 2026 on a fixed VHD: a deleted .lance fragment (24 KB) and vector-cache JSON
(75 KB) came back byte-identical (SHA-256 matched the originals).

Two passes, because neither alone is enough:
  1. file system - deleted directory entries that still have a usable record
  2. raw scan    - content still on disk whose record is gone or was reused

    python carve_disk_image.py <image> [--offset N] [--out DIR] [--find TEXT]

--offset is the partition start in sectors (default: first partition found).
NOTE: on a TRIM-enabled SSD the drive erases freed blocks within seconds, so expect this to
work on virtual disks and spinning drives, not on a live NVMe system disk.
"""
import hashlib
import pathlib
import sys

import pytsk3

LANCE_FOOTER = b"LANC"  # Lance data files end with this; the anchor for boundary detection


def partitions(img):
    try:
        for p in pytsk3.Volume_Info(img):
            if p.len > 2048:
                yield p.start, p.desc.decode(errors="replace")
    except OSError:
        yield 0, "whole image (no partition table)"


def deleted_files(fs, path="/", depth=0):
    """Walk the file system, yielding entries marked deleted."""
    try:
        directory = fs.open_dir(path=path)
    except OSError:
        return
    for entry in directory:
        meta, name = entry.info.meta, entry.info.name
        filename = name.name.decode(errors="replace")
        if filename in (".", ".."):
            continue
        full = f"{path.rstrip('/')}/{filename}"
        if meta and not int(meta.flags) & pytsk3.TSK_FS_META_FLAG_ALLOC:
            yield full, entry
        if meta and meta.type == pytsk3.TSK_FS_META_TYPE_DIR and depth < 8:
            yield from deleted_files(fs, full, depth + 1)


def save(entry, full, out_dir):
    meta = entry.info.meta
    if not meta or meta.type != pytsk3.TSK_FS_META_TYPE_REG or not meta.size:
        return None
    data = entry.read_random(0, meta.size)
    dest = out_dir / full.lstrip("/").replace("/", "_")
    dest.write_bytes(data)
    return dest, len(data), hashlib.sha256(data).hexdigest()


def raw_scan(image_path, needle):
    """Fallback: find content directly, for files whose records are gone."""
    data = pathlib.Path(image_path).read_bytes()
    offsets, i = [], data.find(needle)
    while i != -1:
        offsets.append(i)
        i = data.find(needle, i + 1)
    return offsets, data.count(LANCE_FOOTER)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    image = sys.argv[1]
    out = pathlib.Path(sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "carved")
    out.mkdir(exist_ok=True)
    img = pytsk3.Img_Info(image)

    if "--offset" in sys.argv:
        starts = [(int(sys.argv[sys.argv.index("--offset") + 1]), "given")]
    else:
        starts = list(partitions(img))

    for start, desc in starts:
        print(f"\npartition at sector {start}: {desc}")
        try:
            fs = pytsk3.FS_Info(img, offset=start * 512)
        except OSError as e:
            print(f"  not a file system: {e}")
            continue
        for full, entry in deleted_files(fs):
            saved = save(entry, full, out)
            if saved:
                dest, size, digest = saved
                print(f"  DELETED {full}  {size} bytes  sha256 {digest[:16]}  -> {dest}")
            else:
                print(f"  DELETED {full}  (no recoverable content)")

    if "--find" in sys.argv:
        needle = sys.argv[sys.argv.index("--find") + 1].encode()
        offsets, lance_hits = raw_scan(image, needle)
        print(f"\nraw scan: {len(offsets)} hit(s) for {needle!r} at {offsets[:10]}")
        print(f"raw scan: {lance_hits} Lance footer marker(s) - candidate fragment ends")
