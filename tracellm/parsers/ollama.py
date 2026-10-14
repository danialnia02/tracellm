"""Ollama CLI history and installed models. Owner: Danial."""
import json
from datetime import datetime, timezone
from pathlib import Path

from tracellm.record import Record


def parse(folder: str) -> list[Record]:
    folder = Path(folder)
    records = []

    # CLI prompt history (one prompt per line, no timestamps)
    history = folder / "history"
    if history.is_file():
        for line in history.read_text(encoding="utf-8", errors="replace").splitlines():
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
            ))

    # Installed models — manifests under models/manifests/registry.ollama.ai/library/<model>/<tag>
    manifests = folder / "models" / "manifests" / "registry.ollama.ai" / "library"
    if manifests.is_dir():
        for model_dir in sorted(manifests.iterdir()):
            if not model_dir.is_dir():
                continue
            for tag_file in sorted(model_dir.iterdir()):
                if not tag_file.is_file():
                    continue
                try:
                    data = json.loads(tag_file.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
                mtime = datetime.fromtimestamp(
                    tag_file.stat().st_mtime, tz=timezone.utc)
                records.append(Record(
                    timestamp=mtime,
                    app="ollama",
                    type="model",
                    status="live",
                    content=f"{model_dir.name}:{tag_file.name}",
                    source_file=str(tag_file.relative_to(folder).as_posix()),
                    sha256="",
                    details={
                        "schema_version": data.get("schemaVersion"),
                        "layers": len(data.get("layers", [])),
                    },
                ))

    return records


if __name__ == "__main__":
    import sys
    for r in parse(sys.argv[1]):
        print(r)
