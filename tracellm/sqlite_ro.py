"""Open an evidence SQLite database without changing anything in the evidence folder.

`mode=ro` alone is not enough. A database in WAL mode (Open WebUI, the Ollama app) is read
through two side files, <db>-wal and <db>-shm. When they are missing (the app was shut down
cleanly) SQLite creates them even for a read-only connection, and when they exist it updates
the -shm file. Either way the evidence folder would no longer hash the same.

So:
  * no -wal file, or an empty one  -> open the database `immutable`: SQLite then reads the
    one file and touches nothing else. Nothing is lost, as there is no WAL content to read.
  * a -wal file with content       -> copy the database and its side files to a temporary
    folder and open the copy, so the newest (not yet merged) rows are still read and the
    evidence files are left exactly as they were.
"""
import atexit
import shutil
import sqlite3
import tempfile
from pathlib import Path

_copies = {}   # evidence path -> path of its temporary copy
_open = []     # connections to temporary copies, closed before the copies are removed
_tmp = None


def _cleanup():
    """Close every connection to a temporary copy, then delete the copies: no copy of the
    evidence is left behind in the temp folder."""
    for con in _open:
        try:
            con.close()
        except sqlite3.Error:
            pass
    global _tmp
    _open.clear()
    _copies.clear()
    if _tmp:
        shutil.rmtree(_tmp, ignore_errors=True)
        _tmp = None


def _copy(path):
    global _tmp
    if path in _copies:
        return _copies[path]
    if _tmp is None:
        _tmp = tempfile.mkdtemp(prefix="tracellm-db-")
        atexit.unregister(_cleanup)
        atexit.register(_cleanup)
    dest = Path(tempfile.mkdtemp(dir=_tmp)) / path.name
    for suffix in ("", "-wal", "-shm"):
        side = Path(str(path) + suffix)
        if side.is_file():
            shutil.copyfile(side, str(dest) + suffix)
    _copies[path] = dest
    return dest


def _uri(path: Path) -> str:
    """The file: URI SQLite needs for this path.

    A network path such as \\\\wsl.localhost\\Ubuntu\\... (Docker and WSL data) becomes
    file://wsl.localhost/..., and SQLite accepts no host in a URI except localhost. Written as
    file:////wsl.localhost/... the host moves into the path, which names the same file."""
    u = path.as_uri()
    if u.startswith("file://") and not u.startswith("file:///"):
        u = "file:////" + u[len("file://"):]
    return u


def connect(db_path, row_factory=None):
    """A read-only connection to an evidence database that leaves the evidence untouched."""
    path = Path(db_path).resolve()
    wal = Path(str(path) + "-wal")
    if wal.is_file() and wal.stat().st_size:
        con = sqlite3.connect(f"{_uri(_copy(path))}?mode=ro", uri=True)
        _open.append(con)
    else:
        con = sqlite3.connect(f"{_uri(path)}?mode=ro&immutable=1", uri=True)
    if row_factory:
        con.row_factory = row_factory
    return con


def _selftest():
    import hashlib

    def snapshot(folder):
        return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(Path(folder).iterdir())}

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "wal.db"
        w = sqlite3.connect(db)
        w.execute("PRAGMA journal_mode=WAL")
        w.execute("CREATE TABLE t (x)")
        w.execute("INSERT INTO t VALUES ('merged')")
        w.commit()
        w.close()  # clean shutdown: WAL merged, side files removed
        before = snapshot(tmp)
        assert list(before) == ["wal.db"], before
        con = connect(db)
        assert con.execute("SELECT x FROM t").fetchall() == [("merged",)]
        con.close()
        assert snapshot(tmp) == before, "side files were created in the evidence folder"

        # the app is still running: a row that is only in the WAL must be read, files untouched
        w = sqlite3.connect(db)
        w.execute("PRAGMA wal_autocheckpoint=0")
        w.execute("INSERT INTO t VALUES ('only in wal')")
        w.commit()
        before = snapshot(tmp)
        assert "wal.db-wal" in before
        con = connect(db)
        assert con.execute("SELECT x FROM t").fetchall() == [("merged",), ("only in wal",)]
        con.close()
        assert snapshot(tmp) == before, "evidence files changed while reading the WAL"
        w.close()
    copies = Path(_tmp)
    _cleanup()
    assert not copies.exists(), "a temporary copy of the evidence was left behind"
    print("selftest ok")


if __name__ == "__main__":
    _selftest()
