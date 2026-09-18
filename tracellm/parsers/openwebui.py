"""Open WebUI chats, files and ChromaDB chunks. Owner: Naqib."""
from tracellm.record import Record


def parse(folder: str) -> list[Record]:
    """folder = the app's data folder (found by intake). Returns every record found."""
    raise NotImplementedError


if __name__ == "__main__":  # dev run: python -m tracellm.parsers.openwebui <data folder>
    import sys
    for r in parse(sys.argv[1]):
        print(r)
