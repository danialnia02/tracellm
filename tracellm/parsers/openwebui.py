"""Open WebUI chats, files, knowledge bases and ChromaDB chunks.

Where Open WebUI keeps things (all under its data folder):
    webui.db                  chats, messages, the file list (with each file's extracted text),
                              knowledge bases and which file is in which chat / knowledge base
    uploads/<id>_<name>       the file exactly as the user uploaded it
    vector_db/chroma.sqlite3  the chunks. A file uploaded in a chat gets one collection,
                              "file-<file id>". A file put in a knowledge base gets that AND a
                              second copy of its chunks in the knowledge base's own collection.
                              The collection "knowledge-bases" holds one entry per knowledge
                              base (its name and description), not document text.
"""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from tracellm import sqlite_ro
from tracellm.recovery.rebuild import rebuild_records
from tracellm.recovery.sqlite_deleted import recover
from tracellm.record import Record


def _ts(epoch):
    """Open WebUI stores epoch-seconds (int or float)."""
    if not epoch:
        return None
    try:
        t = datetime.fromtimestamp(float(epoch), tz=timezone.utc)
    except (ValueError, OSError, OverflowError, TypeError):
        return None
    # a recovered row can carry overwritten bytes; a time outside this range is not a real one
    return t if 2000 <= t.year <= 2100 else None


def _connect(db_path):
    return sqlite_ro.connect(db_path, sqlite3.Row)


def _rows(db, sql):
    """Rows of a query, or [] when this Open WebUI version has no such table or column."""
    try:
        return db.execute(sql).fetchall()
    except sqlite3.DatabaseError:
        return []


def _json(value, default=None):
    """A JSON column's value. Recovered rows can hold damaged text, so nothing here raises."""
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value:
        return default
    try:
        return json.loads(value, strict=False)
    except (json.JSONDecodeError, TypeError):
        return default


def _text(content):
    """The words of a message. The content column is JSON: a quoted string ("hi"), or a list of
    parts for a message with images. A value that is not JSON (older versions, damaged rows) is
    returned as it is."""
    if content is None:
        return ""
    value = _json(content, default=content) if isinstance(content, str) else content
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(p.get("text", "") for p in value if isinstance(p, dict) and p.get("text"))
    return "" if value is None else str(value)


def _sources(value):
    """The documents an answer was given, as [{id, file_id, title, text}], one per piece of
    text. This is what ties a chat answer to a file, even after the file is deleted."""
    out = []
    for src in _json(value, []) or []:
        if not isinstance(src, dict):
            continue
        head = src.get("source") if isinstance(src.get("source"), dict) else {}
        texts = src.get("document") if isinstance(src.get("document"), list) else []
        metas = src.get("metadata") if isinstance(src.get("metadata"), list) else []
        for n, text in enumerate(texts or [None]):
            meta = metas[n] if n < len(metas) and isinstance(metas[n], dict) else {}
            file_id = meta.get("file_id") or head.get("id")
            out.append({"id": file_id, "file_id": file_id,
                        "title": meta.get("name") or head.get("name") or "source",
                        "text": text or "", "start": meta.get("start_index")})
    return out


def _files(value):
    """Files attached to a message, as [{id, name}]."""
    out = []
    for item in _json(value, []) or []:
        if not isinstance(item, dict):
            continue
        f = item.get("file") if isinstance(item.get("file"), dict) else item
        if f.get("id") or item.get("id"):
            out.append({"id": f.get("id") or item.get("id"),
                        "name": f.get("filename") or item.get("name") or (f.get("meta") or {}).get("name")})
    return out


def _message_details(msg_id, chat_id, model, files, sources, extra=None):
    details = {"msg_id": msg_id, "chat_id": chat_id, "model": model}
    if files:
        details["files"] = files
    if sources:
        details["sources"] = sources
    return {**details, **(extra or {})}


