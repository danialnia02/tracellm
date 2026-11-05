"""Open WebUI chats, files and ChromaDB chunks. Owner: Naqib."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from tracellm.recovery.sqlite_deleted import recover
from tracellm.record import Record


def _ts(epoch):
    """Open WebUI stores epoch-seconds (int or float)."""
    if not epoch:
        return None
    try:
        return datetime.fromtimestamp(float(epoch), tz=timezone.utc)
    except (ValueError, OSError):
        return None


def _parse_chats(db_path, records):
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    # messages of an archived chat are not in the normal chat list, so they are hidden
    for row in db.execute(
            "SELECT m.id, m.chat_id, m.role, m.content, m.model_id, m.created_at, c.archived "
            "FROM chat_message m LEFT JOIN chat c ON c.id = m.chat_id ORDER BY m.created_at"):
        rec_type = "prompt" if row["role"] == "user" else "chat"
        records.append(Record(
            timestamp=_ts(row["created_at"]),
            app="openwebui", type=rec_type, status="hidden" if row["archived"] else "live",
            content=row["content"] or "",
            source_file="webui.db", sha256="",
            details={"msg_id": row["id"], "chat_id": row["chat_id"],
                     "model": row["model_id"]},
        ))


def _parse_chat_meta(db_path, records):
    """Chat-level metadata: titles, archived status."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    for row in db.execute("SELECT id, title, created_at, archived FROM chat"):
        status = "hidden" if row["archived"] else "live"
        records.append(Record(
            timestamp=_ts(row["created_at"]),
            app="openwebui", type="event", status=status,
            content=f"chat: {row['title']}",
            source_file="webui.db", sha256="",
            details={"chat_id": row["id"], "archived": bool(row["archived"])},
        ))


def _parse_files(db_path, records):
    """Uploaded files tracked in the DB."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        rows = db.execute("SELECT id, filename, meta, created_at FROM file").fetchall()
    except sqlite3.OperationalError:
        return
    for row in rows:
        records.append(Record(
            timestamp=_ts(row["created_at"]),
            app="openwebui", type="file", status="live",
            content=row["filename"] or "",
            source_file="webui.db", sha256="",
            details={"file_id": row["id"]},
        ))


def _parse_deleted(db_path, records):
    """Rows the user deleted from webui.db, found in older page versions (the database runs in
    WAL mode, so earlier copies of every page are still in the file) and in unused space."""
    for hit in recover(str(db_path), ["chat", "chat_message", "file", "knowledge", "knowledge_file"]):
        v, table = hit["values"], hit["table"]
        where = {"recovered_from": f"{hit['where']} page {hit['page']}", "partial": hit["partial"]}
        if table == "chat_message":
            rtype, content = ("prompt" if v["role"] == "user" else "chat"), v["content"] or ""
            extra = {"msg_id": v["id"], "chat_id": v["chat_id"], "model": v["model_id"]}
        elif table == "chat":
            rtype, content = "event", f"chat: {v['title']}"
            extra = {"chat_id": v["id"], "archived": bool(v["archived"])}
        elif table == "file":
            rtype, content = "file", v["filename"] or ""
            extra = {"file_id": v["id"]}
        elif table == "knowledge":
            rtype, content = "event", f"knowledge base: {v['name']}"
            extra = {"knowledge_id": v["id"]}
        else:
            rtype, content = "event", f"knowledge base {v['knowledge_id']} held file {v['file_id']}"
            extra = {"knowledge_id": v["knowledge_id"], "file_id": v["file_id"]}
        records.append(Record(
            timestamp=_ts(v.get("created_at")),
            app="openwebui", type=rtype, status="deleted_recovered",
            content=content,
            source_file="webui.db", sha256="",
            details={**extra, **where},
        ))


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []
    db_path = folder / "webui.db"
    if db_path.is_file():
        _parse_chats(db_path, records)
        _parse_chat_meta(db_path, records)
        _parse_files(db_path, records)
        _parse_deleted(db_path, records)
    return records


if __name__ == "__main__":
    import sys
    for r in parse(sys.argv[1]):
        print(f"[{r.status}] {r.type}: {r.content[:80]}")
