"""AnythingLLM chats, documents and LanceDB chunks (incl. old versions). Owner: Yu Heng."""
from tracellm.record import Record


def parse(folder: str) -> list[Record]:
    """folder = the app's data folder (found by intake). Returns every record found."""
    raise NotImplementedError


if __name__ == "__main__":  # dev run: python -m tracellm.parsers.anythingllm <data folder>
    import sys
    for r in parse(sys.argv[1]):
        print(r)