def _parse_chats(db_path, records):
    """Messages. Newer versions keep one row per message in chat_message; every version also
    keeps the whole conversation as JSON in chat.chat, which fills in anything the table lacks
    (and is the only copy on versions without the table)."""
    db = _connect(db_path)
    seen = set()
    # messages of an archived chat are not in the normal chat list, so they are hidden
    for row in _rows(db, "SELECT m.*, c.archived AS chat_archived FROM chat_message m "
                         "LEFT JOIN chat c ON c.id = m.chat_id ORDER BY m.created_at"):
        keys = row.keys()
        seen.add(row["id"])
        records.append(Record(
            timestamp=_ts(row["created_at"]),
            app="openwebui", type="prompt" if row["role"] == "user" else "chat",
            status="hidden" if row["chat_archived"] else "live",
            content=_text(row["content"]),
            source_file="webui.db", sha256="",
            details=_message_details(
                row["id"], row["chat_id"], row["model_id"],
                _files(row["files"]) if "files" in keys else [],
                _sources(row["sources"]) if "sources" in keys else []),
        ))
    for chat in _rows(db, "SELECT id, archived, chat FROM chat"):
        history = (_json(chat["chat"], {}) or {}).get("history") or {}
        for uid, m in (history.get("messages") or {}).items():
            msg_id = f"{chat['id']}-{uid}"
            if msg_id in seen or not isinstance(m, dict):
                continue
            records.append(Record(
                timestamp=_ts(m.get("timestamp")),
                app="openwebui", type="prompt" if m.get("role") == "user" else "chat",
                status="hidden" if chat["archived"] else "live",
                content=_text(m.get("content")),
                source_file="webui.db", sha256="",
                details=_message_details(msg_id, chat["id"], m.get("model"),
                                         _files(m.get("files")), _sources(m.get("sources")),
                                         {"read_from": "the conversation JSON in the chat table"}),
            ))


def _parse_chat_meta(db_path, records):
    """Chat-level metadata: titles, archived status."""
    db = _connect(db_path)
    for row in _rows(db, "SELECT id, title, created_at, archived FROM chat"):
        status = "hidden" if row["archived"] else "live"
        records.append(Record(
            timestamp=_ts(row["created_at"]),
            app="openwebui", type="event", status=status,
            content=f"chat: {row['title']}",
            source_file="webui.db", sha256="",
            details={"kind": "chat", "chat_id": row["id"], "archived": bool(row["archived"])},
        ))


def _sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(65536), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def _file_details(folder, v, links):
    """What a row of the file table says, for a live row or a recovered one."""
    meta, file_id = _json(v.get("meta"), {}) or {}, v.get("id")
    details = {"kind": "upload", "file_id": file_id, "doc_key": file_id, "title": v.get("filename"),
               "size": meta.get("size"), "content_type": meta.get("content_type"),
               "collection": meta.get("collection_name")}
    name = Path(str(v.get("path") or "").replace("\\", "/")).name
    if name:
        details["upload_path"] = f"uploads/{name}"
        on_disk = folder / "uploads" / name
        details["upload_present"] = on_disk.is_file()
        if on_disk.is_file():
            details["upload_sha256"] = _sha256(on_disk)
    details.update({k: ids for k, ids in links.get(file_id, {}).items() if ids})
    return {k: val for k, val in details.items() if val is not None}


def _links(db):
    """{file id: {"chats": [chat ids], "knowledge": [knowledge base ids]}} from the two link tables."""
    links = {}
    for row in _rows(db, "SELECT chat_id, file_id FROM chat_file"):
        links.setdefault(row["file_id"], {}).setdefault("chats", []).append(row["chat_id"])
    for row in _rows(db, "SELECT knowledge_id, file_id FROM knowledge_file"):
        links.setdefault(row["file_id"], {}).setdefault("knowledge", []).append(row["knowledge_id"])
    return links


def _file_records(folder, v, links, status, records, extra=None):
    """A `file` Record for the row, and a `document` Record holding the text Open WebUI
    extracted from the file (kept in the row's data column), when there is any."""
    details = {**_file_details(folder, v, links), **(extra or {})}
    records.append(Record(
        timestamp=_ts(v.get("created_at")),
        app="openwebui", type="file", status=status,
        content=v.get("filename") or "",
        source_file="webui.db", sha256="", details=details,
    ))
    text = (_json(v.get("data"), {}) or {}).get("content")
    if isinstance(text, str) and text:
        records.append(Record(
            timestamp=_ts(v.get("created_at")),
            app="openwebui", type="document", status=status,
            content=text, source_file="webui.db", sha256="",
            details={"kind": "extracted_text", "file_id": v.get("id"), "doc_key": v.get("id"),
                     "title": v.get("filename"), **(extra or {})},
        ))
        return text
    return None


