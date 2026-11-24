# Handoff: code status as of 24 Nov 2026

Deadline is **Sun 29 Nov 2026**. Code freeze was planned for 20 Nov, so only fixes and the checks below
remain. `CONTEXT.md` has the full findings; this file only says what is done, what is not, and how to
test it.

## Branch state

`main` has one local commit that is **not pushed yet**: `96a893b` (SQLite recovery: a later row whose start
is covered by a free-block header). It passed the checks below; Danial pushes it.

## Done and tested

| Area | State |
|---|---|
| AnythingLLM (Docker and Windows desktop, NTFS VM) | chats, hidden chats, deleted documents/threads/workspaces, Lance version diff, orphaned caches |
| Open WebUI v0.13.0 (Docker) | scenarios S1-S4: delete chat, archive chat, remove file from a knowledge base, delete a knowledge base (WAL history + ChromaDB) |
| Disk images | NTFS file-table (MFT) recovery of deleted files, raw Lance carving, partition and folder extraction |
| TRIM on versus off | done, no difference in the VMware VM (CONTEXT.md, "TRIM on versus off") |
| Team work on `main` | Yue Heng: HTML report, Documents tab, read-only SQLite, row verification. Emily: document rebuilder |

## Not done (items 2 and 4 are both the disk-image layer, 6 and 7 both SQLite recovery; decide before the deadline; anything not done goes in the report as a limitation)

1. **Real Ollama install.** `parsers/ollama.py` was only tested on made-up files. The `ollama/ollama` Docker
   image is already pulled on Danial's machine (or `ollama.com` on any PC). Pull a tiny model (e.g.
   `qwen2.5:0.5b`), chat, delete a model, then run `python -m tracellm.cli <ollama folder> -o output/ollama`.
2. **Ubuntu ext4 deletion round.** Install and live detection work on Ubuntu 26.04. Still to do: create
   content, delete a document and a workspace, shut down, image the disk, run it. Expect ext4 to wipe the
   block pointers, so file recovery finds little and raw carving matters more.
