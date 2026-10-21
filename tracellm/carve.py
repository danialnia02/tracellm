"""Raw carving of LanceDB fragments from a disk image. Owner: Danial.

File-system recovery (image.py) only finds files that still have a directory record. This
pass ignores the file system: every Lance data file ends in a 40-byte footer that states
where its own tables start, so the footer alone gives the exact start and length of the file.

    footer = column_meta_start, cmo_table_start, gbo_table_start (u64 each),
             num_gbo_tables, num_cmos (u32), major, minor (u16), magic b"LANC"
    file length = gbo_table_start + 16 * num_gbo_tables + 40      (verified on real fragments)

A candidate is accepted only if Lance itself can read it back, so stray "LANC" bytes in other
data never become records. Files already recovered live are skipped by SHA-256.

Limit: assumes the file sits in one contiguous run of clusters. A fragmented or partly
overwritten file fails the check and is not reported.
"""
import hashlib
import struct
import tempfile
from pathlib import Path

from tracellm.record import Record

MAGIC = b"LANC"
FOOTER = struct.Struct("<QQQIIHH4s")  # 40 bytes
SCAN = 16 << 20
MAX_LEN = 1 << 30


def footer_span(footer, magic_at):
    """Given the 40 footer bytes and where its magic starts, return (start, length) or None.

    Pure arithmetic on the bytes, no I/O, so it is directly testable.
    """
    cms, cmo, gbo, n_gbo, n_cmo, major, _minor, magic = FOOTER.unpack(footer)
    if magic != MAGIC or major != 0 or not 0 < n_gbo <= 64 or n_cmo > 65536:
        return None
    length = gbo + 16 * n_gbo + FOOTER.size
    if not cms < cmo < gbo < length <= MAX_LEN:
        return None
    start = magic_at + 4 - length
    return (start, length) if start >= 0 else None


def _candidates(img):
    """Yield (start, length) for every footer-shaped region in the image."""
    size, pos, carry = img.get_size(), 0, b""
    while pos < size:
        block = img.read(pos, min(SCAN, size - pos))
        data = carry + block
        base = pos - len(carry)
        i = data.find(MAGIC)
        while i != -1:
            at = base + i
            if at >= FOOTER.size - 4:
                span = footer_span(img.read(at + 4 - FOOTER.size, FOOTER.size), at)
                if span:
                    yield span
            i = data.find(MAGIC, i + 1)
        carry = data[-3:]
        pos += len(block)


def _read_rows(path):
    from lance.file import LanceFileReader
    return LanceFileReader(str(path)).read_all().to_table().to_pylist()


def carve(img, out_dir, known_hashes=frozenset()):
    """Carve Lance fragments out of an open pytsk3 image.

    known_hashes: SHA-256 of files already recovered live, to avoid re-reporting them.
    Returns [Record], one per chunk row, status deleted_recovered.
    """
    out_dir = Path(out_dir)
    seen, records = set(known_hashes), []
    for start, length in _candidates(img):
        data = img.read(start, length)
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        name = f"lance_{start:012x}.lance"
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / name
            probe.write_bytes(data)
            try:
                rows = _read_rows(probe)
            except Exception:
                continue  # footer-shaped bytes, not a readable Lance file
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / name).write_bytes(data)
        for row in rows:
            records.append(Record(
                timestamp=None,
                app="anythingllm",
                type="document_chunk",
                status="deleted_recovered",
                content=str(row.get("text") or ""),
                source_file=f"_carved/{name}",
                sha256=digest,
                details={"recovered_from": "raw carve",
                         "image_offset": start,
                         "fragment_bytes": length,
                         "title": row.get("title"),
                         "chunk_id": row.get("id")},
            ))
    return records


def _selftest():
    good = FOOTER.pack(100, 200, 300, 1, 4, 0, 3, MAGIC)
    # length = 300 + 16 + 40 = 356; magic starts at 1000 -> file starts at 1000 + 4 - 356
    assert footer_span(good, 1000) == (648, 356)
    assert footer_span(good, 100) is None  # would start before the image
    assert footer_span(FOOTER.pack(100, 200, 300, 1, 4, 0, 3, b"XXXX"), 1000) is None
    assert footer_span(FOOTER.pack(300, 200, 100, 1, 4, 0, 3, MAGIC), 1000) is None  # offsets disordered
    assert footer_span(FOOTER.pack(100, 200, 300, 0, 4, 0, 3, MAGIC), 1000) is None  # no global buffers
    assert footer_span(FOOTER.pack(100, 200, 300, 1, 4, 9, 3, MAGIC), 1000) is None  # unknown major
    print("selftest ok")


if __name__ == "__main__":
    import sys

    if "--selftest" in sys.argv:
        _selftest()
    elif len(sys.argv) > 2:
        import pytsk3
        recs = carve(pytsk3.Img_Info(sys.argv[1]), sys.argv[2])
        print(f"{len(recs)} chunk(s) carved")
    else:
        sys.exit("usage: python -m tracellm.carve <image> <out dir> | --selftest")