def _parse_files(folder, db_path, records):
    """Uploaded files tracked in the DB. Returns {file id: extracted text}."""
    db = _connect(db_path)
    links, texts = _links(db), {}
    for row in _rows(db, "SELECT * FROM file"):
        v = dict(row)
        text = _file_records(folder, v, links, "live", records)
        if text:
            texts[v["id"]] = text
    return texts


def _parse_knowledge(db_path, records):
    """Knowledge bases that exist now. Returns {knowledge base id: name}."""
    db = _connect(db_path)
    members = {}
    for row in _rows(db, "SELECT knowledge_id, file_id FROM knowledge_file"):
        members.setdefault(row["knowledge_id"], []).append(row["file_id"])
    names = {}
    for row in _rows(db, "SELECT id, name, description, created_at FROM knowledge"):
        names[row["id"]] = row["name"]
        records.append(Record(
            timestamp=_ts(row["created_at"]),
            app="openwebui", type="event", status="live",
            content=f"knowledge base: {row['name']}",
            source_file="webui.db", sha256="",
            details={"kind": "knowledge", "knowledge_id": row["id"], "name": row["name"],
                     "description": row["description"], "files": members.get(row["id"], [])},
        ))
    return names


def _walk(value):
    """Every dict inside a JSON value."""
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from _walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v)


def _knowledge_from_chats(db_path, records, known):
    """Knowledge bases that are gone but named in a chat that used them.

    When a chat uses a knowledge base, Open WebUI copies its id, name and description into the
    message. After the knowledge base is deleted (and its row overwritten), that copy is still
    there for as long as the chat is. Returns {knowledge base id: name} for the ones found."""
    db = _connect(db_path)
    seen = {}
    queries = ["SELECT chat_id, files, sources FROM chat_message", "SELECT id AS chat_id, chat FROM chat"]
    for q in queries:
        for row in _rows(db, q):
            for col in [k for k in row.keys() if k != "chat_id"]:
                for d in _walk(_json(row[col], None)):
                    kid, name = d.get("id"), d.get("name")
                    if (d.get("type") == "collection" and isinstance(kid, str) and isinstance(name, str)
                            and kid not in known and kid not in seen):
                        seen[kid] = (name, d.get("description"), row["chat_id"])
    for kid, (name, description, chat_id) in seen.items():
        records.append(Record(
            timestamp=None, app="openwebui", type="event", status="deleted_recovered",
            content=f"knowledge base: {name}", source_file="webui.db", sha256="",
            details={"kind": "knowledge", "knowledge_id": kid, "name": name,
                     "description": description, "files": [], "named_in_chat": chat_id,
                     "recovered_from": "named in a chat that used it (the knowledge base row is gone)"}))
    return {kid: v[0] for kid, v in seen.items()}


def _file_names(db_path):
    """{file id: file name} for the files still in webui.db."""
    db = _connect(db_path)
    return {row["id"]: row["filename"] for row in _rows(db, "SELECT id, filename FROM file")}