3. **Comparison with Autopsy and LangurTrace** on the same data (for the report's evaluation).
4. **E01 images**: either test with `libewf` or remove `.E01` from the CLI help in `tracellm/cli.py` and
   delete the `libewf_python-*.whl` in the repo root. Only a raw `.dd`/`.raw`/`.vmdk` flat file is verified.
5. **macOS**: not tested, document as unverified.
6. **Deleted `anythingllm.db-journal` files** were found in the TRIM runs but are not parsed (optional).
7. **Known gaps** (CONTEXT.md, "Known gaps"): rows under 50 bytes are skipped; two tables with the same
   column count can match the same cell.

## SQLite change `96a893b`: checked

Compared with and without the change on the same data, same counting:

- Selftest passes on SQLite 3.40.1 and 3.45.3 (before the change it failed on 3.40.1, seed 957, WAL on).
- Open WebUI s3: 12 chunks + 2 documents, same as before. s4: 151 chunks + 2 documents (152 before; the
  dropped one was a damaged copy of a chunk that is still reported live).
- AnythingLLM Windows VM data (`../projectesting/ntfs-out-3/extracted/anythingllm`): identical before and
  after. Deleted records: 1 chat (partial), 1 prompt (partial), 216 document chunks, 4 documents, 1 event.

Repeat this if `sqlite_deleted.py` changes again (`parse()` in `tracellm/parsers/anythingllm.py` and
`openwebui.py` on those folders). Counting only `chat` rows in the saved `timeline.csv` gives other
numbers, so compare like with like.

## How to test on your own machine

Set up (Python 3.10 is the project's version; 3.12 also works):

```bash
pip install -e .
python -m tracellm.recovery.sqlite_deleted --selftest
python -m tracellm.recovery.rebuild --selftest
python -m tracellm.carve --selftest
python -m tracellm.image --selftest
```

All four must print `selftest ok`. The SQLite one writes databases and checks that every recovered row
is exactly a written row, so it also depends on the SQLite version; it passes on 3.40.1 and 3.45.3.

Live data check (no evidence files needed): install AnythingLLM Desktop or run Open WebUI in Docker, chat,
then `python -m tracellm.cli -o output/live`; detection finds the default install folders.

Deletion tests need the data **right after** the delete: SQLite reuses freed pages, Open WebUI's old
page copies vanish at the next restart, and on a disk image the deleted files are gone after a few
minutes. Stop the app, copy the data folder, then run the tool on the copy.

## What to test, and what each needs

**No VM is needed for the first three.** The Windows VM, the 60 GB images and Danial's data are only needed
to repeat his earlier runs, not for these.

| # | Test | Needs | Pass means |
|---|------|-------|------------|
| 1 | The 4 `--selftest` commands above (automatic checks on fake data; they do not test any real deletion, that is 2b) | Python and `pip install -e .` only. They build their own test databases and disk images in a temp folder, no data or apps | each prints `selftest ok` |
| 2 | Live run on your own machine: `python -m tracellm.cli -o output/live` | one app installed (AnythingLLM Desktop, or Ollama, or Open WebUI in Docker) with a few chats | 4 evidence files hashed, a `report.html` opens, `hashes_after.json` equals `hashes_before.json`, nothing shows as differing |
| 2b | **AnythingLLM delete scenarios** (the ones Danial ran): upload a document, chat, then one at a time: remove the document from the workspace, `/reset` a chat, delete a thread, delete the workspace. After each, stop the app, copy the `storage` folder, run the tool on the copy | AnythingLLM Desktop (or the Docker image), any free LLM provider; no VM | compare with the AnythingLLM table in `CONTEXT.md`: removed document comes back with full chunk text from the older Lance version, reset chats are `hidden`, deleted threads and workspaces come back from SQLite free space (some `partial`). Deleted *files on the disk itself* are not covered: that needs a disk image |
| 3 | **Real Ollama install** (task 1 above) | Ollama installed on the host (or the Docker image), a tiny model | the model and its chats appear; a deleted model shows as `deleted_recovered` or the gap is written down |
| 4 | Open WebUI delete scenarios S1-S4 (optional) | Docker, the v0.13.0 image, an OpenRouter key | compare with the Open WebUI table in `CONTEXT.md`; take the copy straight after each delete |
| 5 | **Ubuntu ext4 round** (task 2 above) | an Ubuntu VM (VMware or VirtualBox) with AnythingLLM Desktop, and a way to export its disk to a raw image | the run completes; write down what was and was not recovered |

Only test 5 needs a VM, and only if your friend wants the ext4 result. Test 3 on the host and tests 1-2
need no VM. If something fails, send Danial the command and the full output; do not fix `sqlite_deleted.py`
alone, because the Open WebUI and AnythingLLM numbers below must be re-checked after any change to it.

## What needs Danial's data (not in the repo)

- `../projectesting/owui-v0.13.0/{s0..s4}`: Open WebUI states after each action (ground truth is in
  `CONTEXT.md`). The Docker image is `ghcr.io/open-webui/open-webui:v0.13.0`.
- `../projectesting/ntfs-out-2`, `ntfs-out-3`: folders extracted from the Windows 10 VM, plus
  `snapshots/` and the VMware VM itself. The 60 GB TRIM images were deleted; the notes in `CONTEXT.md` say how to
  regenerate them (`vmware-vdiskmanager -r <current .vmdk> -t 2`).
- Regression numbers from before the SQLite change: Open WebUI s3 = 12 chunks + 2 documents; s4 = 151
  chunks + 2 documents (152 before the change; the dropped one was a damaged copy of a chunk that is
  still reported live).

## Rules

- Do not change the `Record` fields (`tracellm/record.py`) without telling the team.
- Write analysis output to `project/output/<run>` (gitignored), never to the repo or `projectesting`.
- No `Co-Authored-By` lines or session links in commit messages.
- Report limits honestly: results depend on how soon the data is captured, and the VM TRIM result does
  not transfer to a physical SSD.
