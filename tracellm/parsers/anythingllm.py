"""AnythingLLM chats, documents and LanceDB chunks (incl. old versions). Owner: Yu Heng."""
import json
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from tracellm import sqlite_ro
from tracellm.recovery.sqlite_deleted import recover
from tracellm.record import Record
from tracellm.recovery.rebuild import rebuild_records


def _ts(ms):
    """AnythingLLM stores epoch-milliseconds."""
    if not ms:
        return None
    try:
        t = datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None
    # a recovered row can carry damaged bytes; a time outside this range is not a real one
    return t if 2000 <= t.year <= 2100 else None


def _doc_key(title, published):
    """What ties a document's pieces together: its library file, its workspace link and its
    chunks all carry the same title and the same 'published' stamp (set once, at upload). Two
    uploads of one file get different stamps, so they stay two documents."""
    return f"{title}|{published}" if title and published else (title or None)


def _doc_facts(meta):
    """The fields every copy of a document's metadata has (library file, workspace link row,
    chunk row, cache entry): {title, published, doc_key, doc_words, source_url}."""
    if isinstance(meta, str):
        try:
            meta = json.loads(meta, strict=False)
        except (json.JSONDecodeError, TypeError):
            meta = {}
    if not isinstance(meta, dict):
        return {}
    title, published = meta.get("title"), meta.get("published")
    words = meta.get("wordCount")
    facts = {"title": title, "published": published, "doc_key": _doc_key(title, published),
             "doc_words": int(words) if isinstance(words, (int, float)) and words > 0 else None,
             "source_url": meta.get("url") or None}
    return {k: v for k, v in facts.items() if v is not None}


_HEADER = re.compile(r"<document_metadata>(.*?)</document_metadata>", re.S)


def _header_facts(text):
    """Title and published stamp from the <document_metadata> header AnythingLLM puts at the
    top of every chunk, for a chunk whose own columns were not recovered."""
    m = _HEADER.search(text or "")
    if not m:
        return {}
    fields = dict(line.split(":", 1) for line in m.group(1).strip().splitlines() if ":" in line)
    return _doc_facts({"title": (fields.get("sourceDocument") or "").strip() or None,
                       "published": (fields.get("published") or "").strip() or None})


def _salvage_response(resp):
    """(answer text, sources) from a reply whose JSON is cut off (a recovered row whose tail
    was overwritten). The answer is read up to where it breaks off, and each source whose title
    survived is kept with its id, so the chat still links to the document it used."""
    if not isinstance(resp, str) or not resp.lstrip().startswith("{"):
        return resp, []
    m = re.search(r'"text"\s*:\s*"((?:[^"\\]|\\.)*)', resp)
    if not m:
        return resp, []
    raw = m.group(1).rstrip("\\")
    try:
        text = json.loads(f'"{raw}"', strict=False)
    except json.JSONDecodeError:
        text = raw
    sources, seen = [], set()
    for obj in re.finditer(r'\{[^{}]*?"title"\s*:\s*"([^"]+)"[^{}]*', resp[m.end():]):
        title = obj.group(1)
        sid = re.search(r'"id"\s*:\s*"([^"]+)"', obj.group(0))
        key = (title, sid.group(1) if sid else None)
        if key not in seen:
            seen.add(key)
            sources.append({"title": title, "id": key[1]})
    return text, sources


def _chat_records(row, status, records, extra=None):
    """Prompt + reply Records for one workspace_chats row (live, hidden or recovered)."""
    extra = extra or {}
    # prompt
    records.append(Record(
        timestamp=_ts(row["createdAt"]),
        app="anythingllm", type="prompt", status=status,
        content=row["prompt"] or "",
        source_file="anythingllm.db", sha256="",
        details={"chat_id": row["id"], "workspace_id": row["workspaceId"],
                 "thread_id": row["thread_id"], **extra},
    ))
    # response
    resp = row["response"] or ""
    try:
        resp_data = json.loads(resp, strict=False)  # tolerate damaged bytes in recovered rows
        text = resp_data.get("text", resp)
        sources = resp_data.get("sources", [])
    except (json.JSONDecodeError, TypeError):
        text, sources = _salvage_response(resp)
    records.append(Record(
        timestamp=_ts(row["createdAt"]),
        app="anythingllm", type="chat", status=status,
        content=text,
        source_file="anythingllm.db", sha256="",
        details={"chat_id": row["id"], "sources": sources,
                 "workspace_id": row["workspaceId"], "thread_id": row["thread_id"], **extra},
    ))