def _parse_deleted(folder, db_path, records):
    """Rows the user deleted from webui.db, found in older page versions (the database runs in
    WAL mode, so earlier copies of every page are still in the file) and in unused space.
    Returns ({file id: file name}, {file id: extracted text}, {knowledge base id: name}) for
    the deleted files and knowledge bases, to name and check their ChromaDB chunks."""
    names, texts, knowledge_names = {}, {}, {}
    from_chat_json = {}  # message id -> (chat id, message, where its chat row was found)
    hits = recover(str(db_path), ["chat", "chat_message", "file", "knowledge", "knowledge_file"])
    # chat_file has the same 7 columns as knowledge_file, so a recovered link row is read by
    # what its second id points at: a knowledge base, or a chat (live or recovered)
    db = _connect(db_path)
    knowledge_ids = {r["id"] for r in _rows(db, "SELECT id FROM knowledge")}
    knowledge_ids |= {h["values"]["id"] for h in hits if h["table"] == "knowledge"}
    chat_ids = {r["id"] for r in _rows(db, "SELECT id FROM chat")}
    chat_ids |= {h["values"]["id"] for h in hits if h["table"] == "chat"}
    links = _links(db)
    # a link row that is still in either link table is not deleted, whichever table the
    # recovery matched it to
    live_links = {r["id"] for r in _rows(db, "SELECT id FROM chat_file")}
    live_links |= {r["id"] for r in _rows(db, "SELECT id FROM knowledge_file")}
    for hit in hits:
        v, table = hit["values"], hit["table"]
        if table == "knowledge_file" and v["id"] in live_links:
            continue
        where = {"recovered_from": f"{hit['where']} page {hit['page']}", "partial": hit["partial"]}
        if v.get("created_at") is not None and _ts(v["created_at"]) is None:
            where.update(partial=True, damaged="created_at unreadable")  # its bytes were overwritten
        if table == "file":
            names[v["id"]] = v["filename"]
            text = _file_records(folder, v, links, "deleted_recovered", records, where)
            if text:
                texts[v["id"]] = text
            continue
        if table == "chat_message":
            rtype, content = ("prompt" if v["role"] == "user" else "chat"), _text(v["content"])
            extra = _message_details(v["id"], v["chat_id"], v["model_id"],
                                     _files(v.get("files")), _sources(v.get("sources")))
        elif table == "chat":
            rtype, content = "event", f"chat: {v['title']}"
            extra = {"kind": "chat", "chat_id": v["id"], "archived": bool(v["archived"])}
            # the row also holds the whole conversation as JSON: when it came back whole, the
            # messages are read from it (the per-message rows may not have survived)
            history = (_json(v.get("chat"), {}) or {}).get("history") or {}
            for uid, m in (history.get("messages") or {}).items():
                if isinstance(m, dict):
                    from_chat_json[f"{v['id']}-{uid}"] = (v["id"], m, where)
        elif table == "knowledge":
            rtype, content = "event", f"knowledge base: {v['name']}"
            extra = {"kind": "knowledge", "knowledge_id": v["id"], "name": v["name"],
                     "description": v.get("description")}
            knowledge_names[v["id"]] = v["name"]
        elif v["knowledge_id"] in knowledge_ids:
            rtype, content = "event", f"knowledge base {v['knowledge_id']} held file {v['file_id']}"
            extra = {"kind": "knowledge_file", "knowledge_id": v["knowledge_id"], "file_id": v["file_id"]}
        elif v["knowledge_id"] in chat_ids:
            rtype, content = "event", f"chat {v['knowledge_id']} had file {v['file_id']} attached"
            extra = {"kind": "chat_file", "chat_id": v["knowledge_id"], "file_id": v["file_id"]}
        else:
            continue
        records.append(Record(
            timestamp=_ts(v.get("created_at")),
            app="openwebui", type=rtype, status="deleted_recovered",
            content=content,
            source_file="webui.db", sha256="",
            details={**extra, **where},
        ))
    known = {r.details.get("msg_id") for r in records if r.type in ("prompt", "chat")}
    for msg_id, (chat_id, m, where) in from_chat_json.items():
        if msg_id in known or not _text(m.get("content")):
            continue
        records.append(Record(
            timestamp=_ts(m.get("timestamp")),
            app="openwebui", type="prompt" if m.get("role") == "user" else "chat",
            status="deleted_recovered", content=_text(m.get("content")),
            source_file="webui.db", sha256="",
            details=_message_details(msg_id, chat_id, m.get("model"), _files(m.get("files")),
                                     _sources(m.get("sources")),
                                     {**where, "read_from": "the conversation JSON in the recovered chat row"}),
        ))
    return names, texts, knowledge_names


_KEY = re.compile(r"[\w:.\-]{1,80}")
# the keys Open WebUI and ChromaDB write for a chunk. A tiny recovered row (a chunk's position
# or file size is a few bytes) only counts when its key is one of these.
_CHUNK_KEYS = {"chroma:document", "name", "source", "file_id", "start_index", "size", "content_type",
               "created_by", "hash", "file_hash", "embedding_config", "knowledge_id", "page",
               "page_label", "total_pages", "title", "author", "language"}
_UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


def _readable(text):
    return bool(text) and sum(32 <= ord(c) < 127 or c in "\n\t" or ord(c) > 160 for c in text) / len(text) > 0.9


def _chroma_time(value):
    """embeddings.created_at is SQLite's CURRENT_TIMESTAMP: 'YYYY-MM-DD HH:MM:SS' in UTC."""
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _collection_kind(name, knowledge_names):
    if name == "knowledge-bases":
        return "knowledge_index"
    if str(name).startswith("file-"):
        return "file"
    if name in knowledge_names or _UUID.fullmatch(str(name) or ""):
        return "knowledge"
    return "other"


