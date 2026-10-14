"""Open WebUI chats, files and ChromaDB chunks. Owner: Naqib."""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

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
    for row in db.execute(
            "SELECT id, chat_id, role, content, model_id, created_at "
            "FROM chat_message ORDER BY created_at"):
        rec_type = "prompt" if row["role"] == "user" else "chat"
        records.append(Record(
            timestamp=_ts(row["created_at"]),
            app="openwebui", type=rec_type, status="live",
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


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []
    db_path = folder / "webui.db"
    if db_path.is_file():
        _parse_chats(db_path, records)
        _parse_chat_meta(db_path, records)
        _parse_files(db_path, records)
    return records


if __name__ == "__main__":
    import sys
    for r in parse(sys.argv[1]):
        print(f"[{r.status}] {r.type}: {r.content[:80]}")
