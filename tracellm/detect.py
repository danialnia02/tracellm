"""Cross-platform detection of LLM app data folders. Owner: Danial."""
import os
import platform
from pathlib import Path

SIGNATURES = {
    "anythingllm": {"files": ["anythingllm.db"]},
    "openwebui": {"files": ["webui.db"]},
    "ollama": {"dirs": ["models/manifests"]},
}


def _known_paths():
    home = Path.home()
    system = platform.system()
    paths = {"anythingllm": [], "openwebui": [], "ollama": []}

    if system == "Windows":
        appdata = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        localappdata = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        paths["anythingllm"] = [
            appdata / "anythingllm-desktop" / "storage",
        ]
        paths["openwebui"] = [
            localappdata / "open-webui" / "data",
            appdata / "open-webui",
        ]
        paths["ollama"] = [
            home / ".ollama",
        ]
    elif system == "Darwin":
        lib = home / "Library" / "Application Support"
        paths["anythingllm"] = [lib / "anythingllm-desktop" / "storage"]
        paths["openwebui"] = [lib / "open-webui"]
        paths["ollama"] = [home / ".ollama"]
    else:
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
        xdg_data = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
        paths["anythingllm"] = [xdg_config / "anythingllm-desktop" / "storage"]
        paths["openwebui"] = [xdg_data / "open-webui"]
        paths["ollama"] = [home / ".ollama"]

    return paths


def identify(folder):
    """Return the app name if folder matches a known signature, else None."""
    folder = Path(folder)
    for app, sigs in SIGNATURES.items():
        files_ok = all((folder / f).is_file() for f in sigs.get("files", []))
        dirs_ok = all((folder / d).is_dir() for d in sigs.get("dirs", []))
        if files_ok and dirs_ok:
            return app
    return None


def detect(folder):
    """Detect app data folders within an evidence folder. Returns {app: Path}."""
    folder = Path(folder)
    found = {}

    app = identify(folder)
    if app:
        return {app: folder}

    if folder.is_dir():
        for sub in folder.iterdir():
            if sub.is_dir():
                app = identify(sub)
                if app:
                    found[app] = sub

    return found


def auto_detect():
    """Scan default install paths on this OS. Returns {app: Path}."""
    found = {}
    for app, dirs in _known_paths().items():
        for d in dirs:
            if d.exists() and identify(d) == app:
                found[app] = d
                break
    return found
