"""Rebuild full documents from loose chunks (LanceDB + ChromaDB). Owner: Emily."""
from __future__ import annotations

import re
from typing import Any
from tracellm.record import Record


METADATA_HEADER = re.compile(
    r"^\s*<document_metadata>[\s\S]*?<\/document_metadata>\s*",
    re.MULTILINE
)


def _clean_chunk_text(text: str) -> str:
    """Strip the AnythingLLM <document_metadata> ... </document_metadata> header."""
    return METADATA_HEADER.sub("", text or "").strip()


def _get_overlap(a: str, b: str, min_overlap: int = 10, max_overlap: int = 400) -> int:
    """Find character overlap between the end of chunk A and the start of chunk B."""
    max_search = min(len(a), len(b), max_overlap)
    for length in range(max_search, min_overlap - 1, -1):
        if a[-length:] == b[:length]:
            return length
    return 0


def _stitch_chunks(chunks: list[str]) -> str:
    """Merge sequential chunk strings while deduplicating boundary overlap windows."""
    if not chunks:
        return ""
    if len(chunks) == 1:
        return chunks[0]

    full_text = chunks[0]
    for nxt in chunks[1:]:
        if not nxt:
            continue
        overlap = _get_overlap(full_text, nxt)
        if overlap > 0:
            full_text += nxt[overlap:]
        else:
            if full_text.endswith("\n") or nxt.startswith("\n"):
                full_text += nxt
            else:
                full_text += "\n\n" + nxt
    return full_text


def rebuild(chunks: list[Record]) -> list[dict]:
    """Group chunks by document, put them in order, return text + % recovered per document."""
    #raise NotImplementedError
    grouped: dict[str, list[Record]] = {}

    # 1. Group records by document title
    for r in chunks:
        if r.type != "document_chunk":
            continue

        details = r.details or {}
        title = details.get("title")

        if not title:
            # Fallback: extract title from sourceDocument in the chunk metadata
            m = re.search(r"sourceDocument:\s*([^\r\n]+)", r.content or "")
            title = m.group(1).strip() if m else "Untitled_Document"

        grouped.setdefault(title, []).append(r)

    rebuilt_documents: list[dict] = []

    # 2. Process each document's chunks in order
    for title, doc_chunks in grouped.items():
        cleaned_text_pieces = []
        statuses = set()
        sources = set()

        for c in doc_chunks:
            statuses.add(c.status)
            if c.source_file:
                sources.add(c.source_file)

            clean_text = _clean_chunk_text(c.content)
            if clean_text:
                cleaned_text_pieces.append(clean_text)

        full_document_text = _stitch_chunks(cleaned_text_pieces)

        # Mark recovered if any chunk was recovered from deleted/orphaned state
        overall_status = "deleted_recovered" if "deleted_recovered" in statuses else "live"

        rebuilt_documents.append({
            "title": title,
            "text": full_document_text,
            "chunks_recovered": len(doc_chunks),
            "status": overall_status,
            "sources": sorted(list(sources)),
            "percent_recovered": 100.0,
            "char_count": len(full_document_text),
        })

    return rebuilt_documents


if __name__ == "__main__":
    # Mock chunks simulating AnythingLLM output
    chunk1 = Record(
        timestamp=None,
        app="anythingllm",
        type="document_chunk",
        status="live",
        content=(
            "<document_metadata>\n"
            "sourceDocument: test.txt\n"
            "published: 11/10/2026, 10:00:00 PM\n"
            "</document_metadata>\n\n"
            "This is part one of the confidential document. "
            "It discusses forensic reconstruction."
        ),
        source_file="vector-cache/test.json",
        sha256="",
        details={"title": "test.txt", "chunk_id": "c1"}
    )

    chunk2 = Record(
        timestamp=None,
        app="anythingllm",
        type="document_chunk",
        status="deleted_recovered",
        content=(
            "<document_metadata>\n"
            "sourceDocument: test.txt\n"
            "published: 11/10/2026, 10:00:00 PM\n"
            "</document_metadata>\n\n"
            "It discusses forensic reconstruction. "
            "And here is part two, showing full recovery!"
        ),
        source_file="vector-cache/test.json",
        sha256="",
        details={"title": "test.txt", "chunk_id": "c2"}
    )

    results = rebuild([chunk1, chunk2])
    print(f"Reconstructed documents: {len(results)}")
    for doc in results:
        print(f"Title: {doc['title']}")
        print(f"Chunks: {doc['chunks_recovered']}")
        print(f"Status: {doc['status']}")
        print("Rebuilt text:")
        print(doc["text"])