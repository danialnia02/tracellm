# TraceLLM

See [CONTEXT.md](CONTEXT.md) for full project context, findings and open questions.

Forensic tool that recovers chats and uploaded document text from local LLM apps,
including data the user deleted or cleared.

**Targets:** AnythingLLM (LanceDB), Open WebUI (ChromaDB), Ollama.

## Test environment

| Component | Version |
|---|---|
| AnythingLLM | v1.16.1 (Docker image `mintplexlabs/anythingllm:1.16.1`) |
| AnythingLLM Desktop | 1.19.0 in a Windows 10 Home 22H2 (build 19045.6456) VMware VM, NTFS, OpenRouter (cohere: north mini code), TRIM off in the guest |
| Tool runs on | Windows 11 23H2 (22631), Python 3.10.11, pylance 13.0.0, pytsk3 20260715 |
| SQLite | the app wrote its database with SQLite 3.41.2; our tools read it with Python's SQLite 3.40.1 |

Full list of versions: [CONTEXT.md](CONTEXT.md#exact-versions-as-of-4-nov-2026).
| Chat model | Any; use whatever model you like. Write down which one you used for each test folder. |

Everyone tests on AnythingLLM v1.16.1 so our results match.
The chat model does not affect where or how data is stored.

Run it (PowerShell, from the folder where you want the data stored):

```powershell
docker run -d --name anythingllm -p 3001:3001 -v "${PWD}\anythingllm:/app/server/storage" -e STORAGE_DIR=/app/server/storage mintplexlabs/anythingllm:1.16.1
```

Then open http://localhost:3001. The app's data appears in the `anythingllm` folder.

## Confirmed so far (AnythingLLM: Docker v1.16.1 / master, and Desktop on a Windows 10 NTFS VM)

| User action | What TraceLLM can still recover |
|---|---|
| Remove a document from a workspace | All its chunk text from older LanceDB versions, plus the time it was removed |
| `/reset` chat | Full chats (`workspace_chats.include = 0`, only hidden) |
| Delete a chat thread | The chats (hidden) and the thread row |
| Delete a workspace | The workspace row (name, slug, created time) and its chats, rebuilt from SQLite free pages or unused page space; some come back `partial` |
| Delete the files on disk | Docker/FAT16 disk images: files carved back byte-identical. **NTFS VM: not recoverable**, Windows reused the file records and clusters within minutes |

Every recovered record is marked `live`, `hidden` or `deleted_recovered`.
Not yet verified: Ollama on a real install, Linux and macOS. E01 images are not supported (raw images only).

## Who owns what

| Person | Area | Files |
|---|---|---|
| Lead | App detection (Win/Linux/macOS), hashing, Ollama, HTML/CSV report, integration | `cli.py`, `parsers/ollama.py` |
| Yu Heng | AnythingLLM: chats, documents, LanceDB version recovery (version diff is done) | `parsers/anythingllm.py` |
| Open WebUI owner | Open WebUI: chats, files, live ChromaDB chunks (not yet verified) | `parsers/openwebui.py` |
| SQLite and rebuild owner | Rebuilding documents from chunks (deleted SQLite rows are done) | `recovery/rebuild.py`, `recovery/sqlite_deleted.py` |

## How the pieces connect

`tracellm <evidence>` takes an app data folder, or a raw disk image. For an image it first finds
the app folders inside (`image.py`), extracts them, recovers deleted files and carves Lance
fragments from free space (`carve.py`). Then it hashes every file, calls each parser's
`parse(folder)`, hashes again, then writes the report.

Every parser returns a list of `Record` (see `tracellm/record.py`).
**Don't change `Record` without telling the team.**

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate        # Linux/macOS: source .venv/bin/activate
pip install -e .
```

Run the whole tool on a data folder or a raw disk image (`.dd`, `.raw`, VMware `-flat.vmdk`).
With no folder given, it examines the apps on this machine: AnythingLLM Desktop, Ollama and the
Ollama app from their fixed install locations. Open WebUI in Docker keeps its data in a folder
the user chose, so the tool does not guess it: it takes it only from Docker's own record of the
container (`docker inspect`, read only, when Docker Desktop is open). Otherwise name the folder
with `--live`, which adds it to this machine's apps. Quit the apps first, or their files change
while they are read:

```bash
python -m tracellm.cli
python -m tracellm.cli --live C:\owui-data      # plus an Open WebUI folder Docker cannot report
```

Results go to `output/` in the folder you run from (gitignored, so evidence never gets
committed). Each run overwrites it; use `-o` to keep runs apart, especially for disk images,
because a reused folder keeps old extracted files.

To examine copied evidence instead, name the folder(s) or a disk image. Only what is named is
examined; `--live` adds this machine's apps on top:

```bash
python -m tracellm.cli path/to/evidence -o output/case1
python -m tracellm.cli path/to/anythingllm path/to/open-webui-data
python -m tracellm.cli --live D:\copied-evidence
```

Open `report.html` in the output folder, or filter `timeline.csv` for `deleted_recovered`.
A 60 GB disk image takes about 4 minutes and writes about 3 GB of extracted files into the run folder.

Run your own parser on a data folder while developing:

```bash
python -m tracellm.parsers.anythingllm path/to/anythingllm/storage
```

All self-checks in one go (about a minute, needs no evidence):

```bash
python -m tracellm.selftest
```

Or one at a time:

```bash
python -m tracellm.recovery.sqlite_deleted --selftest
python -m tracellm.image --selftest
python -m tracellm.carve --selftest
python -m tracellm.parsers.anythingllm --selftest
python -m tracellm.parsers.openwebui --selftest
python -m tracellm.parsers.ollama --selftest
python -m tracellm.recovery.rebuild --selftest
python -m tracellm.sqlite_ro
```

## Build the Windows executable

`tracellm.exe` is a single file that runs without Python installed. Build it from the repo folder
(about 3 minutes; the result is about 158 MB, so attach it to a GitHub Release, not a commit):

```bash
pip install pyinstaller
python -c "open('entry.py','w').write('from tracellm.cli import main\nmain()\n')"
python -m PyInstaller --onefile --name tracellm --paths . --collect-submodules tracellm --collect-all lance --collect-all pytsk3 --collect-all pyarrow entry.py
```

The file appears at `dist\tracellm.exe` (`dist/` and `build/` are gitignored; delete `entry.py` and `tracellm.spec` afterwards).
It takes the same arguments as `python -m tracellm.cli`: `tracellm.exe path\to\evidence -o output\case1`.
`--collect-submodules tracellm` is required: the parsers are loaded by name at run time, and without it the exe finds 0 records.
Tested on 27 Nov: on this laptop's live data the exe and the Python tool both give 172 records, 79 of them recovered.

## Rules

- Work on your own branch, merge into `main` via pull request.
- Never commit real evidence, school documents or anything "SIT Restricted".
  Test data = our own made-up documents only.
- Record the exact app version used for every test folder.
