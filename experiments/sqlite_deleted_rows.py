"""Recover deleted rows from a SQLite file by decoding freelist pages directly.

Proven 25 Sep 2026: recovered all 4 chats of a thread deleted through the AnythingLLM UI,
with prompt, full response, createdAt and thread_id intact.

    python sqlite_deleted_rows.py <db file> <table>        e.g. anythingllm.db workspace_chats
    python sqlite_deleted_rows.py --selftest
"""
import pathlib
import sqlite3
import sys


def varint(b, i):
    """SQLite variable-length integer: 1-9 bytes, 7 bits each, high bit = continue."""
    v = 0
    for n in range(9):
        c = b[i + n]
        if n == 8:
            return (v << 8) | c, i + 9
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i + n + 1


def serial_len(t):
    """Bytes on disk for a serial type code (see SQLite file format, section 2.1)."""
    if t < 5:
        return (0, 1, 2, 3, 4)[t]
    if t == 5:
        return 6
    if t in (6, 7):
        return 8
    if t in (8, 9):
        return 0  # literal 0 / 1, stored in the type code itself
    return (t - 12) // 2


def decode_value(t, raw):
    if t in (8, 9):
        return t - 8
    if 1 <= t <= 6:
        return int.from_bytes(raw, "big", signed=True)
    if t >= 13 and t % 2:
        return raw.decode("utf-8", "replace")
    if t >= 12:
        return raw  # blob
    return None


def free_pages(db):
    """Follow the freelist trunk chain from the file header."""
    page_size = int.from_bytes(db[16:18], "big")
    pages, pg = set(), int.from_bytes(db[32:36], "big")
    while pg:
        base = (pg - 1) * page_size
        pages.add(pg)
        nxt = int.from_bytes(db[base:base + 4], "big")
        count = int.from_bytes(db[base + 4:base + 8], "big")
        for x in range(count):
            leaf = int.from_bytes(db[base + 8 + 4 * x:base + 12 + 4 * x], "big")
            if leaf:
                pages.add(leaf)
        pg = nxt
    return page_size, pages


def parse_cell(db, p, ncols):
    """Try to read a table-leaf cell at offset p. Returns (rowid, values) or None.

    Validation is what makes this usable: without the column-count and length checks,
    most candidate offsets decode into plausible-looking garbage.
    """
    try:
        payload_len, i = varint(db, p)
        rowid, i = varint(db, i)
        if not (50 < payload_len < 1_000_000):
            return None
        header_start = i
        header_len, j = varint(db, i)
        if not (2 < header_len < 200):
            return None
        types = []
        while j < header_start + header_len:
            t, j = varint(db, j)
            types.append(t)
        if len(types) != ncols:
            return None
        k, values = header_start + header_len, []
        for t in types:
            n = serial_len(t)
            values.append(decode_value(t, db[k:k + n]))
            k += n
        if k - header_start != payload_len:
            return None
        return rowid, values
    except (IndexError, TypeError):
        return None


def recover(db_path, table):
    cols = [r[1] for r in sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            .execute(f"pragma table_info({table})")]
    if not cols:
        sys.exit(f"table {table!r} not found")
    db = pathlib.Path(db_path).read_bytes()
    page_size, pages = free_pages(db)
    print(f"{table}: {len(cols)} columns | page size {page_size} | free pages {sorted(pages) or 'none'}")

    rows, seen = [], set()
    for pg in sorted(pages):
        start, end = (pg - 1) * page_size, pg * page_size
        p = start
        while p < end:
            hit = parse_cell(db, p, len(cols))
            if hit and hit[0] not in seen:
                seen.add(hit[0])
                rows.append((pg, hit[0], dict(zip(cols, hit[1]))))
                p += 4
            else:
                p += 1
    return rows


def selftest():
    assert varint(b"\x01", 0) == (1, 1)
    assert varint(b"\x81\x00", 0) == (128, 2)          # two-byte varint
    assert serial_len(0) == 0 and serial_len(6) == 8
    assert serial_len(13) == 0 and serial_len(21) == 4  # text: (t-12)//2
    assert decode_value(9, b"") == 1                    # literal 1, zero bytes on disk
    assert decode_value(21, b"abcd") == "abcd"
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif len(sys.argv) == 3:
        for page, rowid, row in recover(sys.argv[1], sys.argv[2]):
            print(f"\n-- page {page}, rowid {rowid}")
            for k, v in row.items():
                if v not in (None, ""):
                    print(f"   {k}: {str(v)[:100]}")
    else:
        sys.exit(__doc__)