def _chunk_details(m, names):
    """The details every chunk carries, live or recovered, from its ChromaDB metadata."""
    file_id = m.get("file_id")
    start = m.get("start_index")
    size, kind = m.get("size"), str(m.get("content_type") or "")
    details = {"title": m.get("name") or m.get("source") or names.get(file_id),
               "file_id": file_id, "doc_key": file_id,
               "start": start if isinstance(start, int) else None,
               # a plain-text file's size in bytes is (near enough) its length in characters
               "doc_chars": size if isinstance(size, int) and size > 0 and kind.startswith("text/") else None,
               "page": m.get("page")}
    return {k: v for k, v in details.items() if v is not None}


def _parse_chroma(folder, records, names, knowledge_names):
    """Document chunks in vector_db/chroma.sqlite3. ChromaDB keeps each chunk's text in
    embedding_metadata under the key 'chroma:document', beside its file name, file id and its
    character position in the file ('start_index'). Every copy of a chunk is reported with the
    collection it is in; the rebuild step then uses one copy per file. Deleted chunks are
    rebuilt from the metadata rows the delete left behind; a row whose key is not readable is
    junk from the search-index tables and is skipped."""
    path = folder / "vector_db" / "chroma.sqlite3"
    if not path.is_file():
        return
    db = _connect(path)
    live_meta = {}  # embedding row id -> {key: value}
    for row in _rows(db, "SELECT id, key, string_value, int_value, float_value FROM embedding_metadata"):
        value = next((x for x in (row["string_value"], row["int_value"], row["float_value"]) if x is not None), None)
        live_meta.setdefault(row["id"], {})[row["key"]] = value
    live_texts = set()
    for row in _rows(db, "SELECT e.id, e.embedding_id, e.created_at, c.name FROM embeddings e "
                         "JOIN segments s ON s.id = e.segment_id "
                         "JOIN collections c ON c.id = s.collection ORDER BY e.id"):
        m = live_meta.get(row["id"], {})
        text = m.get("chroma:document")
        if not isinstance(text, str) or not text:
            continue
        kind = _collection_kind(row["name"], knowledge_names)
        when = _chroma_time(row["created_at"])
        if kind == "knowledge_index":
            # one entry per knowledge base: its name and description, used to search for it
            records.append(Record(
                timestamp=when, app="openwebui", type="event", status="live",
                content=f"knowledge base search entry: {' / '.join(text.split(chr(10) * 2))}",
                source_file="vector_db/chroma.sqlite3", sha256="",
                details={"kind": "knowledge_index", "knowledge_id": row["embedding_id"],
                         "collection": row["name"], "text": text}))
            continue
        live_texts.add((m.get("file_id"), text))
        details = {"chunk_id": row["embedding_id"], "collection": row["name"],
                   "collection_kind": kind, "seq": row["id"], **_chunk_details(m, names)}
        if kind == "knowledge":
            details["knowledge_id"] = row["name"]
            details["knowledge_name"] = knowledge_names.get(row["name"])
        if when:
            details["added_at"] = when.isoformat()
        details.setdefault("doc_key", row["name"])
        records.append(Record(
            timestamp=when, app="openwebui", type="document_chunk", status="live",
            content=text, source_file="vector_db/chroma.sqlite3", sha256="", details=details))

    meta = {}  # embedding row id -> {key: value}
    pages = {}
    # the rows that say where a chunk starts are about 20 bytes, below the size the recovery
    # normally trusts, so they are asked for and then held to the known keys
    for hit in recover(str(path), ["embedding_metadata"], min_payload=12):
        v = hit["values"]
        if not isinstance(v["key"], str) or not _KEY.fullmatch(v["key"]):
            continue
        if v["key"] not in _CHUNK_KEYS and len(v["key"]) + len(str(v["string_value"] or "")) < 40:
            continue
        if not isinstance(v["id"], int):
            continue
        value = next((x for x in (v["string_value"], v["int_value"], v["float_value"]) if x is not None), None)
        meta.setdefault(v["id"], {})[v["key"]] = value
        pages.setdefault(v["id"], (hit["where"], hit["page"], hit["partial"]))
    for emb_id, m in meta.items():
        text = m.get("chroma:document")
        if not isinstance(text, str) or not _readable(text):
            continue
        if (m.get("file_id"), text) in live_texts and live_meta.get(emb_id, {}).get("chroma:document") == text:
            continue  # an old copy of a row that is still there, not a deleted chunk
        where, page, partial = pages[emb_id]
        # a knowledge base's own search entry ("<name>\n\n<description>") is deleted with it; it is
        # not a document chunk, so it is reported as that knowledge base's entry
        kb = None if m.get("file_id") else next(
            (e for e in records if e.type == "event" and e.details.get("kind") == "knowledge"
             and " ".join(text.split()) == " ".join(f"{e.details.get('name') or ''} {e.details.get('description') or ''}".split())),
            None)
        if kb is not None:
            records.append(Record(
                timestamp=None, app="openwebui", type="event", status="deleted_recovered",
                content=f"knowledge base search entry: {' / '.join(text.split(chr(10) * 2))}",
                source_file="vector_db/chroma.sqlite3", sha256="",
                details={"kind": "knowledge_index", "knowledge_id": kb.details.get("knowledge_id"), "text": text,
                         "recovered_from": f"{where} page {page}", "partial": partial}))
            continue
        # the chunk's own id went with the deleted embeddings row; its row number names it instead
        details = {"chunk_id": f"row-{emb_id}", "seq": emb_id if isinstance(emb_id, int) else None,
                   **_chunk_details(m, names),
                   "knowledge_id": m.get("knowledge_id"),
                   "recovered_from": f"{where} page {page}", "partial": partial}
        records.append(Record(
            timestamp=None, app="openwebui", type="document_chunk", status="deleted_recovered",
            content=text, source_file="vector_db/chroma.sqlite3", sha256="",
            details={k: v for k, v in details.items() if v is not None}))


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []
    names, texts, knowledge_names = {}, {}, {}

    def step(fn, *args):
        """Run one extraction step; a step that fails (a table another Open WebUI version
        lacks, a damaged file) is reported and skipped instead of losing every other record."""
        try:
            return fn(*args)
        except Exception as e:
            print(f"      warning: Open WebUI step {fn.__name__} skipped ({e})")

    db_path = folder / "webui.db"
    if db_path.is_file():
        step(_parse_chats, db_path, records)
        step(_parse_chat_meta, db_path, records)
        texts = step(_parse_files, folder, db_path, records) or {}
        knowledge_names = step(_parse_knowledge, db_path, records) or {}
        gone = step(_parse_deleted, folder, db_path, records) or ({}, {}, {})
        names = {**(step(_file_names, db_path) or {}), **gone[0]}
        texts = {**gone[1], **texts}
        knowledge_names = {**gone[2], **knowledge_names}
        knowledge_names = {**(step(_knowledge_from_chats, db_path, records, knowledge_names) or {}),
                           **knowledge_names}
    step(_parse_chroma, folder, records, names, knowledge_names)

    # Rebuild each file from its chunks. The text Open WebUI extracted at upload is in the file
    # row, so where that row is still readable the rebuilt text is checked against it.
    records.extend(step(rebuild_records, "openwebui", records, texts) or [])

    # links between a knowledge base or chat and a file are read before every name is known;
    # now that they are, the link says which knowledge base and which file (ids stay in details)
    kb_name = {e.details["knowledge_id"]: e.details.get("name") for e in records
               if e.type == "event" and e.details.get("kind") == "knowledge" and e.details.get("knowledge_id")}
    file_name = {r.details["file_id"]: r.details.get("title") or r.content for r in records
                 if r.type == "file" and r.details.get("file_id")}
    for e in records:
        k = e.details.get("kind")
        if e.type == "event" and k == "knowledge_file":
            e.content = (f"knowledge base {kb_name.get(e.details['knowledge_id']) or e.details['knowledge_id']} "
                         f"held file {file_name.get(e.details['file_id']) or e.details['file_id']}")
        elif e.type == "event" and k == "chat_file":
            e.content = f"a chat had file {file_name.get(e.details['file_id']) or e.details['file_id']} attached"
    return records


