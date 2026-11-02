"""AnythingLLM chats, documents and LanceDB chunks (incl. old versions). Owner: Yu Heng."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from tracellm.recovery.sqlite_deleted import recover
from tracellm.record import Record


def _ts(ms):
    """AnythingLLM stores epoch-milliseconds."""
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)
    except (ValueError, OSError):
        return None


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
        resp_data = json.loads(resp)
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


def _parse_chats(db_path, records):
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    for row in db.execute("SELECT * FROM workspace_chats ORDER BY createdAt"):
        _chat_records(row, "live" if row["include"] else "hidden", records)


def _parse_deleted_chats(db_path, records):
    """Chats the user deleted: rows left in freelist pages or in unused space of live pages."""
    for hit in recover(str(db_path), ["workspace_chats"]):
        _chat_records(hit["values"], "deleted_recovered", records,
                      {"recovered_from": f"{hit['where']} page {hit['page']}",
                       "partial": hit["partial"]})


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
            extra = {"kind": "workspace", "slug": v["slug"]}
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
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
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


def _parse_documents(folder, records):
    """Orphaned document JSON files — survive even after workspace deletion."""
    docs_dir = folder / "documents" / "custom-documents"
    if not docs_dir.is_dir():
        return
    for f in sorted(docs_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        records.append(Record(
            timestamp=None,
            app="anythingllm", type="document", status="live",
            content=data.get("pageContent", ""),
            source_file=f"documents/custom-documents/{f.name}", sha256="",
            details={"title": data.get("title"), "doc_source": data.get("docSource")},
        ))


def _parse_vector_cache(folder, records):
    """Orphaned vector-cache JSON — chunk text + vectors survive workspace deletion."""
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
                if not text:
                    continue
                records.append(Record(
                    timestamp=None,
                    app="anythingllm", type="document_chunk", status="live",
                    content=text,
                    source_file=f"vector-cache/{f.name}", sha256="",
                    details={"chunk_id": chunk.get("id"),
                             "title": meta.get("title")},
                ))


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []
    db_path = folder / "anythingllm.db"
    if db_path.is_file():
        _parse_chats(db_path, records)
        _parse_deleted_chats(db_path, records)
        _parse_deleted_rows(db_path, records)
        _parse_events(db_path, records)
    _parse_documents(folder, records)
    _parse_vector_cache(folder, records)
    return records


if __name__ == "__main__":
    import sys
    for r in parse(sys.argv[1]):
        print(f"[{r.status}] {r.type}: {r.content[:80]}")