def _connect(db_path):
    return sqlite_ro.connect(db_path, sqlite3.Row)


def _parse_chats(db_path, records):
    with closing(_connect(db_path)) as db:
        live_threads = {row["id"] for row in db.execute("SELECT id FROM workspace_threads")}
        for row in db.execute("SELECT * FROM workspace_chats ORDER BY createdAt"):
            thread_id = row["thread_id"]
            if thread_id and thread_id not in live_threads:
                status = "deleted_recovered"
                extra = {"recovered_from": "deleted thread"}
            else:
                status = "live" if row["include"] else "hidden"
                extra = {}
            _chat_records(row, status, records, extra)


def _parse_structure(db_path, records):
    """Live workspaces, threads and document attachments: names and ids the report needs to
    label chats and documents, and when each was created."""
    with closing(_connect(db_path)) as db:
        for v in db.execute("SELECT * FROM workspaces"):
            records.append(Record(
                timestamp=_ts(v["createdAt"]), app="anythingllm", type="event", status="live",
                content=f"workspace: {v['name']}", source_file="anythingllm.db", sha256="",
                details={"kind": "workspace", "workspace_id": v["id"], "slug": v["slug"]}))
        for v in db.execute("SELECT * FROM workspace_threads"):
            records.append(Record(
                timestamp=_ts(v["createdAt"]), app="anythingllm", type="event", status="live",
                content=f"thread: {v['name']}", source_file="anythingllm.db", sha256="",
                details={"kind": "thread", "thread_id": v["id"], "slug": v["slug"],
                         "workspace_id": v["workspace_id"]}))
        for v in db.execute("SELECT * FROM workspace_documents"):
            records.append(Record(
                timestamp=_ts(v["createdAt"]), app="anythingllm", type="document", status="live",
                content=v["filename"] or "", source_file="anythingllm.db", sha256="",
                details={"kind": "workspace_link", "doc_id": v["docId"], "doc_path": v["docpath"],
                         "workspace_id": v["workspaceId"], **_doc_facts(v["metadata"])}))


def _parse_deleted_chats(db_path, records):
    """Chats the user deleted: rows left in freelist pages or in unused space of live pages."""
    for hit in recover(str(db_path), ["workspace_chats"]):
        extra = {"recovered_from": f"{hit['where']} page {hit['page']}",
                 "partial": hit["partial"]}
        if _ts(hit["values"]["createdAt"]) is None:
            # the row structure checked out but its time did not: some bytes were overwritten
            extra.update(partial=True, damaged="createdAt unreadable")
        _chat_records(hit["values"], "deleted_recovered", records, extra)


def _parse_deleted_rows(db_path, records):
    """Workspaces, threads and document attachments the user deleted."""
    for hit in recover(str(db_path), ["workspaces", "workspace_threads", "workspace_documents"]):
        v = hit["values"]
        if hit["table"] == "workspace_documents":
            rtype, content = "document", v["filename"]
            extra = {"kind": "workspace_link", "doc_id": v["docId"], "doc_path": v["docpath"],
                     "workspace_id": v["workspaceId"], **_doc_facts(v.get("metadata"))}
            if not extra.get("title") and v["filename"]:
                # the stored name is "<file name>-<uuid>.json"; a damaged row may keep only part
                extra["title"] = re.sub(r"-[0-9a-f]{8}(-[0-9a-f-]*)?(\.json)?$", "", v["filename"])
        elif hit["table"] == "workspaces":
            rtype, content = "event", f"workspace: {v['name']}"
            extra = {"kind": "workspace", "workspace_id": v["id"], "slug": v["slug"]}
        else:
            rtype, content = "event", f"thread: {v['name']}"
            extra = {"kind": "thread", "slug": v["slug"], "thread_id": v["id"],
                     "workspace_id": v["workspace_id"]}
        records.append(Record(
            timestamp=_ts(v["createdAt"]),
            app="anythingllm", type=rtype, status="deleted_recovered",
            content=content or "",
            source_file="anythingllm.db", sha256="",
            details={"recovered_from": f"{hit['where']} page {hit['page']}",
                     "partial": hit["partial"], **extra,
                     **({"damaged": f"overwritten by a later row from '{hit['damaged_from']}' on"}
                        if hit.get("damaged_from") else {}),
                     **({"partial": True, "damaged": "createdAt unreadable"}
                        if v.get("createdAt") is not None and _ts(v["createdAt"]) is None
                        and not hit.get("damaged_from") else {})},
        ))


