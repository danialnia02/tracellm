"""Recover really-deleted rows from a SQLite file (free pages). Owner: Emily.

When a row is deleted and its whole page is released, the page goes on the freelist with its
bytes untouched (unless `secure_delete` is on). This walks the freelist, tries to read a table
row starting at every byte, and keeps only candidates that survive strict checks:

  - the record header must declare exactly the table's column count
  - header length + the sizes of every declared value must equal the stated payload length

Without those checks most offsets decode into plausible-looking garbage (3 of 4 hits were
misaligned in our first naive scan). Rows too big for one page spill into overflow pages;
those are followed, so long replies with source chunks come back whole.

Limits: freelist pages only. Rows left in free blocks inside a live page, and rows in a WAL,
are not read. A freed page is handed to the next write, so recover soon after the delete.
Rows under MIN_PAYLOAD bytes are skipped; tiny payloads give too many false hits.
"""
import sqlite3
import struct
import tempfile
from pathlib import Path

MIN_PAYLOAD = 50
MAX_PAYLOAD = 1_000_000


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
    """Bytes on disk for a serial type code (SQLite file format, section 2.1)."""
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
    if t == 7:
        return struct.unpack(">d", raw)[0]
    if 1 <= t <= 6:
        return int.from_bytes(raw, "big", signed=True)
    if t >= 13 and t % 2:
        return raw.decode("utf-8", "replace")
    if t >= 12:
        return bytes(raw)
    return None


