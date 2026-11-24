"""Recover really-deleted rows from a SQLite file (free pages). Owner: Emily.

When a row is deleted and its whole page is released, the page goes on the freelist with its
bytes untouched (unless `secure_delete` is on). This walks the freelist, tries to read a table
row starting at every byte, and keeps only candidates that survive strict checks:

  - the record header must declare exactly the table's column count
  - header length + the sizes of every declared value must equal the stated payload length

Without those checks most offsets decode into plausible-looking garbage (3 of 4 hits were
misaligned in our first naive scan). Rows too big for one page spill into overflow pages;
those are followed, so long replies with source chunks come back whole.

Where it looks: whole freelist pages, and the unused space inside live table pages (the gap
above the cell area, and free blocks). Deleting a cell in a live page overwrites its first 4
bytes with a free-block header, which wipes the rowid; parse_headless rebuilds such a row
from its record header and accepts it only if that header's size matches the cell exactly.
If a later write landed on a row's tail, the part that survives is returned as `partial`.

Limits: rows in a WAL are not read, nor cells merged into a larger free block (the size test
fails). Freed space is handed to the next write, so recover soon after the delete. Rows under
MIN_PAYLOAD bytes are skipped; tiny payloads give too many false hits.
"""
import sqlite3

from tracellm import sqlite_ro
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


def parse_cell(db, p, ncols, page_size, usable, limit=None, min_payload=MIN_PAYLOAD):
    """Try to read a table-leaf cell at offset p.

    Returns (rowid, values, cell_bytes, partial) or None. All validation happens before
    overflow pages are touched, so the common failure costs only a few byte reads.
    If the cell runs past `limit` (a later write landed on its tail but its head survived),
    the part before `limit` is returned as a partial row.
    """
    try:
        payload_len, i = varint(db, p)
        rowid, i = varint(db, i)
        if not min_payload <= payload_len <= MAX_PAYLOAD:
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
        used = n_local + (4 if n_local < payload_len else 0)
        if limit is not None and i + used > limit:
            if limit - i < header_len:
                return None
            return rowid, _partial(db, i, limit - i, b"", header_len, types), limit - p, True

        got = _values(db, i, b"", payload_len, header_len, types, page_size, usable)
        return got and (rowid, got[0], (i - p) + got[1], got[2])
    except (IndexError, TypeError, struct.error):
        return None


def _values(db, i, lead, payload_len, header_len, types, page_size, usable):
    """Decode a cell's column values. The payload starts at db[i], after `lead` (bytes that
    were lost and are put back). Follows overflow pages. Returns (values, bytes read from i,
    partial). If the chain breaks (a page was reused, or a freelist trunk page lost its link)
    the row is still valid, so what the cell and the intact pages hold comes back as partial."""
    n_local = local_size(payload_len, usable)
    used = n_local - len(lead)
    payload = bytearray(lead) + db[i:i + used]
    if n_local < payload_len:
        ptr = int.from_bytes(db[i + used:i + used + 4], "big")
        used += 4
        pages_total = len(db) // page_size
        while len(payload) < payload_len:
            if not 0 < ptr <= pages_total:
                break
            base = (ptr - 1) * page_size
            take = min(payload_len - len(payload), usable - 4)
            payload += db[base + 4:base + 4 + take]
            ptr = int.from_bytes(db[base:base + 4], "big")
    if len(payload) != payload_len:
        return _decode_prefix(payload, header_len, types), used, True
    k, values = header_len, []
    for t in types:
        n = serial_len(t)
        values.append(decode_value(t, payload[k:k + n]))
        k += n
    return values, used, False


def _partial(db, q, avail, lead, header_len, types):
    """Decode what is left of a cell whose tail was overwritten: only the first `avail` bytes
    from db[q] are still the deleted row's."""
    return _decode_prefix(bytes(lead) + db[q:q + avail], header_len, types)


