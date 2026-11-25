"""Rebuild full documents from loose chunks (LanceDB + ChromaDB). Owner: Emily.

A vector database never stores a document whole, only its chunks. When the document itself is
gone the chunks are all that is left, so this module puts them back together:

    group by document -> drop duplicate copies -> put in order -> join (removing the overlap
    the splitter added) -> say how much of the document came back

What a parser can put in a chunk's ``details`` to help (all optional):
    doc_key    which document the chunk belongs to (falls back to the title)
    start      character offset of the chunk in the document (Open WebUI's ``start_index``)
    seq        the chunk's place in the order the app stored it
    doc_words  the app's own word count for the whole document (AnythingLLM's ``wordCount``)
    doc_chars  the length of the whole document in characters, when the app recorded it
    partial    True when the chunk's text was only partly recovered
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any
from tracellm.record import Record


METADATA_HEADER = re.compile(
    r"^\s*<document_metadata>[\s\S]*?<\/document_metadata>\s*",
    re.MULTILINE
)


def _clean_chunk_text(text: str) -> str:
    """Strip the AnythingLLM <document_metadata> ... </document_metadata> header."""
    return METADATA_HEADER.sub("", text or "").strip()


def _get_overlap(a: str, b: str, min_overlap: int = 10, max_overlap: int = 400) -> int:
    """Find character overlap between the end of chunk A and the start of chunk B."""
    max_search = min(len(a), len(b), max_overlap)
    if max_search < min_overlap or b[:min_overlap] not in a[-max_search:]:
        return 0  # quick way out: B's first characters are nowhere near A's end
    for length in range(max_search, min_overlap - 1, -1):
        if a[-length:] == b[:length]:
            return length
    return 0


def _stitch_chunks(chunks: list[str]) -> str:
    """Merge sequential chunk strings while deduplicating boundary overlap windows."""
    if not chunks:
        return ""
    if len(chunks) == 1:
        return chunks[0]

    full_text = chunks[0]
    for nxt in chunks[1:]:
        if not nxt:
            continue
        overlap = _overlap(full_text, nxt)  # _get_overlap, plus spacing and short whole lines
        if overlap > 0:
            full_text += nxt[overlap:]
        else:
            if full_text.endswith("\n") or nxt.startswith("\n"):
                full_text += nxt
            else:
                full_text += "\n\n" + nxt
    return full_text


def _order_chunks(chunks: list[Record]) -> list[str]:
    """Order chunks sequentially using overlap alignment and deduplication."""
    cleaned = []
    seen_texts = set()
    
    # 1. Deduplicate identical text chunks across collections
    for c in chunks:
        t = _clean_chunk_text(c.content)
        if t and t not in seen_texts:
            seen_texts.add(t)
            cleaned.append(t)
            
    if not cleaned:
        return []
    if len(cleaned) == 1:
        return cleaned

    # 2. Find the chunk that is not the continuation of any other chunk (the start)
    has_predecessor = set()
    for i, a in enumerate(cleaned):
        for j, b in enumerate(cleaned):
            if i != j and _get_overlap(a, b) > 0:
                has_predecessor.add(j)

    start_indices = [i for i in range(len(cleaned)) if i not in has_predecessor]
    current_idx = start_indices[0] if start_indices else 0

    ordered = [cleaned[current_idx]]
    remaining = set(range(len(cleaned))) - {current_idx}

    # 3. Follow the overlap chain from front to back
    while remaining:
        best_overlap = 0
        best_next = None
        for cand in remaining:
            ov = _get_overlap(ordered[-1], cleaned[cand])
            if ov > best_overlap:
                best_overlap = ov
                best_next = cand
        if best_next is not None and best_overlap > 0:
            ordered.append(cleaned[best_next])
            remaining.remove(best_next)
        else:
            # If no clear overlap remains, take the next available chunk
            nxt = min(remaining)  # in stored order, so every run gives the same result
            remaining.remove(nxt)
            ordered.append(cleaned[nxt])

    return ordered


def _extract_title(r: Record) -> str:
    """Resolve document name across AnythingLLM and Open WebUI metadata."""
    details = r.details or {}

    # Check common fields across ChromaDB and LanceDB
    for key in ("title", "name", "filename"):
        val = details.get(key)
        if val and isinstance(val, str):
            return val.replace("\\", "/").split("/")[-1]

    # Handle Open WebUI knowledge base collection descriptions
    if details.get("collection") == "knowledge-bases":
        return "Knowledge Base Metadata"
    
    # AnythingLLM text header fallback
    m = re.search(r"sourceDocument:\s*([^\r\n]+)", r.content or "")
    if m:
        return m.group(1).strip()

    return "Untitled_Document"


# ---------------------------------------------------------------------------------------
# Added 12 Nov 2026 on top of the functions above (unchanged apart from the commented lines:
# the quick way out in _get_overlap, the _overlap call in _stitch_chunks and the stored-order
# pick in _order_chunks): duplicate copies, recorded positions, short overlaps, and a real
# percent_recovered. The overlap chain in _order_chunks is still the last resort.
# ---------------------------------------------------------------------------------------

# printed between the rebuilt text and the chunks whose place in it is unknown
UNPLACED_MARK = "[--- {n} chunk(s) below were recovered but their place in the document is unknown ---]"

# an overlap shorter than this only counts when it is made of whole lines
SURE_OVERLAP = 10
# a hole smaller than this between two chunks is only the white space the splitter dropped
GAP_SLACK = 8


def _norm(text: str) -> str:
    """The text with every run of white space as one space: two copies of a chunk that differ
    only in spacing (Open WebUI keeps one per collection) are the same chunk."""
    return " ".join(text.split())


def _whole_lines(a: str, b: str, raw: int) -> bool:
    """Are the first ``raw`` characters of B whole lines that also end A?

    A splitter that overlaps repeats whole lines, so a short repeat only counts when it starts
    a line at the end of A and ends a line at the start of B. Without this, a word that simply
    occurs twice in a row across a join ("...paid in the" / "the next day") would be cut out.
    """
    shared, tail = b[:raw].strip(), a.rstrip()
    if not shared or not tail.endswith(shared):
        return False
    before, after = tail[:len(tail) - len(shared)], b[raw:]
    starts_line = not before or before.rstrip(" \t").endswith("\n")
    ends_line = b[:raw].endswith("\n") or not after.strip(" \t") or after.lstrip(" \t").startswith("\n")
    return starts_line and ends_line


def _raw_length(text: str, norm_length: int) -> int:
    """How many characters of ``text`` make up the first ``norm_length`` characters of
    ``_norm(text)`` (text has no leading white space)."""
    count, in_space = 0, False
    for i, ch in enumerate(text):
        if ch.isspace():
            if not in_space:
                count += 1
            in_space = True
        else:
            count += 1
            in_space = False
        if count == norm_length:
            return i + 1
    return len(text)


def _overlap(a: str, b: str, min_overlap: int = 3, max_overlap: int = 400) -> int:
    """How many characters at the start of chunk B repeat the end of chunk A.

    Built on _get_overlap, with two differences. Spacing is ignored when comparing, because
    two stored copies of a document can differ in white space only. And an overlap shorter
    than SURE_OVERLAP is accepted when it is whole lines (AnythingLLM chunks often share just
    one short line), which _get_overlap's 10-character minimum would miss.
    """
    a_norm, b_norm = _norm(a[-2 * max_overlap:]), _norm(b[:2 * max_overlap])
    b_text = b.lstrip()
    limit = max_overlap
    while True:
        length = _get_overlap(a_norm, b_norm, min_overlap, limit)
        if not length:
            return 0
        raw = _raw_length(b_text, length)
        # sure enough when it is long, when it is whole lines, or when all of B is the end of A
        # (a short last chunk that is nothing but the overlap)
        if length >= SURE_OVERLAP or length == len(b_norm) or _whole_lines(a, b_text, raw):
            return raw + (len(b) - len(b_text))
        limit = length - 1  # a chance match of a few letters: look for a shorter, cleaner one


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _damaged(text: str) -> bool:
    """Does the text hold bytes that are not text (a later write landed on part of the row)?"""
    return any(ch == "\ufffd" or (ord(ch) < 32 and ch not in "\n\r\t") for ch in text)


def _quality(piece: tuple[Record, str]) -> tuple:
    """Higher is the better copy of a chunk: complete before partly recovered, clean before
    damaged, live before deleted, then the longer text."""
    r, text = piece
    return (not r.details.get("partial"), not _damaged(text), r.status == "live", len(text))


def _dedupe(chunks: list[Record]) -> list[tuple[Record, str]]:
    """One (record, clean text) per distinct chunk. The same chunk can be stored more than once
    (a re-embedded document, a file collection and a knowledge-base collection), and a deleted
    copy can come back only in part. Copies are the same chunk when their text is the same or
    when they start at the same recorded position; the best copy is kept."""
    best: dict[str, tuple[Record, str]] = {}
    for c in chunks:
        text = _clean_chunk_text(c.content)
        if not text:
            continue
        key = _norm(text)
        if key not in best or _quality((c, text)) > _quality(best[key]):
            best[key] = (c, text)
    # a piece whose whole text lies inside another, no worse, piece (a row that came back only
    # in part) adds nothing to the text: it is a copy of that chunk. A clean piece inside a
    # damaged one (junk written after it) is kept, and the damaged one loses on position below.
    for k in sorted(best, key=len):
        holder = next((o for o in best if o != k and len(o) > len(k) and k in o
                       and _quality(best[o])[:2] >= _quality(best[k])[:2]), None)
        if holder is not None:
            best[k][0].details["copy_of"] = best[holder][0].details.get("chunk_id")
            del best[k]
    by_start: dict = {}
    out = []
    for piece in best.values():
        start = _number(piece[0].details.get("start"))
        if start is None:
            out.append(piece)
        elif start not in by_start or _quality(piece) > _quality(by_start[start]):
            by_start[start] = piece
    return out + list(by_start.values())


def _copy_of(r: Record):
    """Which stored copy of the document a chunk belongs to (a collection or knowledge base)."""
    return r.details.get("knowledge_id") or r.details.get("collection") or ""


def _place_by_siblings(chunks: list[Record], placed: list, loose: list) -> tuple[list, list]:
    """Put chunks with no position where their own copy's stored order says they go.

    A chunk with no recorded position often belongs to a copy (a knowledge base) whose other
    chunks also exist in a copy that does record positions. Where a chunk of that copy has the
    same text as a positioned chunk, it pins its row number to that position. A loose chunk then
    goes right after the pinned chunk of its copy that was stored just before it. This holds
    even when the chunks next to it in the text are lost, which the shared-text method cannot
    handle. Returns (placed in order, chunks still not placed)."""
    twin_of = {_norm(t): r for r, t in placed}
    pins: dict = {}  # copy -> [(row number, positioned twin)]
    for c in chunks:
        if _number(c.details.get("seq")) is None or _number(c.details.get("start")) is not None:
            continue
        twin = twin_of.get(_norm(_clean_chunk_text(c.content)))
        if twin is not None and _number(twin.details.get("seq")) is not None:
            pins.setdefault(_copy_of(c), []).append((c.details["seq"], twin))
    # the positioned copy's own chunks by row number: the loose chunk n rows after a pin
    # belongs n chunks after that pin's twin
    rows: dict = {}
    for r, _ in placed:
        if _number(r.details.get("seq")) is not None:
            rows.setdefault(_copy_of(r), []).append((r.details["seq"], r.details["start"]))
    keyed, rest = [], []
    for r, t in loose:
        q, mine = _number(r.details.get("seq")), pins.get(_copy_of(r))
        if q is None or not mine:
            rest.append((r, t))
            continue
        before = [p for p in mine if p[0] < q]
        a, twin = max(before, key=lambda p: p[0]) if before else min(mine, key=lambda p: p[0])
        target = twin.details["seq"] + (q - a)
        other = sorted(rows.get(_copy_of(twin), []))
        lower = [s for sq, s in other if sq < target]
        higher = [s for sq, s in other if sq > target]
        if lower:
            pos = max(lower) + 0.5
        elif higher:
            pos = min(higher) - 0.5
        else:
            rest.append((r, t))
            continue
        keyed.append((pos, q, (r, t)))
    if not keyed:
        return placed, rest
    every = [(p[0].details["start"], -1, p) for p in placed] + keyed
    every.sort(key=lambda x: (x[0], x[1]))
    return [p for _, _, p in every], rest


def _stored_order(chunks: list[Record]):
    """(row number -> place in the document, gap between two stored copies or 0).

    A file kept both as itself and in a knowledge base is stored twice, one copy after the
    other, so its row numbers run 1..n and then n+1..2n. Sorted as they come, a chunk that only
    survived in the second copy would land after the end of the first. Chunks that survived in
    both copies show the gap: the same text at row s and at row s + gap. When most such pairs
    agree on one gap, rows from the second copy are counted back by that gap."""
    rows: dict = {}
    for c in chunks:
        q = _number(c.details.get("seq"))
        if q is not None:
            rows.setdefault(_norm(_clean_chunk_text(c.content)), set()).add(q)
    gaps: dict = {}
    for qs in rows.values():
        qs = sorted(qs)
        for a, b in zip(qs, qs[1:]):
            gaps[b - a] = gaps.get(b - a, 0) + 1
    pairs = sum(gaps.values())
    if not pairs:
        return (lambda q: q), 0
    gap, votes = max(gaps.items(), key=lambda kv: kv[1])
    if votes < 2 or votes * 2 < pairs:
        return (lambda q: q), 0
    first = min(q for qs in rows.values() for q in qs)
    return (lambda q: q - gap if q >= first + gap else q), gap


def _order_pieces(chunks: list[Record]) -> tuple[list[tuple[Record, str]], str]:
    """Deduplicate a document's chunks and put them in reading order.

    Returns ([(record, clean text)], what the order was decided from). The best evidence wins:
    the position the app recorded, then the order the app stored the chunks in, and when the
    evidence has neither, the overlap chain in _order_chunks.
    """
    for c in chunks:
        c.details.pop("place_unknown", None)
    pieces = _dedupe(chunks)
    if len(pieces) < 2:
        return pieces, "a single chunk"
    placed = [p for p in pieces if _number(p[0].details.get("start")) is not None]
    if placed:
        placed.sort(key=lambda p: p[0].details["start"])
        loose = [p for p in pieces if _number(p[0].details.get("start")) is None]
        n_loose = len(loose)
        placed, loose = _place_by_siblings(chunks, placed, loose)
        pinned = n_loose - len(loose)
        guessed = 0
        for piece in loose:  # a chunk whose position was not recovered goes where its text fits
            after = max(range(len(placed)), key=lambda i: _overlap(placed[i][1], piece[1]))
            before = max(range(len(placed)), key=lambda i: _overlap(piece[1], placed[i][1]))
            if _overlap(placed[after][1], piece[1]):
                placed.insert(after + 1, piece)
            elif _overlap(piece[1], placed[before][1]):
                placed.insert(before, piece)
            else:
                piece[0].details["place_unknown"] = True
                placed.append(piece)
                guessed += 1
        how = "the position the app recorded for each chunk"
        if pinned:
            how += (f". {pinned} chunk(s) with no recorded position placed by the stored order of "
                    "their own copy, pinned to the chunks it shares with the positioned copy")
        if loose:
            how += f". {len(loose)} chunk(s) with no recorded position placed by the text they share"
            if guessed:
                how += f" ({guessed} could not be placed and are shown after the text, apart from it)"
        return placed, how
    if all(_number(r.details.get("seq")) is not None for r, _ in pieces):
        order, copies = _stored_order(chunks)
        pieces.sort(key=lambda p: order(p[0].details["seq"]))
        how = "the order the app stored the chunks in"
        if copies:
            how += f" (the document was stored twice, {copies} rows apart; each chunk is placed by its row within its own copy)"
        return pieces, how
    # no position and no stored order: follow the text the chunks share (_order_chunks)
    by_text = {text: (r, text) for r, text in pieces}
    texts = _order_chunks([r for r, _ in pieces])
    ordered = [by_text.pop(t) for t in texts if t in by_text] + list(by_text.values())
    guessed = sum(1 for x, y in zip(texts, texts[1:]) if not _get_overlap(x, y))
    if guessed:
        return ordered, (f"the text the chunks share. {guessed} of {len(ordered) - 1} joins "
                         "share no text, so the order there is not certain")
    return ordered, "the text the chunks share"


def _gaps(pieces: list[tuple[Record, str]]) -> tuple[int, int]:
    """(holes between consecutive chunks, characters missing in them), from recorded positions.
    Chunks with no recorded position cannot show a hole, so with none recorded this is (0, 0)."""
    holes = missing = 0
    end = None
    for r, text in pieces:
        start = _number(r.details.get("start"))
        if start is None:
            if end is not None:
                end += len(text)  # placed by its text: it carries on from the chunk before
            continue
        if end is not None and start - end > GAP_SLACK:
            holes += 1
            missing += start - end
        end = max(end or 0, start + len(text))
    return holes, missing


def _suspect_joins(pieces: list[tuple[Record, str]]) -> int:
    """Joins where the recorded positions say two chunks overlap, but their text does not.

    A deleted row can come back with its start intact and its tail overwritten by other text,
    with nothing in the row to show it. The positions give it away: if chunk A runs past the
    start of chunk B, the end of A must repeat the start of B. Where it does not, one of the
    two is damaged, and the text around that join cannot be trusted.
    """
    bad = 0
    for (r1, t1), (r2, t2) in zip(pieces, pieces[1:]):
        s1, s2 = _number(r1.details.get("start")), _number(r2.details.get("start"))
        if s1 is None or s2 is None:
            continue
        if s1 + len(t1) - s2 >= SURE_OVERLAP and not _overlap(t1, t2):
            bad += 1
    return bad


def _percent(text: str, pieces: list[tuple[Record, str]], original: str | None):
    """(percent of the document recovered or None, what that figure is measured against)."""
    if original:
        want = Counter(original.split())
        if want:
            got = sum((want & Counter(text.split())).values())
            return round(100 * got / sum(want.values()), 1), "the original text, word for word"
    doc_words = max((_number(r.details.get("doc_words")) or 0 for r, _ in pieces), default=0)
    if doc_words:
        # AnythingLLM counts words by splitting on single spaces, so count the same way
        return (min(100.0, round(100 * len(text.split(" ")) / doc_words, 1)),
                "the app's word count for the document")
    doc_chars = max((_number(r.details.get("doc_chars")) or 0 for r, _ in pieces), default=0)
    if doc_chars:
        return (min(100.0, round(100 * len(text) / doc_chars, 1)),
                "the file size the app recorded with each chunk")
    holes, missing = _gaps(pieces)
    starts = [r.details["start"] for r, _ in pieces if _number(r.details.get("start")) is not None]
    if starts:
        first = min(starts)
        covered = len(text)
        lost = missing + (first if first > GAP_SLACK else 0)
        return (round(100 * covered / (covered + lost), 1) if covered else 0.0,
                "chunk positions (text after the last recovered chunk cannot be counted)")
    return None, "unknown: the evidence does not say how long the document was"


def rebuild(chunks: list[Record], originals: dict[str, str] | None = None) -> list[dict]:
    """Group chunks by document, put them in order, return text + % recovered per document.

    ``originals`` maps a document key to its full text when that still exists, so the rebuilt
    text can be checked against it.
    """
    originals = originals or {}
    #raise NotImplementedError
    grouped: dict[str, list[Record]] = {}

    # 1. Group records by document title
    for r in chunks:
        if r.type != "document_chunk":
            continue

        # the parser's document key when it gives one, so two files of the same name stay apart
        title = r.details.get("doc_key") or _extract_title(r)
        grouped.setdefault(title, [])
        if r.details.get("chunk_id") is None or \
                not any(c.details.get("chunk_id") == r.details.get("chunk_id")
                        and c.source_file == r.source_file for c in grouped[title]):
            grouped[title].append(r)

    rebuilt_documents: list[dict] = []

    # 2. Process each document's chunks in order
    for title, doc_chunks in grouped.items():
        statuses = {c.status for c in doc_chunks}
        sources = {c.source_file for c in doc_chunks if c.source_file}

        # Order and deduplicate chunks before stitching
        pieces, how = _order_pieces(doc_chunks)
        if not pieces:
            continue
        ordered_text_pieces = [text for _, text in pieces]
        # a chunk whose place is unknown is not joined into the text, where it would read as
        # part of it: it is put after the text, below a line that says so
        known = [t for r, t in pieces if not r.details.get("place_unknown")]
        unknown = [t for r, t in pieces if r.details.get("place_unknown")]
        full_document_text = _stitch_chunks(known)
        if unknown:
            full_document_text += "\n\n" + UNPLACED_MARK.format(n=len(unknown)) + "\n\n" + "\n\n".join(unknown)
        holes, missing = _gaps(pieces)
        percent, basis = _percent(full_document_text, pieces, originals.get(title))

        # Mark recovered if any chunk was recovered from deleted/orphaned state. Only the copies
        # that were kept count: a chunk that also has a live copy is still in the app.
        statuses = {r.status for r, _ in pieces}
        overall_status = "deleted_recovered" if "deleted_recovered" in statuses else "live"
        if statuses == {"hidden"}:
            overall_status = "hidden"

        rebuilt_documents.append({
            "title": _extract_title(pieces[0][0]),
            "doc_key": title,
            "text": full_document_text,
            "chunks_recovered": len(ordered_text_pieces),
            "chunk_copies": len(doc_chunks),
            "chunk_ids": [r.details.get("chunk_id") for r, _ in pieces],
            "status": overall_status,
            "sources": sorted(list(sources)),
            "order_method": how,
            "gaps": holes,
            "missing_chars": missing,
            "suspect_joins": _suspect_joins(pieces),
            "percent_recovered": percent,
            "percent_basis": basis,
            "char_count": len(full_document_text),
        })

    return rebuilt_documents


def _named(r: Record) -> bool:
    return any(r.details.get(k) for k in ("doc_key", "title", "name", "filename"))


def _by_row_number(r: Record, known: list) -> Record | None:
    """The document whose chunks surround this chunk's row number, or None.

    A vector database gives row numbers in the order it stores rows, and one file's chunks are
    stored together. A chunk with no name whose row number lies between the first and last row
    of exactly one document, in the same database file, with no row of any other document in
    that span, was stored as part of that document."""
    q = _number(r.details.get("seq"))
    if q is None:
        return None
    spans: dict = {}
    for _, k in known:
        s = _number(k.details.get("seq"))
        if s is not None and k.source_file == r.source_file:
            spans.setdefault(k.details["doc_key"], []).append((s, k))
    hits = [key for key, rows in spans.items() if min(s for s, _ in rows) < q < max(s for s, _ in rows)]
    if len(hits) != 1:
        return None
    lo, hi = min(s for s, _ in spans[hits[0]]), max(s for s, _ in spans[hits[0]])
    if any(lo <= s <= hi for key, rows in spans.items() if key != hits[0] for s, _ in rows):
        return None  # another document's rows are mixed in: the span says nothing
    return min(spans[hits[0]], key=lambda p: abs(p[0] - q))[1]


def _adopt_orphans(chunks: list[Record]) -> None:
    """A deleted chunk can come back without the rows that named its document. When its text is
    also a chunk of a named document (or lies inside one), it is that document's chunk: it is
    filed there, marked as matched by text."""
    known = [(_norm(_clean_chunk_text(r.content)), r) for r in chunks if r.details.get("doc_key")]
    exact = {t: r for t, r in known if t}
    keys_of_title: dict = {}
    for _, k in known:
        keys_of_title.setdefault(_extract_title(k), set()).add(k.details["doc_key"])
    for r in chunks:
        if r.details.get("doc_key"):
            continue
        t = _norm(_clean_chunk_text(r.content))
        match = None
        if len(t) >= 40:
            match = exact.get(t) or next((k for kt, k in known if t in kt), None)
        if match:
            why = "text: the same text is a chunk of this document"
        elif _named(r) and len(keys_of_title.get(_extract_title(r), ())) == 1:
            # its file id was lost but its file name survived, and one document has that name
            match = next(k for _, k in known if _extract_title(k) == _extract_title(r))
            why = "file name: the only document of this name"
        elif (match := _by_row_number(r, known)) is not None:
            why = "row number: stored between this document's own chunks, with no other document's in between"
        if match:
            for key in ("doc_key", "title", "file_id"):
                if match.details.get(key) is not None:
                    r.details.setdefault(key, match.details[key])
            r.details["document_matched_by"] = why


def _drop_false_starts(chunks: list[Record]) -> None:
    """A recorded position is only trusted when it tells chunks apart. Open WebUI writes
    start_index 0 for every chunk it copies into a knowledge base; read as positions, those
    copies would all sit on top of each other. Where one copy of a document (one collection, or
    one knowledge base) gives the same start to chunks with different text, its starts are set
    aside (kept as start_recorded) and the stored order and shared text are used instead."""
    groups: dict = {}
    for r in chunks:
        if _number(r.details.get("start")) is None:
            continue
        key = (r.details.get("doc_key"), r.details.get("knowledge_id") or r.details.get("collection") or "")
        groups.setdefault(key, []).append(r)
    for group in groups.values():
        heads: dict = {}
        for r in group:
            heads.setdefault(r.details["start"], set()).add(_norm(_clean_chunk_text(r.content))[:60])
        if any(len(h) > 1 for h in heads.values()):
            for r in group:
                r.details["start_recorded"] = r.details.pop("start")
                r.details["start_ignored"] = "this copy gives the same start to chunks with different text"


def rebuild_records(app: str, records: list[Record], originals: dict[str, str] | None = None) -> list[Record]:
    """One ``document`` Record per document rebuilt from the chunk Records in ``records``.

    Both parsers call this, so a rebuilt document looks the same whichever app it came from.
    """
    chunk_records = [r for r in records if r.type == "document_chunk"]
    _adopt_orphans(chunk_records)
    _drop_false_starts(chunk_records)
    out = []
    for doc in rebuild([r for r in records if r.type == "document_chunk"], originals):
        out.append(Record(
            timestamp=None,
            app=app,
            type="document",
            status=doc["status"],
            content=doc["text"],
            source_file=doc["sources"][0] if doc["sources"] else "",
            sha256="",
            details={
                "title": doc["title"],
                "doc_key": doc["doc_key"],
                "reconstructed": True,
                "total_chunks": doc["chunks_recovered"],
                "chunk_copies": doc["chunk_copies"],
                "chunk_order": doc["chunk_ids"],
                "order_method": doc["order_method"],
                "gaps": doc["gaps"],
                "missing_chars": doc["missing_chars"],
                "suspect_joins": doc["suspect_joins"],
                "percent_recovered": doc["percent_recovered"],
                "percent_basis": doc["percent_basis"],
                "char_count": doc["char_count"],
                "sources": doc["sources"],
                "checked_against_original": doc["doc_key"] in (originals or {}),
            },
        ))
    return out


def _chunk(text, status="live", title="test.txt", **details):
    return Record(timestamp=None, app="anythingllm", type="document_chunk", status=status,
                  content=text, source_file="vector-cache/test.json", sha256="",
                  details={"title": title, **details})


def _selftest():
    import random

    words = [f"word{n}" for n in range(600)]
    original = " ".join(words)
    # 12 chunks of 60 words, each repeating the last 10 words of the one before
    parts = [" ".join(words[max(0, n * 50 - 10):n * 50 + 50]) for n in range(12)]
    starts = [original.index(p) for p in parts]

    # stored order, with the AnythingLLM header on every chunk
    header = "<document_metadata>\nsourceDocument: test.txt\n</document_metadata>\n\n"
    doc = rebuild([_chunk(header + p, chunk_id=f"c{n}", seq=n) for n, p in enumerate(parts)])[0]
    assert doc["text"] == original and doc["chunks_recovered"] == 12, doc["text"][:200]

    # the same document stored twice (spacing differs in the second copy): text must not double
    twice = [_chunk(p, chunk_id=f"a{n}", start=s) for n, (p, s) in enumerate(zip(parts, starts))]
    twice += [_chunk(p.replace(" ", "  ", 1), chunk_id=f"b{n}", start=s) for n, (p, s) in enumerate(zip(parts, starts))]
    random.Random(1).shuffle(twice)
    doc = rebuild(twice, {"test.txt": original})[0]
    assert _norm(doc["text"]) == original and doc["chunk_copies"] == 24 and doc["chunks_recovered"] == 12
    assert doc["percent_recovered"] == 100.0 and "position" in doc["order_method"]

    # no position at all and shuffled: the shared text gives the order back
    loose = [_chunk(p, chunk_id=f"c{n}") for n, p in enumerate(parts)]
    random.Random(2).shuffle(loose)
    doc = rebuild(loose)[0]
    assert doc["text"] == original and doc["percent_recovered"] is None, doc["order_method"]

    # four chunks lost from the middle: a hole is reported and the figure drops below 100
    holed = [_chunk(p, "deleted_recovered", chunk_id=f"c{n}", start=s)
             for n, (p, s) in enumerate(zip(parts, starts)) if not 4 <= n < 8]
    doc = rebuild(holed)[0]
    assert doc["gaps"] == 1 and 60 < doc["percent_recovered"] < 75 and doc["status"] == "deleted_recovered", doc
    assert rebuild(holed, {"test.txt": original})[0]["percent_recovered"] < 75

    # one copy came back only in part and without its position: the whole copy is used, and a
    # chunk that has no position at all is put where its text fits
    damaged = [_chunk(p, "deleted_recovered", chunk_id=f"a{n}", start=s) for n, (p, s) in enumerate(zip(parts, starts))]
    damaged[5] = _chunk(parts[5], "deleted_recovered", chunk_id="a5")                      # position lost
    damaged.append(_chunk(parts[2][:40], "deleted_recovered", chunk_id="b2", start=starts[2], partial=True))
    damaged.append(_chunk(parts[7] + " \ufffd\x00junk left by a later write", "deleted_recovered", chunk_id="b7", start=starts[7]))
    doc = rebuild(damaged)[0]
    assert doc["text"] == original and doc["chunks_recovered"] == 12 and doc["gaps"] == 0, doc["order_method"]

    # a chunk whose tail was overwritten by other text is not marked damaged, but it no longer
    # agrees with the chunk after it: that join is reported
    wrong = [_chunk(p, "deleted_recovered", chunk_id=f"c{n}", start=s) for n, (p, s) in enumerate(zip(parts, starts))]
    wrong[3] = _chunk(parts[3][:200] + " " + parts[9][200:], "deleted_recovered", chunk_id="c3", start=starts[3])
    assert rebuild(wrong)[0]["suspect_joins"] == 1 and rebuild(holed)[0]["suspect_joins"] == 0

    # a short overlap is removed only when it is whole lines; a word that just happens to
    # repeat across a join, or a few matching letters, is left alone
    assert _stitch_chunks(["alpha beta\n\nE5-1660", "E5-1660\n\ngamma"]) == "alpha beta\n\nE5-1660\n\ngamma"
    assert _stitch_chunks(["paid in the", "the next day"]) == "paid in the\n\nthe next day"
    assert _stitch_chunks(["the cat", "atlas of maps"]) == "the cat\n\natlas of maps"
    # a short last chunk that only repeats the end of the one before adds nothing
    assert _stitch_chunks(["alpha87 alpha88 alpha89", "8 alpha89"]) == "alpha87 alpha88 alpha89"

    # two different files with the same name stay apart when the parser gives a key
    a, b = _chunk("first file", doc_key="k1"), _chunk("second file", doc_key="k2")
    assert len(rebuild([a, b])) == 2

    # a live copy beats a deleted copy of the same chunk
    assert rebuild([_chunk("same text", "deleted_recovered"), _chunk("same text")])[0]["status"] == "live"

    recs = rebuild_records("anythingllm", loose)
    assert recs[0].type == "document" and recs[0].details["reconstructed"] and recs[0].details["total_chunks"] == 12

    # a knowledge-base copy that gives every chunk start 0 (as Open WebUI does): the starts are
    # set aside and the stored order is used, so the chunks are not piled on one position
    kb = [_chunk(p, "deleted_recovered", chunk_id=f"k{n}", start=0, seq=100 + n, knowledge_id="kb1", doc_key="f1")
          for n, p in enumerate(parts)]
    random.Random(3).shuffle(kb)
    recs = rebuild_records("openwebui", kb)
    assert recs[0].content == original and recs[0].details["total_chunks"] == 12, recs[0].details["order_method"]
    assert all("start" not in r.details and r.details["start_recorded"] == 0 for r in kb)

    # both copies, with chunks lost from each: a knowledge-base chunk whose twin in the file copy
    # is gone is placed by its row number, counted from a knowledge-base chunk that has a twin
    for seed in range(20):
        rng = random.Random(seed)
        file_copy = [_chunk(p, chunk_id=f"f{n}", start=s, seq=n, collection="file-1", doc_key="f3")
                     for n, (p, s) in enumerate(zip(parts, starts)) if rng.random() > 0.4]
        kb_copy = [_chunk(p, "deleted_recovered", chunk_id=f"k{n}", start=0, seq=50 + n, knowledge_id="kb1", doc_key="f3")
                   for n, p in enumerate(parts) if rng.random() > 0.4]
        mixed = file_copy + kb_copy
        rng.shuffle(mixed)
        text = rebuild_records("openwebui", mixed)[0].content.split("\n\n[--- ")[0]
        at = 0
        for piece in text.split("\n\n"):
            at = original.find(piece, at)
            assert at >= 0, ("out of order", seed, piece[:40])

    # a deleted chunk that lost the rows naming its document is filed under it by its text
    named = [_chunk(p, chunk_id=f"n{n}", start=s, doc_key="f2") for n, (p, s) in enumerate(zip(parts, starts))]
    # stored twice, rows n apart: a chunk that survived only in the second copy goes where its
    # row within that copy says, not after the end of the first copy
    n = len(parts)
    both = [_chunk(p, "deleted_recovered", chunk_id=f"a{i}", seq=100 + i, doc_key="tw") for i, p in enumerate(parts) if i != 8]
    both += [_chunk(p, "deleted_recovered", chunk_id=f"b{i}", seq=100 + n + i, doc_key="tw") for i, p in enumerate(parts) if i not in (3, 11)]
    random.Random(5).shuffle(both)
    tw = rebuild(both)[0]
    assert tw["text"] == original and "stored twice" in tw["order_method"], tw["order_method"]

    # a chunk with no name and no twin is filed by its row number when it lies inside one
    # document's run of rows and no other document's rows are in that run
    run = [_chunk(p, "deleted_recovered", chunk_id=f"r{n}", seq=10 + n, doc_key="f9", title="nine.txt")
           for n, p in enumerate(parts) if n != 6]
    other = [_chunk("another file's chunk " * 5, "deleted_recovered", chunk_id="o1", seq=40, doc_key="f8", title="eight.txt")]
    lone = _chunk(parts[6], "deleted_recovered", title=None, chunk_id="r6", seq=16)
    outside = _chunk(parts[6] + " and more", "deleted_recovered", title=None, chunk_id="x", seq=99)
    recs = rebuild_records("openwebui", run + other + [lone, outside])
    nine = next(d for d in recs if d.details["doc_key"] == "f9")
    assert lone.details["doc_key"] == "f9" and nine.content == original, nine.details["order_method"]
    assert "doc_key" not in outside.details  # beyond every run: left unnamed

    stray = _chunk(parts[4], "deleted_recovered", title=None, chunk_id="row-9")
    recs = rebuild_records("openwebui", named + [stray])
    assert len(recs) == 1 and stray.details["doc_key"] == "f2" and recs[0].content == original
    print("selftest ok")


if __name__ == "__main__":
    import sys

    if "--selftest" in sys.argv:
        _selftest()
        sys.exit()

    # Mock chunks simulating AnythingLLM output
    chunk1 = Record(
        timestamp=None,
        app="anythingllm",
        type="document_chunk",
        status="live",
        content=(
            "<document_metadata>\n"
            "sourceDocument: test.txt\n"
            "published: 11/10/2026, 10:00:00 PM\n"
            "</document_metadata>\n\n"
            "This is part one of the confidential document. "
            "It discusses forensic reconstruction."
        ),
        source_file="vector-cache/test.json",
        sha256="",
        details={"title": "test.txt", "chunk_id": "c1"}
    )

    chunk2 = Record(
        timestamp=None,
        app="anythingllm",
        type="document_chunk",
        status="deleted_recovered",
        content=(
            "<document_metadata>\n"
            "sourceDocument: test.txt\n"
            "published: 11/10/2026, 10:00:00 PM\n"
            "</document_metadata>\n\n"
            "It discusses forensic reconstruction. "
            "And here is part two, showing full recovery!"
        ),
        source_file="vector-cache/test.json",
        sha256="",
        details={"title": "test.txt", "chunk_id": "c2"}
    )

    results = rebuild([chunk1, chunk2])
    print(f"Reconstructed documents: {len(results)}")
    for doc in results:
        print(f"Title: {doc['title']}")
        print(f"Chunks: {doc['chunks_recovered']}")
        print(f"Status: {doc['status']}")
        print("Rebuilt text:")
        print(doc["text"])
