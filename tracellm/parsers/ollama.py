"""Ollama: CLI prompts, desktop-app chats, installed models and the server log. Owner: Danial.

Ollama keeps its data in two folders, and this parser reads whichever one it is given:

    ~/.ollama                       history            every prompt typed at `ollama run`
      (the "ollama" app)            models/manifests/  one small file per installed model
    the app's own data folder       db.sqlite          chats typed into the Ollama desktop app
      (the "ollama_app" app;        server.log         every request the server answered, with
       %LOCALAPPDATA%\\Ollama                           its time: when a model was pulled, and
       on Windows)                                     when any program asked it to chat

Ollama does not store what other programs (Open WebUI, AnythingLLM) send it over the API: the
server log only shows that a chat request arrived, and when.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tracellm.record import Record


def _parse_history(folder, records):
    """CLI prompt history (one prompt per line, no timestamps)."""
    history = folder / "history"
    if not history.is_file():
        return
    for line_no, line in enumerate(history.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        records.append(Record(
            timestamp=None,
            app="ollama",
            type="prompt",
            status="live",
            content=line,
            source_file="history",
            sha256="",
            details={"kind": "cli_history", "line": line_no},
        ))


def _parse_models(folder, records):
    """Installed models: manifests under models/manifests/<registry>/<namespace>/<model>/<tag>."""
    root = folder / "models" / "manifests"
    if not root.is_dir():
        return
    for tag_file in sorted(p for p in root.rglob("*") if p.is_file()):
        parts = tag_file.relative_to(root).parts
        if len(parts) < 2:
            continue
        try:
            data = json.loads(tag_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(data, dict):
            continue
        layers = data.get("layers") or []
        mtime = datetime.fromtimestamp(tag_file.stat().st_mtime, tz=timezone.utc)
        records.append(Record(
            timestamp=mtime,
            app="ollama",
            type="model",
            status="live",
            content=f"{parts[-2]}:{parts[-1]}",
            source_file=str(tag_file.relative_to(folder).as_posix()),
            sha256="",
            details={
                "kind": "model",
                "registry": "/".join(parts[:-2]),
                "schema_version": data.get("schemaVersion"),
                "layers": len(layers),
                "size": sum(l.get("size", 0) for l in layers if isinstance(l, dict)),
                "time_is": "manifest file modified time (when the model was pulled)",
            },
        ))


def _time(value):
    """A time from the app database. Go writes '2026-11-12 00:16:25.6369211+08:00'; SQLite's own
    default is 'YYYY-MM-DD HH:MM:SS' in UTC. Returns timezone-aware UTC, or None."""
    if isinstance(value, (int, float)) and value > 0:
        try:
            t = datetime.fromtimestamp(value, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
        return t if 2000 <= t.year <= 2100 else None
    m = re.match(r"(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(?:\.(\d+))?\s*(Z|[+-]\d\d:?\d\d)?", str(value or ""))
    if not m:
        return None
    try:
        t = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    if not 2000 <= t.year <= 2100:
        return None  # overwritten bytes in a recovered row, not a real time
    t = t.replace(microsecond=int((m.group(3) or "0")[:6].ljust(6, "0")))
    zone = m.group(4)
    if zone and zone != "Z":
        sign = 1 if zone[0] == "+" else -1
        hours, minutes = int(zone[1:3]), int(zone[-2:])
        return (t - sign * timedelta(hours=hours, minutes=minutes)).replace(tzinfo=timezone.utc)
    return t.replace(tzinfo=timezone.utc)


def _message_record(v, title, status, extra=None):
    return Record(
        timestamp=_time(v.get("created_at")),
        app="ollama",
        type="prompt" if v.get("role") == "user" else "chat",
        status=status,
        content=v.get("content") or "",
        source_file="db.sqlite", sha256="",
        details={"kind": "app_chat", "msg_id": v.get("id"), "chat_id": v.get("chat_id"),
                 "chat_title": title, "model": v.get("model_name"),
                 **({"thinking": v["thinking"]} if v.get("thinking") else {}), **(extra or {})},
    )


def _parse_app_db(folder, records):
    """Chats typed into the Ollama desktop app (db.sqlite), and the ones deleted from it. The
    database runs in WAL mode, so a deleted chat can survive in older page versions."""
    import sqlite3

    from tracellm import sqlite_ro
    from tracellm.recovery.sqlite_deleted import recover

    path = folder / "db.sqlite"
    if not path.is_file():
        return
    db = sqlite_ro.connect(path, sqlite3.Row)
    titles = {}
    try:
        for row in db.execute("SELECT id, title, created_at FROM chats"):
            titles[row["id"]] = row["title"]
            records.append(Record(
                timestamp=_time(row["created_at"]), app="ollama", type="event", status="live",
                content=f"chat: {row['title']}", source_file="db.sqlite", sha256="",
                details={"kind": "chat", "chat_id": row["id"]}))
        for row in db.execute("SELECT * FROM messages ORDER BY id"):
            v = dict(row)
            records.append(_message_record(v, titles.get(v.get("chat_id")), "live"))
        for row in db.execute("SELECT a.id, a.message_id, a.filename, length(a.data) AS size, m.chat_id, "
                              "m.created_at FROM attachments a LEFT JOIN messages m ON m.id = a.message_id"):
            records.append(Record(
                timestamp=_time(row["created_at"]), app="ollama", type="file", status="live",
                content=row["filename"] or "", source_file="db.sqlite", sha256="",
                details={"kind": "app_attachment", "msg_id": row["message_id"],
                         "chat_id": row["chat_id"], "size": row["size"]}))
    except sqlite3.DatabaseError as e:
        print(f"      warning: Ollama app database not fully read ({e})")
    finally:
        db.close()

    hits = recover(str(path), ["chats", "messages"])
    for hit in hits:
        if hit["table"] == "chats":
            titles.setdefault(hit["values"]["id"], hit["values"]["title"])
    for hit in hits:
        v = hit["values"]
        where = {"recovered_from": f"{hit['where']} page {hit['page']}", "partial": hit["partial"]}
        if v.get("created_at") is not None and _time(v["created_at"]) is None:
            where.update(partial=True, damaged="created_at unreadable")  # its bytes were overwritten
        if hit["table"] == "chats":
            records.append(Record(
                timestamp=_time(v.get("created_at")), app="ollama", type="event",
                status="deleted_recovered", content=f"chat: {v['title']}",
                source_file="db.sqlite", sha256="",
                details={"kind": "chat", "chat_id": v["id"], **where}))
        elif v.get("role") in ("user", "assistant", "system", "tool"):
            records.append(_message_record(v, titles.get(v.get("chat_id")), "deleted_recovered", where))


# what each server request means to an examiner; requests not listed here are housekeeping
_REQUESTS = {
    "/api/chat": "chat request answered by the Ollama server",
    "/api/generate": "prompt answered by the Ollama server (ollama run, or another program)",
    "/v1/chat/completions": "chat request answered by the Ollama server (OpenAI-style API)",
    "/v1/completions": "prompt answered by the Ollama server (OpenAI-style API)",
    "/api/embed": "text sent to the Ollama server to be embedded",
    "/api/embeddings": "text sent to the Ollama server to be embedded",
    "/api/pull": "model download requested",
    "/api/delete": "model deleted",
    "/api/create": "model created",
}
_GIN = re.compile(r"\[GIN\] (\d{4})/(\d\d)/(\d\d) - (\d\d):(\d\d):(\d\d) \| *(\d+) \| *([^|]+?) \| *([^|]+?) \| *(\w+) +\"([^\"]+)\"")
_STAMP = re.compile(r"^time=\d{4}-\d\d-\d\dT[\d:.]+([+-]\d\d:\d\d|Z)")


def _parse_server_logs(folder, records):
    """Requests the Ollama server answered. A request line has only the machine's local time;
    the log's own lines carry the UTC offset, so the nearest one above gives the zone."""
    for log in sorted(folder.glob("server*.log")) + sorted(folder.glob("logs/server*.log")):
        offset = None
        try:
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line_no, line in enumerate(lines, 1):
            m = _STAMP.match(line)
            if m:
                zone = m.group(1)
                offset = timedelta(0) if zone == "Z" else (
                    (1 if zone[0] == "+" else -1) * timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6])))
                continue
            g = _GIN.search(line)
            if not g:
                continue
            y, mo, d, h, mi, s, status, took, client, verb, url = g.groups()
            what = _REQUESTS.get(url.split("?")[0])
            if not what:
                continue
            local = datetime(int(y), int(mo), int(d), int(h), int(mi), int(s))
            records.append(Record(
                timestamp=(local - offset).replace(tzinfo=timezone.utc) if offset is not None else None,
                app="ollama", type="event", status="live",
                content=what, source_file=log.relative_to(folder).as_posix(), sha256="",
                details={"kind": "server_request", "request": f"{verb} {url}", "http_status": int(status),
                         "took": took.strip(), "client": client.strip(), "line": line_no,
                         "local_time": local.isoformat(sep=" "),
                         **({} if offset is not None else {"time_note": "log gives no UTC offset"})},
            ))


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []
    for fn in (_parse_history, _parse_models, _parse_app_db, _parse_server_logs):
        try:
            fn(folder, records)
        except Exception as e:
            print(f"      warning: Ollama step {fn.__name__} skipped ({e})")
    return records