def _decode_prefix(payload, header_len, types):
    """Decode the columns that fit in `payload`. Cut-off text is kept, later columns are None."""
    k, values = header_len, []
    for t in types:
        n = serial_len(t)
        if k >= len(payload):
            values.append(None)
        elif k + n > len(payload):
            values.append(payload[k:].decode("utf-8", "replace") if t >= 13 and t % 2 else None)
        else:
            values.append(decode_value(t, payload[k:k + n]))
        k += n
    return values


def parse_headless(db, q, ncols, alias_at, page_size, usable, end=None, min_payload=MIN_PAYLOAD):
    """Try to read a cell whose first bytes were overwritten by a free-block header.

    Deleting a cell in the middle of a page puts a 4-byte header (next block, size) over its
    start: the payload length, the rowid, and often the header length. The rest is intact, and
    the lost payload length is just header length + the sizes the header declares. Tries q as
    the header-length byte, then q as the first column type with the header-length byte lost.
    The free-block header in front must state exactly this cell's size, which rules out nearly
    every false hit. When neighbouring cells are deleted SQLite merges them into one larger free
    block, and the header then states more than this cell's size. Such a cell is still read
    when the rest of the block is itself a freed cell: either its own old free-block header is
    there and accounts for exactly the bytes left over, or a whole cell starts there.

    If a later write landed on the cell's tail (it runs past `end`), what is left is returned
    as a partial row. Returns (values, bytes_read, partial) or None. The rowid is gone for
    good, so it is not returned.
    """
    for lost in (0, 1):
        try:
            if lost:
                j, hdr_end = q, None
            else:
                header_len, j = varint(db, q)
                if not 2 < header_len < 200:
                    continue
                hdr_end = q + header_len
            types = []
            while len(types) < ncols and (hdr_end is None or j < hdr_end):
                t, j = varint(db, j)
                types.append(t)
            if len(types) != ncols or (hdr_end is not None and j != hdr_end):
                continue
            if lost:
                header_len = j - q + 1
            if (alias_at is not None and types[alias_at] != 0) or 10 in types or 11 in types:
                continue
            payload_len = header_len + sum(serial_len(t) for t in types)
            if not min_payload <= payload_len <= MAX_PAYLOAD:
                continue
            lead = bytes([header_len]) if lost else b""
            n_local = local_size(payload_len, usable)
            used = n_local - len(lead) + (4 if n_local < payload_len else 0)
            # the 4 bytes in front are the free-block header; its size is this cell's length
            block = int.from_bytes(db[q - 2:q], "big")
            if block != 4 + used:
                # merged with the freed cell(s) after it: the bytes left over must be one
                rest, nxt = block - (4 + used), q + used
                if rest < 4 or (end is not None and nxt + 4 > end):
                    continue
                chained = int.from_bytes(db[nxt + 2:nxt + 4], "big") == rest
                if not chained and parse_cell(db, nxt, ncols, page_size, usable, end, min_payload) is None:
                    continue
            if end is None or q + used <= end:
                return _values(db, q, lead, payload_len, header_len, types, page_size, usable)
            elif end - q >= header_len - len(lead):
                return _partial(db, q, end - q, lead, header_len, types), used, True
        except (IndexError, TypeError, struct.error):
            continue
    return None


def _cell_starts(db, o, counts, usable, end):
    """Is there a table cell starting at offset o? Structure only: a payload length, a rowid
    and a record header whose column count is one this database uses and whose declared sizes
    add up to exactly the payload length, all inside the region."""
    try:
        payload_len, i = varint(db, o)
        _, i = varint(db, i)
        if not 4 <= payload_len <= MAX_PAYLOAD:
            return False
        header_len, j = varint(db, i)
        if not 2 <= header_len < 200:
            return False
        types, stop = [], i + header_len
        while j < stop:
            t, j = varint(db, j)
            types.append(t)
        if j != stop or len(types) not in counts or 10 in types or 11 in types:
            return False
        if header_len + sum(serial_len(t) for t in types) != payload_len:
            return False
        n_local = local_size(payload_len, usable)
        return i + n_local + (4 if n_local < payload_len else 0) <= end
    except (IndexError, TypeError, struct.error):
        return False