def free_pages(db):
    """Follow the freelist trunk chain from the file header. Returns (page_size, reserved, set)."""
    page_size = int.from_bytes(db[16:18], "big")
    if page_size == 1:
        page_size = 65536
    reserved = db[20]
    total = len(db) // page_size
    pages, pg = set(), int.from_bytes(db[32:36], "big")
    while pg and pg <= total and pg not in pages:
        base = (pg - 1) * page_size
        pages.add(pg)
        nxt = int.from_bytes(db[base:base + 4], "big")
        count = int.from_bytes(db[base + 4:base + 8], "big")
        for x in range(min(count, page_size // 4 - 2)):
            leaf = int.from_bytes(db[base + 8 + 4 * x:base + 12 + 4 * x], "big")
            if 0 < leaf <= total:
                pages.add(leaf)
        pg = nxt
    return page_size, reserved, pages


def local_size(payload_len, usable):
    """Bytes of a table-leaf payload stored in the cell itself; the rest is in overflow pages."""
    x = usable - 35
    if payload_len <= x:
        return payload_len
    m = ((usable - 12) * 32 // 255) - 23
    k = m + ((payload_len - m) % (usable - 4))
    return k if k <= x else m


def parse_cell(db, p, ncols, page_size, usable):
    """Try to read a table-leaf cell at offset p.

    Returns (rowid, values, cell_bytes) or None. All validation happens before overflow pages
    are touched, so the common failure costs only a few byte reads.
    """
    try:
        payload_len, i = varint(db, p)
        rowid, i = varint(db, i)
        if not MIN_PAYLOAD <= payload_len <= MAX_PAYLOAD:
            return None
        header_len, j = varint(db, i)
        if not 2 < header_len < 200:
            return None
        types, end = [], i + header_len
        while j < end:
            t, j = varint(db, j)
            types.append(t)
        if len(types) != ncols or j != end:
            return None
        if header_len + sum(serial_len(t) for t in types) != payload_len:
            return None

        n_local = local_size(payload_len, usable)
        payload = bytearray(db[i:i + n_local])
        cell_bytes = (i - p) + n_local
        if n_local < payload_len:
            ptr = int.from_bytes(db[i + n_local:i + n_local + 4], "big")
            cell_bytes += 4
            pages_total = len(db) // page_size
            while len(payload) < payload_len:
                if not 0 < ptr <= pages_total:
                    return None  # chain broken or page reused: row incomplete
                base = (ptr - 1) * page_size
                take = min(payload_len - len(payload), usable - 4)
                payload += db[base + 4:base + 4 + take]
                ptr = int.from_bytes(db[base:base + 4], "big")
        if len(payload) != payload_len:
            return None

        k, values = header_len, []
        for t in types:
            n = serial_len(t)
            values.append(decode_value(t, payload[k:k + n]))
            k += n
        return rowid, values, cell_bytes
    except (IndexError, TypeError, struct.error):
        return None


def _tables(con):
    """{table: (columns, rowid_alias_column_or_None)} for ordinary rowid tables."""
    out = {}
    for name, sql in con.execute("select name, sql from sqlite_master where type='table'"):
        if name.startswith("sqlite_") or (sql or "").upper().startswith("CREATE VIRTUAL"):
            continue
        info = con.execute(f'pragma table_info("{name}")').fetchall()
        pks = [r for r in info if r[5]]
        alias = pks[0][1] if len(pks) == 1 and pks[0][2].upper() == "INTEGER" else None
        out[name] = ([r[1] for r in info], alias)
    return out


def recover(db_path, tables=None):
    """Return deleted rows found on free pages of db_path.

    Each result: {"table", "rowid", "page", "where": "freelist", "values": {column: value}}.
    Rows identical to a row still in the table are dropped, so only deleted data comes back.
    Pass tables=[...] to restrict the search; with none, every table is tried and a cell that
    fits two tables with the same column count is reported for both.
    """
    db = Path(db_path).read_bytes()
    page_size, reserved, pages = free_pages(db)
    usable = page_size - reserved
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    schema = _tables(con)
    results = []
    for table, (cols, alias) in schema.items():
        if tables and table not in tables:
            continue
        live = {tuple(r) for r in con.execute(f'select * from "{table}"')}
        seen = set()
        for pg in sorted(pages):
            p, end = (pg - 1) * page_size, pg * page_size
            while p < end:
                hit = parse_cell(db, p, len(cols), page_size, usable)
                if not hit:
                    p += 1
                    continue
                rowid, values, size = hit
                p += size
                if alias:
                    values[cols.index(alias)] = rowid
                if rowid in seen or tuple(values) in live:
                    continue
                seen.add(rowid)
                results.append({"table": table, "rowid": rowid, "page": pg,
                                "where": "freelist", "values": dict(zip(cols, values))})
    con.close()
    return results


def _selftest():
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "t.db")
        con = sqlite3.connect(path)
        con.execute("pragma secure_delete=off")
        con.execute("create table chats (id integer primary key autoincrement, thread int, "
                    "prompt text, response text, score real, include int)")
        rows = [(i, 1, f"question number {i} " + "q" * 30, f"answer {i} " + "a" * 2500, 0.5, 1)
                for i in range(1, 6)]
        rows.append((6, 2, "long question " + "q" * 30, "long answer " + "x" * 9000, 0.25, 1))
        con.executemany("insert into chats values (?,?,?,?,?,?)", rows)
        keep = (7, 3, "kept question " + "k" * 30, "kept answer " + "k" * 2500, 1.0, 1)
        con.execute("insert into chats values (?,?,?,?,?,?)", keep)
        con.commit()
        con.execute("delete from chats where id < 7")
        con.commit()
        assert con.execute("pragma freelist_count").fetchone()[0] > 0
        con.close()

        found = {r["rowid"]: r["values"] for r in recover(path, ["chats"])}
        for i, thread, prompt, response, score, include in rows:
            got = found.get(i)
            assert got, f"row {i} not recovered"
            assert (got["id"], got["thread"], got["prompt"], got["response"], got["score"],
                    got["include"]) == (i, thread, prompt, response, score, include), i
        assert 7 not in found, "live row must not be reported as deleted"
    assert varint(b"\x81\x00", 0) == (128, 2)
    assert local_size(100, 4096) == 100
    assert local_size(9000, 4096) < 4061
    print(f"selftest ok ({len(rows)} deleted rows recovered, one via overflow pages)")


if __name__ == "__main__":
    import sys

    if "--selftest" in sys.argv:
        _selftest()
    elif len(sys.argv) >= 2:
        for r in recover(sys.argv[1], sys.argv[2:] or None):
            print(f"\n-- {r['table']} rowid {r['rowid']} (page {r['page']}, {r['where']})")
            for k, v in r["values"].items():
                if v not in (None, ""):
                    print(f"   {k}: {str(v)[:100]}")
    else:
        sys.exit("usage: python -m tracellm.recovery.sqlite_deleted <db> [table ...] | --selftest")
