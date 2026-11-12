"""AnythingLLM chats, documents and LanceDB chunks (incl. old versions). Owner: Yu Heng."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from tracellm.recovery.sqlite_deleted import recover
from tracellm.record import Record
from tracellm.recovery.rebuild import rebuild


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
        text, sources = resp, []
    records.append(Record(
        timestamp=_ts(row["createdAt"]),
        app="anythingllm", type="chat", status=status,
        content=text,
        source_file="anythingllm.db", sha256="",
        details={"chat_id": row["id"], "sources": sources,
                 "workspace_id": row["workspaceId"], "thread_id": row["thread_id"], **extra},
    ))


def _connect(db_path):
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def _parse_chats(db_path, records):
    with closing(_connect(db_path)) as db:
        for row in db.execute("SELECT * FROM workspace_chats ORDER BY createdAt"):
            _chat_records(row, "live" if row["include"] else "hidden", records)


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
                details={"doc_id": v["docId"], "doc_path": v["docpath"],
                         "workspace_id": v["workspaceId"]}))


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
            extra = {"doc_id": v["docId"], "doc_path": v["docpath"],
                     "workspace_id": v["workspaceId"]}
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
                     "partial": hit["partial"], **extra},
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
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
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
        details = {"title": data.get("title"), "doc_source": data.get("docSource")}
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
        life = {}  # chunk id -> [row, first index, last index]
        for n, (_, _, rows) in enumerate(history):
            for cid, row in rows.items():
                life.setdefault(cid, [row, n, n])[2] = n
        for cid, (row, first, last) in life.items():
            seen.add(cid)
            details = {"chunk_id": cid, "title": row.get("title"), "workspace_table": table.stem}
            if last == len(history) - 1:
                live.add(cid)
                status, when = "live", None
                details["lance_version"] = history[-1][0]
            else:
                status, when = "deleted_recovered", history[last + 1][1]
                details.update(recovered_from=f"LanceDB version {history[last][0]}",
                               added_at=history[first][1].isoformat(),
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


def _parse_vector_cache(folder, records, skip=frozenset(), lance_live=None):
    """Orphaned vector-cache JSON — chunk text + vectors survive workspace deletion.

    A cached chunk that is in no current Lance table is not served by any workspace any more,
    so it is deleted_recovered. Without a readable LanceDB (lance_live is None) that cannot
    be told, and the chunk stays live.
    """
    vc_dir = folder / "vector-cache"
    if not vc_dir.is_dir():
        return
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
            for chunk in chunks:
                if not isinstance(chunk, dict):
                    continue
                meta = chunk.get("metadata", {})
                text = meta.get("text", "")
                if not text or chunk.get("id") in skip:
                    continue
                details = {"chunk_id": chunk.get("id"), "title": meta.get("title")}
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
    seen, live = step(_parse_lance, folder, records) or (set(), None)
    step(_parse_vector_cache, folder, records, seen, live)
    step(_parse_deleted_files, folder, records, seen)

    chunk_records = [r for r in records if r.type == "document_chunk"]
    rebuilt_docs = rebuild(chunk_records)

    for doc in rebuilt_docs:
        if doc["chunks_recovered"] > 1:
            records.append(Record(
                timestamp=None,
                app="anythingllm",
                type="document",
                status=doc["status"],
                content=doc["text"],
                source_file=f"Rebuilt from {doc['chunks_recovered']} vector chunks",
                sha256="",
                details={
                    "title": doc["title"],
                    "reconstructed": True,
                    "total_chunks": doc["chunks_recovered"],
                    "char_count": doc["char_count"]
                }
            ))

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
