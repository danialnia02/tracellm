"""Cross-platform detection of LLM app data folders. Owner: Danial."""
import os
import platform
from pathlib import Path

# "files"/"dirs": every one must be there. "together" is the same test for a folder whose file
# names are too common to recognise one at a time (the disk-image search uses only files/dirs).
SIGNATURES = {
    "anythingllm": {"files": ["anythingllm.db"]},
    "openwebui": {"files": ["webui.db"]},
    "ollama": {"dirs": ["models/manifests"]},
    "ollama_app": {"together": ["db.sqlite", "app.log"]},  # the Ollama desktop app's own folder
}


def _known_paths():
    home = Path.home()
    system = platform.system()
    paths = {"anythingllm": [], "openwebui": [], "ollama": [], "ollama_app": []}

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
        paths["ollama_app"] = [localappdata / "Ollama"]
        paths["ollama"] = [
            home / ".ollama",
        ]
    elif system == "Darwin":
        lib = home / "Library" / "Application Support"
        paths["anythingllm"] = [lib / "anythingllm-desktop" / "storage"]
        paths["openwebui"] = [lib / "open-webui"]
        paths["ollama"] = [home / ".ollama"]
        paths["ollama_app"] = [lib / "Ollama"]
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
        files_ok = all((folder / f).is_file() for f in sigs.get("files", []) + sigs.get("together", []))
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


def _docker_host_path(source):
    """Docker Desktop may report a Windows bind folder as /run/desktop/mnt/host/c/owui-data."""
    for prefix in ("/run/desktop/mnt/host/", "/host_mnt/"):
        if source.startswith(prefix) and platform.system() == "Windows":
            drive, _, rest = source[len(prefix):].partition("/")
            return Path(f"{drive.upper()}:/{rest}")
    return Path(source)


def docker_openwebui():
    """Open WebUI run in Docker keeps its data wherever its container was told to, so ask Docker.

    Reads the container settings only (`docker inspect`); nothing is started or changed. Needs
    Docker to be running; if it is not, or not installed, nothing is returned.
    """
    import json
    import subprocess
    try:
        ids = subprocess.run(["docker", "ps", "-a", "-q"], capture_output=True, text=True,
                             timeout=20).stdout.split()
        if not ids:
            return []
        info = json.loads(subprocess.run(["docker", "inspect", *ids], capture_output=True,
                                         text=True, timeout=20).stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    found = []
    for c in info:
        if "open-webui" not in (c.get("Config") or {}).get("Image", ""):
            continue
        for m in c.get("Mounts") or []:
            if m.get("Destination") != "/app/backend/data":
                continue
            if m.get("Type") == "bind":
                found.append(_docker_host_path(m.get("Source", "")))
            elif m.get("Type") == "volume" and platform.system() == "Windows":
                # a named volume lives inside Docker Desktop's WSL disk
                name = m.get("Name", "")
                found += [Path(rf"\\wsl.localhost\docker-desktop\mnt\docker-desktop-disk\data\docker\volumes\{name}\_data"),
                          Path(rf"\\wsl.localhost\docker-desktop-data\data\docker\volumes\{name}\_data")]
            elif m.get("Type") == "volume" and m.get("Source"):
                found.append(Path(m["Source"]))
    return found


def auto_detect():
    """Scan default install paths on this OS, plus Open WebUI's Docker folder. Returns {app: Path}."""
    found = {}
    paths = _known_paths()
    # no guessing at folder names: an Open WebUI Docker folder is taken only from Docker's own
    # record of the container; anywhere else it must be named on the command line
    paths["openwebui"] = paths["openwebui"] + docker_openwebui()
    for app, dirs in paths.items():
        seen = []
        for d in dirs:
            try:
                if d.exists() and identify(d) == app and d.resolve() not in seen:
                    seen.append(d.resolve())
                    # every Open WebUI folder found is examined (an old copy is evidence too),
                    # the second one as openwebui#2 and so on
                    found[app if len(seen) == 1 else f"{app}#{len(seen)}"] = d
                    if app != "openwebui":
                        break
            except OSError:
                continue
    return found
