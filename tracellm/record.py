"""The shared record format. Every parser returns a list of Record.

Do not change fields without telling the whole team.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Status = Literal["live", "hidden", "deleted_recovered"]
Type = Literal["chat", "prompt", "document", "document_chunk", "event", "file", "model"]


@dataclass
class Record:
    timestamp: datetime | None  # timezone-aware UTC; None if the source has no time
    app: str                    # "anythingllm", "openwebui", "ollama"
    type: Type
    status: Status
    content: str                # the text itself (prompt, reply, chunk, event name...)
    source_file: str            # path relative to the evidence folder
    sha256: str                 # hash of source_file, taken before parsing
    details: dict = field(default_factory=dict)  # app-specific extras (workspace, docId, version...)