def _selftest():
    import sqlite3
    import tempfile

    assert _time("2026-11-12 00:16:25.6369211+08:00") == datetime(2026, 11, 11, 16, 16, 25, 636921, tzinfo=timezone.utc)
    assert _time("2026-11-12 00:16:25") == datetime(2026, 11, 12, 0, 16, 25, tzinfo=timezone.utc)
    assert _time("") is None and _time("not a time") is None

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "history").write_text("what is the admin password\n\n/bye\n", encoding="utf-8")
        tag = tmp / "models" / "manifests" / "registry.ollama.ai" / "library" / "qwen2.5"
        tag.mkdir(parents=True)
        (tag / "0.5b").write_text('{"schemaVersion": 2, "layers": [{"size": 100}, {"size": 20}]}', encoding="utf-8")
        (tmp / "server.log").write_text(
            'time=2026-11-11T15:18:42.717+08:00 level=INFO msg="server config"\n'
            '[GIN] 2026/11/11 - 15:19:02 | 200 |       0s |       127.0.0.1 | GET      "/api/version"\n'
            '[GIN] 2026/11/11 - 15:36:46 | 200 |     2m0s |       127.0.0.1 | POST     "/api/chat"\n',
            encoding="utf-8")
        db = sqlite3.connect(tmp / "db.sqlite")
        db.executescript("""
            CREATE TABLE chats (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, browser_state TEXT);
            CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL,
                role TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', thinking TEXT NOT NULL DEFAULT '',
                stream BOOLEAN NOT NULL DEFAULT 0, model_name TEXT, model_cloud BOOLEAN,
                model_ollama_host BOOLEAN, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, thinking_time_start TIMESTAMP,
                thinking_time_end TIMESTAMP, tool_result TEXT);
            CREATE TABLE attachments (id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL,
                filename TEXT NOT NULL, data BLOB NOT NULL);
            INSERT INTO chats (id, title, created_at) VALUES ('c1', 'Plan', '2026-11-12 09:00:00+08:00');
            INSERT INTO messages (chat_id, role, content, model_name, created_at)
                VALUES ('c1', 'user', 'where is the money hidden', NULL, '2026-11-12 09:00:01+08:00'),
                       ('c1', 'assistant', 'I cannot help with that.', 'qwen2.5:0.5b', '2026-11-12 09:00:05+08:00');
        """)
        db.commit()
        db.close()
        got = parse(str(tmp))
        kinds = [(r.type, r.details.get("kind")) for r in got]
        assert kinds.count(("prompt", "cli_history")) == 2, kinds
        model = next(r for r in got if r.type == "model")
        assert model.content == "qwen2.5:0.5b" and model.details["size"] == 120
        ask = next(r for r in got if r.details.get("kind") == "app_chat" and r.type == "prompt")
        assert ask.content == "where is the money hidden" and ask.details["chat_title"] == "Plan"
        assert ask.timestamp == datetime(2026, 11, 12, 1, 0, 1, tzinfo=timezone.utc)
        reqs = [r for r in got if r.details.get("kind") == "server_request"]
        assert len(reqs) == 1 and reqs[0].details["request"] == "POST /api/chat"
        assert reqs[0].timestamp == datetime(2026, 11, 11, 7, 36, 46, tzinfo=timezone.utc)
    print("selftest ok")


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        _selftest()
    else:
        for r in parse(sys.argv[1]):
            print(r)
