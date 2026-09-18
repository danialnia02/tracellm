"""Rebuild full documents from loose chunks (LanceDB + ChromaDB). Owner: Emily."""
from tracellm.record import Record


def rebuild(chunks: list[Record]) -> list[dict]:
    """Group chunks by document, put them in order, return text + % recovered per document."""
    raise NotImplementedError
