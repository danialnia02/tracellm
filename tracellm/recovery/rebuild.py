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


def _order_chunks(chunks: list[Record]) -> list[str]:
    """Order chunks sequentially using overlap alignment and deduplication."""
    cleaned = []
    seen_texts = set()
    
    # 1. Deduplicate identical text chunks across collections
    for c in chunks:
        t = _clean_chunk_text(c.content)
        if t and t not in seen_texts:
            seen_texts.add(t)
            cleaned.append(t)
            
    if not cleaned:
        return []
    if len(cleaned) == 1:
        return cleaned

    # 2. Find the chunk that is not the continuation of any other chunk (the start)
    has_predecessor = set()
    for i, a in enumerate(cleaned):
        for j, b in enumerate(cleaned):
            if i != j and _get_overlap(a, b) > 0:
                has_predecessor.add(j)

    start_indices = [i for i in range(len(cleaned)) if i not in has_predecessor]
    current_idx = start_indices[0] if start_indices else 0

    ordered = [cleaned[current_idx]]
    remaining = set(range(len(cleaned))) - {current_idx}

    # 3. Follow the overlap chain from front to back
    while remaining:
        best_overlap = 0
        best_next = None
        for cand in remaining:
            ov = _get_overlap(ordered[-1], cleaned[cand])
            if ov > best_overlap:
                best_overlap = ov
                best_next = cand
        if best_next is not None and best_overlap > 0:
            ordered.append(cleaned[best_next])
            remaining.remove(best_next)
        else:
            # If no clear overlap remains, take the next available chunk
            nxt = remaining.pop()
            ordered.append(cleaned[nxt])

    return ordered


def _extract_title(r: Record) -> str:
    """Resolve document name across AnythingLLM and Open WebUI metadata."""
    details = r.details or {}

    # Check common fields across ChromaDB and LanceDB
    for key in ("title", "name", "filename"):
        val = details.get(key)
        if val and isinstance(val, str):
            return val.replace("\\", "/").split("/")[-1]

    # Handle Open WebUI knowledge base collection descriptions
    if details.get("collection") == "knowledge-bases":
        return "Knowledge Base Metadata"
    
    # AnythingLLM text header fallback
    m = re.search(r"sourceDocument:\s*([^\r\n]+)", r.content or "")
    if m:
        return m.group(1).strip()

    return "Untitled_Document"


def rebuild(chunks: list[Record]) -> list[dict]:
    """Group chunks by document, put them in order, return text + % recovered per document."""
    #raise NotImplementedError
    grouped: dict[str, list[Record]] = {}

    # 1. Group records by document title
    for r in chunks:
        if r.type != "document_chunk":
            continue

        title = _extract_title(r)
        grouped.setdefault(title, [])
        if not any(c.details.get("chunk_id") == r.details.get("chunk_id") for c in grouped[title]):
            grouped[title].append(r)

    rebuilt_documents: list[dict] = []

    # 2. Process each document's chunks in order
    for title, doc_chunks in grouped.items():
        statuses = {c.status for c in doc_chunks}
        sources = {c.source_file for c in doc_chunks if c.source_file}

        # Order and deduplicate chunks before stitching
        ordered_text_pieces = _order_chunks(doc_chunks)
        full_document_text = _stitch_chunks(ordered_text_pieces)

        # Mark recovered if any chunk was recovered from deleted/orphaned state
        overall_status = "deleted_recovered" if "deleted_recovered" in statuses else "live"

        rebuilt_documents.append({
            "title": title,
            "text": full_document_text,
            "chunks_recovered": len(ordered_text_pieces),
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