def _parse_events(db_path, records):
    with closing(_connect(db_path)) as db:
        for row in db.execute("SELECT * FROM event_logs ORDER BY occurredAt"):
            meta = {}
            try:
                meta = json.loads(row["metadata"]) if row["metadata"] else {}
            except json.JSONDecodeError:
                pass
            records.append(Record(
                timestamp=_ts(row["occurredAt"]),
                app="anythingllm", type="event", status="live",
                content=row["event"],
                source_file="anythingllm.db", sha256="",
                details=meta,
            ))


def _attached_documents(folder):
    """{document file name: [workspace names]} for documents attached to a workspace right now,
    or None when the database cannot be read (then attachment is not reported)."""
    db_path = folder / "anythingllm.db"
    if not db_path.is_file():
        return None
    try:
        db = sqlite_ro.connect(db_path)
        rows = db.execute("SELECT d.docpath, w.name FROM workspace_documents d "
                          "LEFT JOIN workspaces w ON w.id = d.workspaceId").fetchall()
    except sqlite3.Error:
        return None
    attached = {}
    for docpath, workspace in rows:
        attached.setdefault(Path(docpath or "").name, []).append(workspace or "?")
    return attached


def _parse_documents(folder, records):
    """Document JSON files in custom-documents. A file can stay on disk after the document was
    removed from its workspace, so each one says whether a workspace still holds it."""
    docs_dir = folder / "documents" / "custom-documents"
    if not docs_dir.is_dir():
        return
    attached = _attached_documents(folder)
    for f in sorted(docs_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        details = {"kind": "library_file", "title": data.get("title"),
                   "doc_source": data.get("docSource"), **_doc_facts(data),
                   "doc_path": f"custom-documents/{f.name}"}
        if attached is not None:
            workspaces = attached.get(f.name)
            details["attachment"] = (f"attached to workspace: {', '.join(workspaces)}"
                                     if workspaces else "on disk, not attached to any workspace")
        records.append(Record(
            timestamp=None,
            app="anythingllm", type="document", status="live",
            content=data.get("pageContent", ""),
            source_file=f"documents/custom-documents/{f.name}", sha256="",
            details=details,
        ))


_UUID_TAIL = re.compile(r"-([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})[.]json$", re.I)


def _parse_direct_uploads(folder, records):
    """Files attached straight to a chat message (the paperclip, or a file dropped on the chat).
    AnythingLLM keeps their text in direct-uploads/ and does not embed them, so there are no
    chunks: the JSON file is the whole document. A chat answer that used one cites its id."""
    up_dir = folder / "direct-uploads"
    if not up_dir.is_dir():
        return
    for f in sorted(up_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        m = _UUID_TAIL.search(f.name)
        upload_id = (m.group(1) if m else None) or data.get("id") or f.stem
        title = data.get("title") or (f.name[:m.start()] if m else f.stem)
        facts = _doc_facts(data)
        facts.pop("doc_key", None)
        records.append(Record(
            timestamp=datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc),
            app="anythingllm", type="document", status="live",
            content=data.get("pageContent", "") or "",
            source_file=f"direct-uploads/{f.name}", sha256="",
            details={"kind": "chat_attachment", "title": title, "upload_id": upload_id,
                     "doc_key": f"direct:{upload_id}", "doc_source": data.get("docSource"),
                     "time_is": "file modified time", **facts},
        ))


_CUT = "...continued on in source document..."


def _cited_documents(records):
    """Text of a document kept inside a chat answer's sources, for a document found nowhere else.

    AnythingLLM saves the text it gave the model with each answer. When the document itself is
    gone (a paperclip file is removed with its thread), that copy, often only its opening part,
    is what remains, so it is reported as the document, with the chat it came from."""
    held = {r.details.get("title") for r in records
            if r.type in ("document", "document_chunk") and r.details.get("title")}
    best = {}
    for r in records:
        if r.type != "chat":
            continue
        for s in r.details.get("sources") or []:
            title, text = s.get("title"), s.get("text")
            if not title or not isinstance(text, str) or not text.strip() or title in held:
                continue
            if title not in best or len(text) > len(best[title][1].get("text", "")):
                best[title] = (r, s)
    for title, (r, s) in best.items():
        text = s["text"]
        cut = _CUT in text
        records.append(Record(
            timestamp=r.timestamp, app="anythingllm", type="document", status=r.status,
            content=text.replace(_CUT, "").rstrip(), source_file=r.source_file, sha256="",
            details={"kind": "chat_source", "title": title, "doc_key": f"cited:{title}",
                     "upload_id": s.get("id"), "doc_source": s.get("chunkSource"),
                     "excerpt": cut, "cited_in_thread": r.details.get("thread_id"),
                     "recovered_from": r.details.get("recovered_from"),
                     "time_is": "time of the chat answer that kept it"}))


def _parse_lance(folder, records):
    """LanceDB chunks, newest version and every earlier one.

    A Lance table keeps its old versions, so a chunk that is in an earlier version but not in
    the newest was deleted (its document was removed from the workspace). Those come back as
    deleted_recovered, stamped with the time the first version without them was written.
    Returns (every chunk id seen, ids in the newest version). The first stops vector-cache
    copies being reported twice; the second is None when no Lance table could be read.
    """
    seen, live, readable = set(), set(), False
    root = folder / "lancedb"
    try:
        import lance
    except ImportError:
        return seen, None
    for table in sorted(root.glob("*.lance")) if root.is_dir() else []:
        try:
            versions = lance.dataset(str(table)).versions()
        except Exception:
            continue
        history = []  # (version, written at, {chunk id: row}), oldest first
        for v in versions:
            try:
                ds = lance.dataset(str(table), version=v["version"])
                cols = [c for c in ds.schema.names if c != "vector"]
                rows = ds.to_table(columns=cols).to_pylist()
            except Exception:
                continue
            history.append((v["version"], v["timestamp"].astimezone(timezone.utc),
                            {r["id"]: r for r in rows}))
        if not history or history[-1][0] != versions[-1]["version"]:
            continue  # newest version unreadable: cannot tell live from deleted
        readable = True
        life = {}  # chunk id -> [row, first index, last index, place in the table]
        for n, (_, _, rows) in enumerate(history):
            for place, (cid, row) in enumerate(rows.items()):
                life.setdefault(cid, [row, n, n, place])[2] = n
        for cid, (row, first, last, place) in life.items():
            seen.add(cid)
            # rows of one document are written together and in reading order, so the place in
            # the table is the chunk's place in the document
            details = {"chunk_id": cid, "title": row.get("title"), "workspace_table": table.stem,
                       "seq": place, "added_at": history[first][1].isoformat(),
                       "added_in_version": history[first][0],
                       **(_doc_facts(row) or _header_facts(row.get("text")))}
            if last == len(history) - 1:
                live.add(cid)
                status, when = "live", history[first][1]
                details["lance_version"] = history[-1][0]
            else:
                status, when = "deleted_recovered", history[last + 1][1]
                details.update(recovered_from=f"LanceDB version {history[last][0]}",
                               removed_in_version=history[last + 1][0])
            records.append(Record(
                timestamp=when,
                app="anythingllm", type="document_chunk", status=status,
                content=row.get("text") or "",
                source_file=f"lancedb/{table.name}", sha256="",
                details=details,
            ))
    if root.is_dir() and not any(root.glob("*.lance")):
        readable = True  # AnythingLLM drops the table when its last document goes
    return seen, (live if readable else None)


def _cache_names(records):
    """{vector-cache file name: document path}. AnythingLLM names a document's cache file
    uuid5(URL namespace, document path), so a cache file whose document is gone can still be
    tied to the path in a workspace link row, live or recovered."""
    paths = {r.details.get("doc_path") for r in records if r.type == "document"}
    return {f"{uuid.uuid5(uuid.NAMESPACE_URL, p)}.json": p for p in paths if p}


def _parse_vector_cache(folder, records, skip=frozenset(), lance_live=None):
    """Orphaned vector-cache JSON — chunk text + vectors survive workspace deletion.

    A cached chunk that is in no current Lance table is not served by any workspace any more,
    so it is deleted_recovered. Without a readable LanceDB (lance_live is None) that cannot
    be told, and the chunk stays live.
    """
    vc_dir = folder / "vector-cache"
    if not vc_dir.is_dir():
        return
    names = _cache_names(records)
    for f in sorted(vc_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(data, dict) and "pageContent" in data:
            # document-style cache
            continue  # already handled by _parse_documents
        if isinstance(data, list):
            # the cache is a list of lists: one inner list per embedded batch
            chunks = [c for item in data for c in (item if isinstance(item, list) else [item])]
            for place, chunk in enumerate(chunks):
                if not isinstance(chunk, dict):
                    continue
                meta = chunk.get("metadata", {})
                text = meta.get("text", "")
                if not text or chunk.get("id") in skip:
                    continue
                details = {"chunk_id": chunk.get("id"), "title": meta.get("title"), "seq": place,
                           **(_doc_facts(meta) or _header_facts(text))}
                if f.name in names:
                    details["doc_path"] = names[f.name]
                if lance_live is not None:
                    details["recovered_from"] = "vector-cache (in no current LanceDB table)"
                records.append(Record(
                    timestamp=None,
                    app="anythingllm", type="document_chunk",
                    status="live" if lance_live is None else "deleted_recovered",
                    content=text,
                    source_file=f"vector-cache/{f.name}", sha256="",
                    details=details,
                ))


def _parse_deleted_files(folder, records, seen):
    """Document and vector-cache JSON recovered from a disk image (image.py puts deleted files
    in _deleted/, with the folder path joined by underscores). Chunks already reported from
    LanceDB are skipped."""
    deleted = folder / "_deleted"
    if not deleted.is_dir():
        return
    where = "disk image (file table record)"
    for f in sorted(deleted.glob("documents_custom-documents_*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        records.append(Record(
            timestamp=None, app="anythingllm", type="document", status="deleted_recovered",
            content=data.get("pageContent", ""), source_file=f"_deleted/{f.name}", sha256="",
            details={"title": data.get("title"), "doc_source": data.get("docSource"),
                     "recovered_from": where}))
    for f in sorted(deleted.glob("vector-cache_*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for item in data if isinstance(data, list) else []:
            for chunk in item if isinstance(item, list) else [item]:
                meta = chunk.get("metadata", {}) if isinstance(chunk, dict) else {}
                if meta.get("text") and chunk.get("id") not in seen:
                    records.append(Record(
                        timestamp=None, app="anythingllm", type="document_chunk",
                        status="deleted_recovered", content=meta["text"],
                        source_file=f"_deleted/{f.name}", sha256="",
                        details={"chunk_id": chunk.get("id"), "title": meta.get("title"),
                                 "recovered_from": where}))


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []

    def step(fn, *args):
        """Run one extraction step; a step that fails (e.g. a table another AnythingLLM
        version lacks) is reported and skipped instead of losing every other record."""
        try:
            return fn(*args)
        except Exception as e:
            print(f"      warning: AnythingLLM step {fn.__name__} skipped ({e})")

    db_path = folder / "anythingllm.db"
    if db_path.is_file():
        for fn in (_parse_chats, _parse_structure, _parse_deleted_chats, _parse_deleted_rows,
                   _parse_events):
            step(fn, db_path, records)
    step(_parse_documents, folder, records)
    step(_parse_direct_uploads, folder, records)
    seen, live = step(_parse_lance, folder, records) or (set(), None)
    step(_parse_vector_cache, folder, records, seen, live)
    step(_parse_deleted_files, folder, records, seen)
    step(_cited_documents, records)

    # Rebuild each document from its chunks. Where the library file still exists its text is
    # the original, so the rebuilt text is checked against it.
    originals = {r.details["doc_key"]: r.content for r in records
                 if r.type == "document" and r.details.get("kind") == "library_file"
                 and r.details.get("doc_key") and r.content}
    records.extend(step(rebuild_records, "anythingllm", records, originals) or [])

    return records


def _selftest():
    import tempfile

    import pyarrow as pa
    import lance

    def chunks(*names):
        return pa.table({"id": [f"id-{n}" for n in names], "title": [n.upper() for n in names],
                         "text": [f"text of {n}" for n in names]})

    with tempfile.TemporaryDirectory() as tmp:
        table = Path(tmp) / "lancedb" / "ws.lance"
        lance.write_dataset(chunks("a", "b"), str(table))
        lance.write_dataset(chunks("a"), str(table), mode="overwrite")  # b's document removed
        got = {r.details["chunk_id"]: r for r in _lance_only(tmp)}
        assert got["id-a"].status == "live", got
        assert got["id-b"].status == "deleted_recovered" and got["id-b"].content == "text of b"
        assert got["id-b"].timestamp is not None and got["id-b"].details["removed_in_version"] == 2
    print("selftest ok")


def _lance_only(folder):
    records = []
    _parse_lance(Path(folder), records)
    return records


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        _selftest()
    else:
        for r in parse(sys.argv[1]):
            print(f"[{r.status}] {r.type}: {r.content[:80]}")