def _overwritten_from(db, p, size, counts, usable, end, headless=None):
    """Offset inside the cell at [p, p+size) where a later row begins, or None.

    A deleted row's space is reused piecemeal: a newer row can start anywhere inside it, even on
    its last byte, and what it overwrote still decodes (a number just comes out different).
    The newer row gives itself away because its own start is intact, so a cell that starts
    inside this one means every byte from there on is no longer this row's. If that newer row was
    deleted too, a 4-byte free-block header covers its start: `headless` = (ncols, alias_at,
    page_size) then lets a headless read of the bytes after such a header count as a start."""
    for o in range(p + 1, p + size):
        if _cell_starts(db, o, counts, usable, end):
            return o
        if headless:
            nxt, size_field = int.from_bytes(db[o:o + 2], "big"), int.from_bytes(db[o + 2:o + 4], "big")
            # a real free-block header: the next block is 0 or starts after this one ends, and its size is
            # exactly the length of the cell behind it
            if size_field >= 8 and (nxt == 0 or o % headless[2] + size_field <= nxt < headless[2]):
                got = parse_headless(db, o + 4, headless[0], headless[1], headless[2], usable, end)
                if got and not got[2] and got[1] + 4 == size_field:
                    return o
    return None


def _tables(con):
    """{table: (columns, rowid_alias_column_or_None, [(declared type, not null)])} for
    ordinary rowid tables."""
    out = {}
    for name, sql in con.execute("select name, sql from sqlite_master where type='table'"):
        if name.startswith("sqlite_") or (sql or "").upper().startswith("CREATE VIRTUAL"):
            continue
        info = con.execute(f'pragma table_info("{name}")').fetchall()
        pks = [r for r in info if r[5]]
        alias = pks[0][1] if len(pks) == 1 and pks[0][2].upper() == "INTEGER" else None
        out[name] = ([r[1] for r in info], alias, [((r[2] or "").upper(), bool(r[3])) for r in info])
    return out


def _fits(values, decls, alias_at, partial):
    """Do the decoded values fit the column declarations?

    SQLite would accept any value in any column, but the apps we read always write the
    declared type, so a TEXT column holding a blob or a NOT NULL column holding NULL means
    the bytes were never a row of this table. Columns lost from a partial row may be NULL.
    """
    for n, (v, (decl, notnull)) in enumerate(zip(values, decls)):
        if v is None:
            if notnull and n != alias_at and not partial:
                return False
            continue
        if "INT" in decl or decl == "BOOLEAN":
            ok = isinstance(v, int)
        elif any(k in decl for k in ("CHAR", "CLOB", "TEXT")):
            ok = isinstance(v, str)
        elif any(k in decl for k in ("REAL", "FLOA", "DOUB")):
            ok = isinstance(v, (int, float))
        else:
            ok = True  # BLOB, DATETIME, NUMERIC...: no fixed storage class
        if not ok:
            return False
    return True


_JUNK = set(range(0, 9)) | {11, 12} | set(range(14, 32)) | {0x7F, 0xFFFD}
# the bytes that start the overwriting row (its length, rowid and column types) are often
# ordinary letters before the first control character, so the cut goes back this far, to the
# last space within it when there is one
_BACKOFF = 16


def _mark_damage(hit, cols):
    """A deleted row whose bytes were partly overwritten by a later row can still parse as a
    row: its text then holds the binary bytes of the other row (NUL and other control
    characters, or bytes that are not valid text). From the first such column on, the row is not
    trusted: that text is cut where the junk starts, the columns after it are dropped (their
    bytes belong to the other row), and the row is marked partial, naming that column."""
    for n, col in enumerate(cols):
        v = hit["values"].get(col)
        if not isinstance(v, str):
            continue
        bad = next((i for i, ch in enumerate(v) if ord(ch) in _JUNK), None)
        if bad is None:
            continue
        cut = max(0, bad - _BACKOFF)
        space = v.rfind(" ", cut, bad)
        cut = space if space > 0 else cut
        hit["values"][col] = v[:cut].rstrip() or None
        for later in cols[n + 1:]:
            hit["values"][later] = None
        hit["partial"] = True
        hit["damaged_from"] = col
        return hit
    return hit