def _selftest():
    """A small Open WebUI data folder built with the app's own table layouts: one file in a
    knowledge base (chunks stored twice), one file uploaded in a chat, then the second file
    and its chunks are deleted."""
    import tempfile
    import time

    def chunks_of(text, size=900, overlap=100):
        out, start = [], 0
        while start < len(text):
            out.append((start, text[start:start + size]))
            start += size - overlap
        return out

    kept = " ".join(f"alpha{n}" for n in range(2500))
    gone = " ".join(f"omega{n}" for n in range(2500))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        (folder / "vector_db").mkdir()
        (folder / "uploads").mkdir()
        web = sqlite3.connect(folder / "webui.db")
        web.executescript("""
            CREATE TABLE chat (id VARCHAR, user_id VARCHAR, title TEXT, created_at BIGINT, updated_at BIGINT,
                share_id TEXT, archived BOOLEAN, chat JSON);
            CREATE TABLE chat_message (id TEXT, chat_id TEXT, user_id TEXT, role TEXT, parent_id TEXT,
                content JSON, output JSON, model_id TEXT, files JSON, sources JSON, created_at BIGINT);
            CREATE TABLE file (id VARCHAR, user_id VARCHAR, filename TEXT, meta JSON, created_at BIGINT,
                hash TEXT, data JSON, updated_at BIGINT, path TEXT);
            CREATE TABLE knowledge (id TEXT, user_id TEXT, name TEXT, description TEXT, meta JSON,
                created_at BIGINT, updated_at BIGINT, data JSON);
            CREATE TABLE knowledge_file (id TEXT, user_id TEXT, knowledge_id TEXT, file_id TEXT,
                created_at BIGINT, updated_at BIGINT, directory_id TEXT);
            CREATE TABLE chat_file (id TEXT, user_id TEXT, chat_id TEXT, file_id TEXT, message_id TEXT,
                created_at BIGINT, updated_at BIGINT);
        """)
        chroma = sqlite3.connect(folder / "vector_db" / "chroma.sqlite3")
        chroma.executescript("""
            CREATE TABLE collections (id TEXT PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE segments (id TEXT PRIMARY KEY, type TEXT NOT NULL, scope TEXT NOT NULL, collection TEXT NOT NULL);
            CREATE TABLE embeddings (id INTEGER PRIMARY KEY, segment_id TEXT NOT NULL, embedding_id TEXT NOT NULL,
                seq_id BLOB NOT NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE embedding_metadata (id INTEGER REFERENCES embeddings(id), key TEXT NOT NULL,
                string_value TEXT, int_value INTEGER, float_value REAL, bool_value INTEGER, PRIMARY KEY (id, key));
        """)
        now = int(time.time())

        def collection(name):
            chroma.execute("INSERT INTO collections VALUES (?, ?)", ("col-" + name, name))
            chroma.execute("INSERT INTO segments VALUES (?, 'metadata', 'METADATA', ?)", ("seg-" + name, "col-" + name))
            return "seg-" + name

        def embed(seg, file_id, name, text, spaced=False):
            for start, piece in chunks_of(text):
                rid = chroma.execute("INSERT INTO embeddings (segment_id, embedding_id, seq_id) VALUES (?, ?, ?)",
                                     (seg, f"{seg}-{start}", b"1")).lastrowid
                for key, sv, iv in (("chroma:document", piece.replace(" ", "  ", 1) if spaced else piece, None),
                                    ("name", name, None), ("file_id", file_id, None), ("start_index", None, start),
                                    ("size", None, len(text)), ("content_type", "text/plain", None)):
                    chroma.execute("INSERT INTO embedding_metadata (id, key, string_value, int_value) VALUES (?,?,?,?)",
                                   (rid, key, sv, iv))

        def add_file(file_id, name, text):
            web.execute("INSERT INTO file VALUES (?,?,?,?,?,?,?,?,?)",
                        (file_id, "u1", name, json.dumps({"name": name, "size": len(text), "content_type": "text/plain"}),
                         now, "h", json.dumps({"status": "completed", "content": text}), now, f"/app/backend/data/uploads/{file_id}_{name}"))
            (folder / "uploads" / f"{file_id}_{name}").write_text(text, encoding="utf-8")
            embed(collection(f"file-{file_id}"), file_id, name, text)

        web.execute("INSERT INTO knowledge VALUES ('kb1','u1','case notes','notes for the case',NULL,?,?,NULL)", (now, now))
        add_file("f-keep", "kept.txt", kept)
        web.execute("INSERT INTO knowledge_file VALUES ('kf1','u1','kb1','f-keep',?,?,NULL)", (now, now))
        embed(collection("kb1"), "f-keep", "kept.txt", kept, spaced=True)
        add_file("f-gone", "gone.txt", gone)
        web.execute("INSERT INTO chat VALUES ('c1','u1','About the file',?,?,NULL,0,'{}')", (now, now))
        web.execute("INSERT INTO chat_file VALUES ('cf1','u1','c1','f-gone','m1',?,?)", (now, now))
        web.execute("INSERT INTO chat_message VALUES ('c1-m1','c1','u1','user',NULL,?,NULL,NULL,?,NULL,?)",
                    (json.dumps("what is this file"), json.dumps([{"type": "file", "file": {"id": "f-gone", "filename": "gone.txt"}}]), now))
        web.execute("INSERT INTO chat_message VALUES ('c1-m2','c1','u1','assistant','m1',?,NULL,'tiny',NULL,?,?)",
                    (json.dumps("It is a list of omega words."),
                     json.dumps([{"source": {"id": "f-gone", "name": "gone.txt"}, "document": ["omega0 omega1"],
                                  "metadata": [{"file_id": "f-gone", "name": "gone.txt", "start_index": 0}]}]), now))
        web.commit()
        chroma.commit()

        # the user deletes gone.txt: its row, its upload and its chunks
        ids = [r[0] for r in chroma.execute("SELECT id FROM embedding_metadata WHERE key='file_id' AND string_value='f-gone'")]
        chroma.executemany("DELETE FROM embedding_metadata WHERE id = ?", [(i,) for i in ids])
        chroma.executemany("DELETE FROM embeddings WHERE id = ?", [(i,) for i in ids])
        chroma.execute("DELETE FROM segments WHERE id = 'seg-file-f-gone'")
        chroma.execute("DELETE FROM collections WHERE name = 'file-f-gone'")
        web.execute("DELETE FROM file WHERE id = 'f-gone'")
        (folder / "uploads" / "f-gone_gone.txt").unlink()
        web.commit()
        chroma.commit()
        web.close()
        chroma.close()

        before = sorted(p.name for p in folder.rglob("*"))
        got = parse(str(folder))
        assert sorted(p.name for p in folder.rglob("*")) == before, "the evidence folder was changed"

        ask = next(r for r in got if r.type == "prompt")
        assert ask.content == "what is this file" and ask.details["files"][0]["id"] == "f-gone", ask
        answer = next(r for r in got if r.type == "chat")
        assert answer.content == "It is a list of omega words." and answer.details["sources"][0]["file_id"] == "f-gone"
        kb = next(r for r in got if r.details.get("kind") == "knowledge")
        assert kb.details["name"] == "case notes" and kb.details["files"] == ["f-keep"]
        live = [r for r in got if r.type == "document_chunk" and r.status == "live"]
        assert {r.details["collection_kind"] for r in live} == {"file", "knowledge"}  # both copies reported
        rebuilt = {r.details["title"]: r for r in got if r.details.get("reconstructed")}
        keep = rebuilt["kept.txt"]
        assert keep.status == "live" and " ".join(keep.content.split()) == kept, keep.details
        assert keep.details["chunk_copies"] == 2 * keep.details["total_chunks"] and keep.details["percent_recovered"] == 100.0
        # how many deleted chunks come back depends on which database pages SQLite reused, so
        # the check is on what must hold: most of them, each one real, in order, honestly counted
        back = [r for r in got if r.type == "document_chunk" and r.status == "deleted_recovered"]
        total = len(chunks_of(gone))
        assert len(back) >= total // 2, f"only {len(back)} of {total} deleted chunks recovered"
        lost = next(r for r in got if r.details.get("reconstructed") and r.status == "deleted_recovered")
        assert "position" in lost.details["order_method"] and 0 < lost.details["percent_recovered"] <= 100
        # a row can come back with its tail overwritten by other text and nothing to show it;
        # the rebuild must then say so rather than present the text as sound
        unreal = [r for r in back if not r.details.get("partial") and r.content not in gone]
        assert not unreal or lost.details["suspect_joins"] > 0, "damaged text was presented as sound"
        if not lost.details["suspect_joins"]:
            found = [gone.find(piece) for piece in lost.content.split("\n\n")]
            assert -1 not in found and found == sorted(found), "the rebuilt text is not in reading order"
        if lost.details["total_chunks"] == total:
            assert lost.content == gone and lost.details["gaps"] == 0
    print("selftest ok")


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        _selftest()
    else:
        for r in parse(sys.argv[1]):
            print(f"[{r.status}] {r.type}: {r.content[:80]}")
