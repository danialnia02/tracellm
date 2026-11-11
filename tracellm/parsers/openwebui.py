"""Open WebUI chats, files and ChromaDB chunks. Owner: Naqib."""
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from tracellm.recovery.sqlite_deleted import recover
from tracellm.record import Record
from tracellm.recovery.rebuild import rebuild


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


def _file_names(db_path):
    """{file id: file name} for the files still in webui.db."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return {fid: name for fid, name in db.execute("SELECT id, filename FROM file")}
    except sqlite3.DatabaseError:
        return {}


def _parse_deleted(db_path, records):
    """Rows the user deleted from webui.db, found in older page versions (the database runs in
    WAL mode, so earlier copies of every page are still in the file) and in unused space.
    Returns {file id: file name} for the deleted files, to name their ChromaDB chunks."""
    names = {}
    hits = recover(str(db_path), ["chat", "chat_message", "file", "knowledge", "knowledge_file"])
    # chat_file has the same 7 columns as knowledge_file, so a link only counts if the knowledge
    # base it names exists, now or among the recovered rows
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    knowledge_ids = {r[0] for r in db.execute("SELECT id FROM knowledge")}
    knowledge_ids |= {h["values"]["id"] for h in hits if h["table"] == "knowledge"}
    for hit in hits:
        v, table = hit["values"], hit["table"]
        if table == "knowledge_file" and v["knowledge_id"] not in knowledge_ids:
            continue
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
            names[v["id"]] = v["filename"]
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
    return names


_KEY = re.compile(r"[\w:.\-]{1,80}")


def _readable(text):
    return bool(text) and sum(32 <= ord(c) < 127 or c in "\n\t" or ord(c) > 160 for c in text) / len(text) > 0.9


def _parse_chroma(folder, records, names):
    """Document chunks in vector_db/chroma.sqlite3. ChromaDB keeps each chunk's text in
    embedding_metadata under the key 'chroma:document', beside its file name and ids. Deleted
    chunks are rebuilt from the metadata rows the delete left behind; a row whose key is not
    readable is junk from the search-index tables and is skipped."""
    path = folder / "vector_db" / "chroma.sqlite3"
    if not path.is_file():
        return
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT e.id, e.embedding_id, c.name, d.string_value, n.string_value "
            "FROM embeddings e JOIN segments s ON s.id = e.segment_id "
            "JOIN collections c ON c.id = s.collection "
            "LEFT JOIN embedding_metadata d ON d.id = e.id AND d.key = 'chroma:document' "
            "LEFT JOIN embedding_metadata n ON n.id = e.id AND n.key = 'name' "
            "ORDER BY e.id ASC").fetchall()
    except sqlite3.DatabaseError:
        return

    # Track seen text hashes to prevent duplicate chunks across synced collections
    seen_texts = set()

    for row_id, chunk_id, collection, text, name in rows:
        if not text:
            continue

        # Skip internal KB metadata description chunk
        if collection == "knowledge-bases":
            records.append(Record(
                timestamp=None, app="openwebui", type="document_chunk", status="live",
                content=text, source_file="vector_db/chroma.sqlite3", sha256="",
                details={"chunk_id": chunk_id, "collection": collection, "title": "Knowledge Base Metadata"}
            ))
            continue

        # Normalize whitespace to identify identical chunks across multiple collections
        norm_text = " ".join(text.split())
        if norm_text in seen_texts:
            continue
        seen_texts.add(norm_text)

        records.append(Record(
            timestamp=None, app="openwebui", type="document_chunk", status="live",
            content=text, source_file="vector_db/chroma.sqlite3", sha256="",
            details={"chunk_id": chunk_id, "collection": collection, "title": name, "row_id": row_id}))

    meta = {}  # embedding id -> {key: value}
    pages = {}
   
    for hit in recover(str(path), ["embedding_metadata"]):
        v = hit["values"]
        if not isinstance(v["key"], str) or not _KEY.fullmatch(v["key"]):
            continue
        value = next((x for x in (v["string_value"], v["int_value"], v["float_value"]) if x is not None), None)
        meta.setdefault(v["id"], {})[v["key"]] = value
        pages.setdefault(v["id"], (hit["where"], hit["page"], hit["partial"]))
    
    for emb_id, m in meta.items():
        text = m.get("chroma:document")
        if not isinstance(text, str) or not _readable(text):
            continue
        where, page, partial = pages[emb_id]
        records.append(Record(
            timestamp=None, app="openwebui", type="document_chunk", status="deleted_recovered",
            content=text, source_file="vector_db/chroma.sqlite3", sha256="",
            details={"title": m.get("name") or names.get(m.get("file_id")),
                     "file_id": m.get("file_id"),
                     "knowledge_id": m.get("knowledge_id"), "page": m.get("page"),
                     "recovered_from": f"{where} page {page}", "partial": partial}))


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []
    names = {}
    db_path = folder / "webui.db"
    if db_path.is_file():
        _parse_chats(db_path, records)
        _parse_chat_meta(db_path, records)
        _parse_files(db_path, records)
        names = {**_file_names(db_path), **_parse_deleted(db_path, records)}
    _parse_chroma(folder, records, names)

    # Rebuild documents from loose ChromaDB chunks
    chunk_records = [r for r in records if r.type == "document_chunk"]
    rebuilt_docs = rebuild(chunk_records)

    for doc in rebuilt_docs:
        if doc["chunks_recovered"] > 1:
            records.append(Record(
                timestamp=None,
                app="openwebui",
                type="document",
                status=doc["status"],
                content=doc["text"],
                source_file=f"Rebuilt from {doc['chunks_recovered']} ChromaDB vector chunks",
                sha256="",
                details={
                    "title": doc["title"],
                    "reconstructed": True,
                    "total_chunks": doc["chunks_recovered"],
                    "char_count": doc["char_count"]
                }
            ))

    return records


if __name__ == "__main__":
    import sys
    for r in parse(sys.argv[1]):
        print(f"[{r.status}] {r.type}: {r.content[:80]}")
