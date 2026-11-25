# How to test TraceLLM, and what to expect

For anyone testing on their own machine. No VM is needed for any test on this page. If a test fails,
send the lead the command and the full output. Do not change `tracellm/recovery/sqlite_deleted.py` on its
own: any change to it must be re-checked against the regression numbers at the bottom.

## 0. Set up

Python 3.10 is the project's version (3.12 also works).

```bash
pip install -e .
```

## 1. Selftests (1 minute, no apps, no data)

```bash
python -m tracellm.recovery.sqlite_deleted --selftest
python -m tracellm.recovery.rebuild --selftest
python -m tracellm.carve --selftest
python -m tracellm.image --selftest
```

Each must print `selftest ok`. They build their own fake databases and disk images in a temp folder and
check the code only; they do not test any real deletion. The SQLite one writes rows, deletes some,
writes new rows over them, and requires that every recovered row is exactly a written row (or marked
partial). It passes on SQLite 3.40.1 and 3.45.3.

## 2. Live run (any one app installed)

Install AnythingLLM Desktop, or run Open WebUI in Docker, or install Ollama. Chat a few times, then:

```bash
python -m tracellm.cli -o output/live
```

Expect: the app is found without a path, a `report.html` and `timeline.csv` appear in `output/live`, and
the terminal says `all N unchanged` in step 4 (the hashes before and after match). If it names a file
whose hash changed, the app was still running; close it and run again.

## 3. Delete scenarios

Rule for all of them: do **one** action, **stop the app right away**, copy its data folder, and run the
tool on the copy. SQLite reuses freed space on the next write, Open WebUI's old data vanishes at the next
restart, and a disk image loses deleted files within minutes.

```bash
python -m tracellm.cli <copy of the data folder> -o output/<name>
```

Open `output/<name>/report.html`, or search `timeline.csv` for the text you typed.

### AnythingLLM (Desktop or Docker). Data folder: `storage`

On Linux the desktop app is an AppImage (needs `libfuse2t64`); storage is `~/.config/anythingllm-desktop/storage`.
On Windows it is `%APPDATA%\anythingllm-desktop\storage`. Upload a small PDF with a phrase you can search for,
and chat about it, before each action.

| # | Action | Expect |
|---|---|---|
| A1 | Remove the document from the workspace | all its chunks with full text, `deleted_recovered`; deletion time from the first Lance version without them |
| A2 | `/reset` the chat | the prompts and replies, `hidden` (not deleted) |
| A3 | Delete a chat thread | its prompts and replies from SQLite free space, `deleted_recovered` (some may be `partial`) |
| A4 | Delete the workspace | the workspace row (name, slug, created time), its chats (some `partial`), and orphaned `vector-cache` / `documents` files with full text |

### Open WebUI v0.13.0 (Docker: `ghcr.io/open-webui/open-webui:v0.13.0`, any OpenRouter key). Data folder: the mounted `data` folder

Stop the container with `docker stop` before copying.

| # | Action | Expect |
|---|---|---|
| O1 | Delete a chat | the chat title and the prompt in full; the reply `partial` |
| O2 | Archive a chat | the chat and its messages `hidden` |
| O3 | Remove a file from a knowledge base | the `file` row, the link row, and about 12 of 16 chunks of its text |
| O4 | Delete a knowledge base | the knowledge base name and about 150 chunks (151 on our data), plus rebuilt documents |

### Ollama (not yet tested on a real install)

Install Ollama, pull a tiny model (`ollama pull qwen2.5:0.5b`), chat with `ollama run`, delete the model
(`ollama rm`), then run the tool on the `.ollama` folder. Expect: prompts from `~/.ollama/history`, the
installed model list, and the app chat database on Windows (`%LOCALAPPDATA%\Ollama\db.sqlite`). Write down
what is missing; it is a result either way.

## 4. What the tool will not recover (so it is not a bug)

- Rows whose space a later write reused (partial or gone), and rows under 50 bytes.
- Open WebUI's old data after the next restart.
- Deleted files on a disk image after a few minutes (NTFS) or at all (ext4: block pointers are cleared).
- E01 images (not supported; raw images only).

## 5. Regression numbers (run these after any change to `sqlite_deleted.py`)

The data behind these numbers was deleted on 25 Nov, when every test was redone from scratch, so they cannot be re-run. Treat them as the results from the earlier tests; compare a change against the new runs instead.

| Data | Result |
|---|---|
| Open WebUI s3 (remove a file from a knowledge base) | 12 deleted chunks + 2 documents |
| Open WebUI s4 (delete a knowledge base) | 151 deleted chunks + 2 documents |
| AnythingLLM Windows VM (`ntfs-out-3`) | 1 chat (partial), 1 prompt (partial), 216 chunks, 4 documents, 1 event |
| Ubuntu ext4 image | both workspaces, 10 prompt and reply pairs, both document links, 65 chunks by carving, 0 files through the file system |

Count with the same method each time (parse the folder and count `deleted_recovered` records by type and
`partial`). Counting rows in a saved `timeline.csv` gives other numbers.