def _completeness(hit):
    """Rank two copies of one row: a whole row beats a partial one, then more text wins."""
    return (not hit["partial"],
            sum(len(v) for v in hit["values"].values() if isinstance(v, (str, bytes))))


def _text(values):
    return tuple(v for v in values if isinstance(v, (str, bytes)))


def unused_regions(db, page_size, free):
    """Yield (page, start, end, where) for every byte range that holds no live data.

    Whole freelist pages, plus inside each live table-leaf page the gap between the cell
    pointer array and the cell area, and the free blocks. SQLite does not clear these, so a
    deleted row often survives intact there (the newest cell sits at the low end of the area
    and leaves its bytes in the gap when it is deleted).
    """
    total = len(db) // page_size
    # a freelist trunk page starts with the list of free pages SQLite wrote over the old
    # contents: only the bytes after that list are leftovers
    trunk_used, pg = {}, int.from_bytes(db[32:36], "big")
    while pg and pg <= total and pg not in trunk_used:
        base = (pg - 1) * page_size
        count = int.from_bytes(db[base + 4:base + 8], "big")
        trunk_used[pg] = 8 + 4 * min(count, page_size // 4 - 2)
        pg = int.from_bytes(db[base:base + 4], "big")
    for pg in range(1, total + 1):
        base = (pg - 1) * page_size
        if pg in free:
            yield pg, base + trunk_used.get(pg, 0), base + page_size, "freelist"
            continue
        h = base + (100 if pg == 1 else 0)
        if db[h] != 0x0D:
            continue
        n = int.from_bytes(db[h + 3:h + 5], "big")
        content = int.from_bytes(db[h + 5:h + 7], "big") or 65536
        if h + 8 + 2 * n < base + content <= base + page_size:
            yield pg, h + 8 + 2 * n, base + content, "free space"
        fb = int.from_bytes(db[h + 1:h + 3], "big")
        for _ in range(page_size // 4):
            size = int.from_bytes(db[base + fb + 2:base + fb + 4], "big") if fb else 0
            if not 4 <= size <= page_size - fb:
                break
            yield pg, base + fb, base + fb + size, "free space"
            fb = int.from_bytes(db[base + fb:base + fb + 2], "big")


WAL_MAGIC = (0x377F0682, 0x377F0683)


def _wal_frames(path, page_size):
    """Every page image saved in a WAL file, in file order: [(page number, bytes, current)].

    `current` is False for frames left over from before the last checkpoint reset. They carry
    the previous salt but are still in the file, and they are older versions of their pages."""
    wal = Path(path).read_bytes()
    if len(wal) < 32 or int.from_bytes(wal[:4], "big") not in WAL_MAGIC:
        return []
    salt, frame = wal[16:24], 24 + page_size
    out = []
    for off in range(32, len(wal) - frame + 1, frame):
        pgno = int.from_bytes(wal[off:off + 4], "big")
        if pgno:
            out.append((pgno, wal[off + 24:off + frame], wal[off + 8:off + 16] == salt))
    return out


def _merged(db_path):
    """The database as SQLite sees it (main file with the current WAL frames laid over it), the
    page size, and every older version of a page, oldest first: [(label, page number, bytes)].
    Older means stale WAL frames, then the main file's pages, then the current WAL frames.
    With no WAL there is no history and the list is empty."""
    main = Path(db_path).read_bytes()
    page_size = int.from_bytes(main[16:18], "big")
    page_size = 65536 if page_size == 1 else page_size
    wal = Path(f"{db_path}-wal")
    frames = _wal_frames(wal, page_size) if wal.is_file() else []
    if not frames:
        return main, page_size, []
    main_pages = [main[i:i + page_size] for i in range(0, len(main) - page_size + 1, page_size)]
    pages = list(main_pages)
    for pgno, data, current in frames:
        if current:
            pages.extend([bytes(page_size)] * (pgno - len(pages)))
            pages[pgno - 1] = data
    versions = [("stale WAL frame %d" % k, g, d) for k, (g, d, c) in enumerate(frames) if not c]
    versions += [("main file", n + 1, d) for n, d in enumerate(main_pages)]
    versions += [("WAL frame %d" % k, g, d) for k, (g, d, c) in enumerate(frames) if c]
    return b"".join(pages), page_size, versions


def recover(db_path, tables=None, min_payload=MIN_PAYLOAD):
    """Return deleted rows found in unused space of db_path (see unused_regions), and, when the
    database has a WAL, in the older versions of its pages (see _merged): a row that was in an
    older version of a page but is not in the database any more was deleted, and the older
    version still holds it whole, with its rowid.

    Each result: {"table", "rowid" (None when the cell's head was overwritten), "page",
    "where": "freelist" | "free space", "partial" (a later write overwrote the row's tail),
    "values": {column: value}}. Rows identical to a live row are dropped, and so are older
    copies of a row that still exists (same rowid), so only deleted data comes back.
    Pass tables=[...] to restrict the search; with none, every table is tried and a cell that
    fits two tables with the same column count is reported for both.
    Pass a lower min_payload only for a table whose rows the caller can check itself (a tiny
    row matches by chance far more often than a long one).
    """
    db, page_size, versions = _merged(db_path)
    _, reserved, pages = free_pages(db)
    usable = page_size - reserved
    regions = list(unused_regions(db, page_size, pages))
    # older leaf-page versions are parsed in place, appended after the current database
    old, seen_pages = [], set()
    for label, pgno, data in versions:
        if data[0] == 0x0D and data not in seen_pages:  # page 1 keeps its type byte at 100
            seen_pages.add(data)
            old.append((label, pgno, data))
    pool = db + b"".join(d for _, _, d in old)
    con = sqlite_ro.connect(db_path)  # never writes side files into the evidence folder
    schema = _tables(con)
    results = []
    counts = {len(c) for c, _, _ in schema.values()}
    for table, (cols, alias, decls) in schema.items():
        if tables and table not in tables:
            continue
        live = {tuple(r) for r in con.execute(f'select * from "{table}"')}
        live_ids = {r[0] for r in con.execute(f'select rowid from "{table}"')}
        live_text = {_text(r) for r in live}
        alias_at = cols.index(alias) if alias else None
        seen, found = {}, []  # row key -> index in found
        for pg, p, end, where in regions:
            while p < end:
                hit = parse_cell(pool, p, len(cols), page_size, usable, end, min_payload)
                rowid, partial = (hit[0], hit[3]) if hit else (None, False)
                # a cell cut off at `end` is only a fallback: a headless read may fit better
                cut = hit if partial else None
                if rowid is None or cut:
                    hit = parse_headless(pool, p, len(cols), alias_at, page_size, usable, end, min_payload)
                    if hit:
                        rowid, partial, cut = None, hit[2], None
                        hit = (None, *hit[:2])
                    elif cut:
                        hit = cut
                    else:
                        p += 1
                        continue
                values, size = hit[1], hit[2]
                if not partial and not cut:
                    over = _overwritten_from(pool, p, size, counts, usable, end,
                                             (len(cols), alias_at, page_size))
                    if over is not None:
                        # read again, trusting only the bytes before the later row
                        if rowid is not None:
                            redo = parse_cell(pool, p, len(cols), page_size, usable, over, min_payload)
                            redo = redo and (redo[1], redo[3])
                        else:
                            redo = parse_headless(pool, p, len(cols), alias_at, page_size, usable, over, min_payload)
                            redo = redo and (redo[0], redo[2])
                        if not redo or not redo[1]:
                            p = over  # nothing of this row can be trusted; go on at the later row
                            continue
                        values, partial, size = redo[0], True, over - p
                if cut:
                    # its claimed length reaches past `end`, so it says nothing about the bytes
                    # in between: other rows may still start inside it
                    size = 1
                if alias:
                    values[alias_at] = rowid
                if not _fits(values, decls, alias_at, partial):
                    p += 1  # not a row of this table: keep scanning from the next byte
                    continue
                p += size
                if (rowid is None or partial) and \
                        not any(isinstance(v, str) and v.strip("\x00") for v in values):
                    continue  # a headless or cut-off "row" with no real text is not evidence
                # without a rowid, an older copy of a live row is recognised by its text
                key = rowid if rowid is not None else _text(values)
                if rowid in live_ids or tuple(values) in live \
                        or (rowid is None and _text(values) in live_text):
                    continue
                hit = _mark_damage({"table": table, "rowid": rowid, "page": pg, "where": where,
                                    "partial": partial, "values": dict(zip(cols, values))}, cols)
                if key in seen:
                    # the same row can survive more than once; keep the most complete copy
                    n = seen[key]
                    if _completeness(hit) > _completeness(found[n]):
                        found[n] = hit
                    continue
                seen[key] = len(found)
                found.append(hit)
        history = {}  # rowid -> row; oldest version first, so the newest one before the delete wins
        for n, (label, pgno, _) in enumerate(old):
            start = len(db) + n * page_size
            cells = int.from_bytes(pool[start + 3:start + 5], "big")
            for k in range(min(cells, page_size // 2)):
                ptr = int.from_bytes(pool[start + 8 + 2 * k:start + 10 + 2 * k], "big")
                if not 8 + 2 * cells <= ptr < page_size:
                    continue
                hit = parse_cell(pool, start + ptr, len(cols), page_size, usable)
                if not hit or ptr + hit[2] > page_size:
                    continue
                rowid, values, _, partial = hit
                if alias:
                    values[alias_at] = rowid
                if rowid in live_ids or tuple(values) in live:
                    continue
                if partial and rowid in history and not history[rowid]["partial"]:
                    continue  # keep the complete copy
                history[rowid] = _mark_damage({"table": table, "rowid": rowid, "page": pgno,
                                               "where": f"earlier page version ({label})", "partial": partial,
                                               "values": dict(zip(cols, values))}, cols)
        found = list(history.values()) + [r for r in found if r["rowid"] not in history]
        # a headless copy of a row already recovered with its rowid is the same row
        with_id = {_text(list(r["values"].values())) for r in found if r["rowid"] is not None}
        results += [r for r in found if r["rowid"] is not None
                    or _text(list(r["values"].values())) not in with_id]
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
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "g.db")
        con = sqlite3.connect(path)
        con.execute("pragma secure_delete=off")  # some builds (Ubuntu) default to on
        con.execute("create table t (id integer primary key, a text, b text)")
        for i in range(1, 5):
            con.execute("insert into t values (?,?,?)", (i, f"first {i} " + "p" * 60, "q" * 300))
        con.commit()
        con.execute("delete from t where id = 4")  # newest cell: its bytes stay in the page's gap
        con.commit()
        con.close()
        [row] = recover(path, ["t"])
        assert row["values"]["a"] == "first 4 " + "p" * 60 and row["values"]["b"] == "q" * 300, row
        assert not row["partial"], row
    # Whether SQLite overwrites a deleted cell's head, and where it puts the next cell, differs
    # between versions, so the damaged-head cases are built by hand instead of by SQLite.
    def enc(n):  # varint for 0 <= n < 16384
        return bytes([n]) if n < 128 else bytes([0x80 | n >> 7, n & 0x7F])

    a, b = b"first 4 " + b"p" * 60, b"q" * 300
    header = b"".join(enc(t) for t in (0, 2 * len(a) + 13, 2 * len(b) + 13))
    payload_len = len(header) + 1 + len(a) + len(b)
    # a free-block header (next block, size) over the cell's first 4 bytes; header length lost
    page = bytes(100) + (0).to_bytes(2, "big") + (3 + payload_len).to_bytes(2, "big") + header + a + b
    q = 104
    values, _, partial = parse_headless(page, q, 3, 0, 4096, 4096)
    assert values == [None, a.decode(), b.decode()] and not partial, values
    # a later write over the tail: the region ends inside column b
    cut = q + len(header) + len(a) + 32
    values, _, partial = parse_headless(page, q, 3, 0, 4096, 4096, end=cut)
    assert partial and values[1] == a.decode() and values[2] == "q" * 32, values
    assert varint(b"\x81\x00", 0) == (128, 2)
    assert local_size(100, 4096) == 100
    assert local_size(9000, 4096) < 4061
    checked = _selftest_overwrite()
    print(f"selftest ok ({len(rows)} deleted rows recovered, one via overflow pages; "
          f"{checked} rows recovered after new rows were written over deleted ones, none wrong)")


def _selftest_overwrite(seeds=range(40)):
    """Rows are written, some deleted, new rows written on top, more deleted, as an app in use
    does. Every row that comes back must be exactly a row that was written, or be marked
    partial with every value it still shows taken from one written row. A value that was never
    written (bytes of a later row read as this row's) is a failure. Seeds 37 and others here
    are ones that failed before the check for a later row starting inside a recovered row."""
    import random
    import shutil

    words = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike".split()
    cols = ["id", "docId", "filename", "docpath", "workspaceId", "metadata", "createdAt"]
    checked = 0
    for seed in list(seeds) + [117, 164, 188, 449, 957]:
        for wal in (False, True):
            rng = random.Random(seed)
            text = lambda lo, hi: " ".join(rng.choice(words) for _ in range(rng.randint(lo, hi)))
            folder = tempfile.mkdtemp(prefix="tracellm-selftest-")
            path = str(Path(folder) / "t.db")
            db = sqlite3.connect(path)
            db.execute("PRAGMA secure_delete=OFF")
            if wal:
                db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE docs (id INTEGER PRIMARY KEY, docId TEXT NOT NULL, filename TEXT NOT NULL, "
                       "docpath TEXT NOT NULL, workspaceId INTEGER NOT NULL, metadata TEXT, createdAt INTEGER NOT NULL)")
            written = []

            def add(n):
                for _ in range(n):
                    row = ("doc-%06d" % rng.randrange(10 ** 6), text(2, 8) + ".txt",
                           "custom-documents/" + text(1, 4).replace(" ", "_") + ".json",
                           rng.randrange(1, 9), text(0, 120) or None, 1790000000000 + rng.randrange(10 ** 9))
                    cur = db.execute("INSERT INTO docs VALUES (NULL,?,?,?,?,?,?)", row)
                    written.append((cur.lastrowid,) + row)
                db.commit()

            add(rng.randint(10, 60))
            ids = [r[0] for r in written]
            for i in rng.sample(ids, rng.randint(1, len(ids))):
                db.execute("DELETE FROM docs WHERE id=?", (i,))
            db.commit()
            add(rng.randint(1, 30))  # new activity on top of the deleted rows
            if rng.random() < 0.5:
                live = [r[0] for r in db.execute("SELECT id FROM docs")]
                for i in rng.sample(live, rng.randint(0, len(live))):
                    db.execute("DELETE FROM docs WHERE id=?", (i,))
                db.commit()
                add(rng.randint(0, 10))
            db.close()
            for h in recover(path, ["docs"]):
                v = [h["values"][c] for c in cols]
                if not h["partial"]:
                    ok = any(v[1:] == list(w[1:]) and v[0] in (None, w[0]) for w in written)
                else:
                    ok = any(all(a is None or a == b or (isinstance(a, str) and isinstance(b, str) and a in b)
                                 for a, b in zip(v, w)) for w in written)
                # the parsers reject a time outside 2000-2100 and mark that row damaged
                if not ok and isinstance(v[6], int) and not 946684800000 <= v[6] <= 4102444800000:
                    ok = any(v[1:6] == list(w[1:6]) for w in written)
                assert ok, ("a recovered row shows a value that was never written", seed, wal, h)
                checked += 1
            sqlite_ro._cleanup() if hasattr(sqlite_ro, "_cleanup") else None
            shutil.rmtree(folder, ignore_errors=True)
    return checked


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
