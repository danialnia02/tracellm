"""Recover really-deleted rows from a SQLite file (WAL, free pages, freeblocks). Owner: Emily."""


def recover(db_path: str) -> list[dict]:
    """Return deleted rows found in db_path, each tagged with where it was found."""
    raise NotImplementedError
