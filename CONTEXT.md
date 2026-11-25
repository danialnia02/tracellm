# TraceLLM — project context

Handoff notes so anyone (human or AI) can pick this up without re-deriving the work.
Last updated 24 Nov 2026.

## The assignment

ICT3215 Digital Forensics (SIT), team of 4. Build a tool that aids or hinders digital forensics.

- Proposal: submitted (5 pages incl. references, IEEE template) —
  `../ICT3215-G34-Project-Proposal.docx`
- Final deliverables due **Sun 29 Nov 2026**: source + binaries + user manual on GitHub, 6–10 page
  IEEE report (≥10 references, ≥70% journals/conferences), 5–10 min subtitled YouTube video.
- Graded on: literature review depth, technical competence, novelty, complexity, correctness,
  quality of report and code. The marker (A/P Weihan Goh) weighs the **forensic** depth over the
  analysis/UI side — plain extraction of live data scores poorly.

## What TraceLLM is

A post-mortem forensic tool that recovers chats and ingested document text from local LLM/RAG apps,
**including data the user deleted through the app**. Targets:

| App | Chats | Documents / chunks |
|---|---|---|
| AnythingLLM | `anythingllm.db` (SQLite) | LanceDB + `documents/` + `vector-cache/` |
| Open WebUI | `webui.db` (SQLite) | ChromaDB (`chroma.sqlite3`) + `uploads/` |
| Ollama | `~/.ollama/history`, server logs | model manifests |

It works in three layers, each existing because the previous one fails at a deeper level of
deletion:

1. **Live artifacts** — chats, documents, chunks, events, plus SHA-256 hashing before/after.
2. **Application-level recovery** — LanceDB version diffing (`parsers/anythingllm.py`: a chunk in an
   older table version but not the newest is `deleted_recovered`, stamped with the time of the
   first version without it), chats only *flagged* hidden, deleted SQLite rows rebuilt from
   freelist pages **and from unused space inside live pages** (`recovery/sqlite_deleted.py`),
   orphaned caches left after workspace deletion. Deleted workspaces, threads and document
   rows are reported too (as `event` / `document` records). A row whose tail was overwritten, or
   whose overflow chain is broken, comes back flagged `partial`.
3. **Storage-level recovery** — works from a raw disk image (.dd) or mounted volume via `pytsk3`,
   carving unlinked files from unallocated space, and salvaging partly overwritten Lance fragments.
   Image intake is implemented in `tracellm/image.py`: pass an image instead of a folder and it
   finds the app folders inside, extracts them for the normal parsers, and recovers deleted files
   into `<app>/_deleted/` as `deleted_recovered` records. Raw carving (no file record left) is
   in `tracellm/carve.py`: a Lance footer states its own file length, so start and end come
   from the footer alone; a candidate is kept only if `LanceFileReader` reads it back.

Output: one searchable HTML timeline + CSV, every record marked `live` / `hidden` /
`deleted_recovered` and tied to its source file and hash.

Stretch goal: **vector fingerprint matching** — embed a suspect document with the same local model
and cosine-match it against orphaned vectors, proving ingestion even when no text survives.

Cut from scope (low marks for the effort): dashboard website, "naughty keyword" database.

## Proven findings (AnythingLLM, Docker `master` build, 18 + 25 Sep 2026)

Evidence folder used: `../projectesting/anythingllm` (Docker bind mount), baseline copy in
`../projectesting/anythingllm_baseline`.

| User action | App shows | Recovered |
|---|---|---|
| Delete document from workspace | nothing | all 8 chunks with full text from older LanceDB versions; deletion time from the 0-row version and `event_logs` |
| `/reset` the chat | empty chat | every prompt and reply — rows only get `include = 0` (hidden, not deleted) |
| Delete a chat thread | nothing | all 4 test chats rebuilt from freelist pages 91–92: prompt, full reply, `createdAt`, `thread_id`, row ids matched originals |
| Delete the whole workspace | nothing | `<slug>.lance` directory is **unlinked**, but `vector-cache/*.json` and `documents/custom-documents/*.json` survive as orphans with no DB reference, holding full text + 384-dim vectors |
| Deleted files on a disk image | nothing | `.lance` fragment (24 KB) and vector cache (75 KB) carved back **byte-identical**, SHA-256 matched |

Limits measured, all worth reporting:

- **TRIM**: the dev machine is an NVMe SSD with TRIM on (`DisableDeleteNotify = 0`), so freed blocks
  are erased within seconds. Carving tests succeeded on a *fixed VHD* (a VM disk behaves the same).
  Treat TRIM on/off as an evaluation axis, not just a caveat.
- **Page reuse**: SQLite hands freed pages to the *next* write, so deleted chats are overwritten
  soon, not eventually. An earlier workspace-delete test recovered nothing for this reason.
- **Write caching**: files copied then quickly deleted never reached disk at all in one run — only
  the MFT records survived, right sizes, no content.
- **Metadata alone is unreliable**: after one delete only 1 of 4 deleted entries still had a usable
  file record, and it returned the wrong bytes; content carving recovered all of them.

## Proven findings (AnythingLLM Desktop, Windows 10 VM on NTFS, 29 Oct – 3 Nov 2026)

Native desktop install in a VMware VM, free online LLM provider, TRIM off in the guest
(`fsutil behavior set DisableDeleteNotify 1`). The VM disk was exported to a raw image
(`vmware-vdiskmanager -r <current .vmdk> -t 2`; the `-flat.vmdk` is the raw image) and run through
`tracellm.cli`. Three rounds; each scan of the 60 GB image takes about 4 minutes.

| User action | Recovered |
|---|---|
| Remove a document from a workspace | all its chunks from the older Lance version; removal time matched the real time to the minute (round 3: 11:04:03 UTC = 7:04 pm VM time). The document JSON stays on disk, and the `workspace_documents` row is recovered from free space |
| Delete a thread | its chats, flagged hidden (`include = 0`); the thread row is recovered from free space |
| Delete a workspace | the workspace row (name, slug, created time) and its chats from free space / freelist pages: one chat complete (138k characters), one `partial`; its vector-cache chunks are reported as orphaned |
| Delete a document from the system | the document row and the old Lance chunks. The **file itself** is recoverable only if Windows has not yet reused its record and clusters: after 4 minutes it was not; within about 30 seconds some files were (see below) |

What did **not** work on NTFS, and why (report this honestly; the FAT16 lab images recovered files
byte-identical):

- **Deleted files depend on the gap.** Four minutes after the delete (round 3) the whole volume had
  only 40 unallocated file records and none belonged to AnythingLLM, and the deleted JSON and
  vector-cache clusters held other data (reused, not zeroed), so file recovery found 0 files. That was
  correct, not a bug. With a gap of about 30 seconds the records are still there: NTFS drops the
  deleted name from the directory listing, but `image.py` now scans the file table (MFT), rebuilds
  each path from the parent references and reads the data. In four short-gap runs it found 4 or 5
  deleted AnythingLLM files each time, and between 1 and 2 of them still had intact data
  (the rest are reported `overwritten`, with name, size and times but no content). Which files survive
  differs from run to run, because Windows' own background writes differ (one run lost its file
  records to a Store app update within 50 seconds). A deleted SQLite journal (`anythingllm.db-journal`)
  was also found once; it is not parsed yet.
- **Freelist alone is not enough**: the first two rounds had 0 freed database pages. The deleted rows
  sat in unused space inside live pages, which is why `sqlite_deleted.py` scans those too.
  SQLite overwrites the first 4 bytes of a deleted cell with a free-block header (this wipes the
  row id and the length); the row is rebuilt from its record header and accepted only if that
  header's size matches the cell exactly.
- **Journals**: free-space SQLite journals only keep pre-delete pages if the delete is the last
  write before shutdown. Only one relevant journal survived (2 intact pages, nothing new), so a
  journal carver was scoped and not built.
- A later write can overwrite the end of a deleted row, so some chats come back `partial`
  (prompt and the start of the reply, no timestamps).

## Proven findings (Open WebUI v0.13.0, Docker, 5 Nov 2026)

Image `ghcr.io/open-webui/open-webui:v0.13.0` (digest `sha256:2272b0fb7c8783a016bcc179abb467cfa34590c99c5e6560fe0e9155b4820a09`),
data bind-mounted to a host folder, OpenRouter as the LLM, admin account created by hand. Evidence is
copied after a clean `docker stop` at the end of each step (`s0` baseline, then `s1`-`s4`, each adding
one action). Open WebUI runs SQLite in **WAL mode**, so `webui.db-wal` and older page copies matter.

| User action | Recovered |
|---|---|
| Delete a chat | the chat title, the user's prompt in full and the model reply as `partial`, from older copies of the database pages (122 hits for the text in `s1`) |
| Archive a chat | nothing is deleted; the chat and its messages are reported `hidden` |
| Remove a file from a knowledge base | this deletes the whole file: the `file` row, the PDF in `uploads/` and its ChromaDB collection go. Recovered: the `file` row, the link row and 12 of 16 chunks of text, named from the file id |
| Delete a knowledge base | the knowledge base row with its name, and about 150 chunks (151 with the current code; the file `k2.pdf` itself stays). The link row to the file is left behind as an orphan |

- **Fragile**: after the next restart the WAL is merged into the main file and the old page copies are
  overwritten. The deleted chat's text went from 122 hits in `s1` to 0 in `s2`. Capture the data
  straight after the delete, exactly as with AnythingLLM and SQLite page reuse.
- **ChromaDB**: `vector_db/chroma.sqlite3` keeps each chunk's text in `embedding_metadata` under the key
  `chroma:document`; deleting leaves those rows in free pages. Junk rows from the search-index
  tables are removed by requiring a readable key.
- `recover()` now reads the database as SQLite sees it (main file plus current WAL frames) and every
  earlier version of each table page, so a row that is in an older version but not in the database
  was deleted. The older version still holds it whole, with its row id.

## Proven findings (TRIM on versus off, Windows 10 VM, 12 Nov 2026)

Each arm starts from the same "before-delete" snapshot (4 cores, 8 GB). A control file of 20 MB filled
with the byte `0xAB` is created, its clusters are read with `fsutil file queryextents`, then
`a.pdf` and `b.pdf` are deleted in AnythingLLM, the control file is deleted, `Write-VolumeCache C`
flushes the disk, and the VM is shut down with VMware's soft shutdown (a real gap of 25-40 seconds
from the last delete to power-off, taken from the Lance version times and `vmware.log`). The image is
exported and the control file's clusters are read back.

| Arm | `DisableDeleteNotify` | Control file clusters still intact | Zeroed | Reused by other data |
|---|---|---|---|---|
| A, TRIM off | 1 | 5,025 of 5,120 (98.1%) | 0 | 95 |
| B, TRIM on | 0 | 5,116 of 5,120 (99.9%) | 0 | 4 |

- **TRIM made no difference in this VMware VM.** Windows was told to send TRIM, but the virtual
  NVMe disk (a growable VMDK) did not erase the freed clusters. A VM therefore shows the best case for
  an examiner. It does not show what a physical SSD does: the earlier test on the NVMe drive of the
  development machine (TRIM on) erased freed blocks within seconds. Report both, and do not
  generalise this result to physical SSDs.

## Proven findings (AnythingLLM Desktop, Ubuntu 26.04.1 on ext4, 24 Nov 2026)

AppImage in a VMware VM, 50 GB image exported with `vmware-vdiskmanager -r <current .vmdk> -t 2`. The VM
held two workspaces from 4 Nov (chats, `a.pdf`, `b.pdf`) plus two new chats on 24 Nov. The last actions
were deleting both workspaces (`event_logs`: `workspace_deleted` at 08:15:24 and 08:15:34 UTC), then
`sudo poweroff` from inside Ubuntu; `vmware.log` shows power-off at 08:16:01 UTC, a gap of **27 seconds**.
(The tester remembered deleting one workspace; the event log shows two.)

| What | Result |
|---|---|
| Deleted workspace rows | both recovered from free space (names, slugs, created times) |
| Chats | all 10 prompt/reply pairs recovered in full, including the two from 24 Nov (answer text complete) |
| Documents | both workspace-document links recovered (`a.pdf`, `b.pdf` JSON names) |
| Document text | 65 chunks recovered by **raw carving** of Lance fragments (two carved files, 57 + 8 chunks) with no file record |
| Deleted files via the file system | 0, as expected: ext4 clears the block pointers when a file is deleted |

- This confirms the expectation in the notes: on ext4 the file-system route finds nothing, and raw carving
  plus SQLite free-space recovery do the work.
- The raw carving found the vector data even though the `.lance` files had no directory entry.
- Cosmetic bug: the extraction line prints the folder as
  `/usr/src/linux-headers-.../asm//home/ubuntu/.config/...storage` (a bad path prefix in the label, not in
  the data). Check `image.py` if time allows.
- Gap: this is one run with a gap under 30 seconds; a longer gap was not tried on ext4.

## Design facts

- **No custom Lance format parser is needed for intact fragments.** `lance.dataset()` refuses a
  carved fragment with no manifest, but `lance.file.LanceFileReader` reads it fine (all rows, all
  columns, text + vectors). The hard parts are *carving boundaries* out of unallocated space (Lance
  files end with the ASCII marker `LANC`) and *salvaging damaged fragments*: truncating a fragment
  to 90% makes the reader reject the whole file.
- **AnythingLLM has no WAL** (`journal_mode = delete`); WAL history only applies to Open WebUI,
  ChromaDB and Ollama's app database.
- **Prior art to cite and differentiate from**: LangurTrace (chat apps, live rows only, KAPE
  layout), Ghost Vectors arXiv 2606.18497 (deleted embeddings persist, but index-layer attack
  study, no tool, no apps), bring2lite / FQLite / SQLite Dissect (generic rows, no app semantics,
  cannot read LanceDB).
- The CSV is a "CSV timeline"; Autopsy cannot import it as artifacts.

## Implementation notes (rebuild, documents, Ollama, evidence safety)

Verified on a teammate's real AnythingLLM Desktop, Open WebUI v0.13.0 (Docker) and Ollama 0.40.16
data, and on **simulated** many-chunk evidence (rows written by a script into copies of the real
databases; the real apps still need the same test by hand).

- **Evidence was being changed.** Opening a WAL-mode database (`webui.db`, Ollama's `db.sqlite`)
  with `mode=ro` creates `-wal`/`-shm` files when they are missing (after a clean shutdown) and
  rewrites `-shm` when they exist. `tracellm/sqlite_ro.py` now opens such a database `immutable`,
  or from a temporary copy when the WAL has content. Every parser and `recover()` go through it.
- **`rebuild.py`** groups by the parser's `doc_key` (not the title), keeps one copy of each chunk
  (same text ignoring spacing, or same recorded position; complete and clean copies win), orders
  by recorded position, then stored order, then shared text, and reports a real
  `percent_recovered` with what it is measured against. `rebuild_records()` is shared by both
  parsers. A rebuilt document is checked against the original text when that still exists.
- **AnythingLLM**: `direct-uploads/` (files attached straight to a chat) are parsed; they are not
  embedded, and a chat answer cites their id. A vector-cache file is named
  `uuid5(URL namespace, docpath)`, which ties an orphaned cache file to a recovered workspace
  link row. `wordCount` is `text.split(" ")`, so the same count on the rebuilt text gives the
  percentage. Chunks carry the embed time (first Lance version they are in).
- **Open WebUI**: `chat_message.content` is JSON (a quoted string), `sources` names the files an
  answer was given, `file.data.content` holds the extracted text, `chat_file`/`knowledge_file`
  say where a file was used. A file in a knowledge base has its chunks twice (collection
  `file-<id>` and the knowledge base's own collection); both are reported, one is rebuilt. The
  `knowledge-bases` collection is one entry per knowledge base, reported as an event, not text.
  Chunk rows carry `start_index`, `file_id` and `size`; the recovery asks for rows down to 12
  bytes for this table so the positions of deleted chunks come back.
- **Ollama**: the desktop app keeps its chats in `%LOCALAPPDATA%\Ollama\db.sqlite` (WAL mode)
  and the server log there records every `/api/chat` with a local time; the nearest log line
  with a UTC offset gives the zone. `~/.ollama/history` holds prompts typed at `ollama run`.
  Ollama does not store what Open WebUI or AnythingLLM send it. Tested on a real install
  (Ollama 0.40.16, 12-13 Nov): terminal history, the model, server-log events, and a desktop-app
  chat kept and one deleted; the deleted chat came back with its reply.
- **CLI**: several evidence folders in one run, `--live` to add this machine's default
  locations, and hashing skips Open WebUI's `cache/` and Ollama's `models/blobs/`. With no
  folder given, Open WebUI's Docker data folder is taken from `docker inspect` (read only, no
  guessing at folder names; otherwise name it with `--live <folder>`), so
  `python -m tracellm.cli` alone covers all four apps. The default output is `output/`,
  and the terminal names any evidence file whose hash changed (an app left running).
- **Report** (0.2.0): the Documents tab lists one entry per document with sub-tabs (full text,
  chunks in order, evidence, used in chats), knowledge bases and Ollama models in their own lists.
- **`sqlite_deleted.py`, merged free blocks**: when neighbouring cells are deleted SQLite merges
  them into one free block, so the 4-byte header no longer states the single cell's size and the
  old exact-size test dropped the cell. A cell is now also read when the rest of the block is a
  freed cell (its stale header accounts for the bytes left over, or a whole cell starts there).
  On a teammate's real AnythingLLM database this brought back a sixth deleted chat
  ("summarize the document", 23 Sep 08:35:03 UTC, thread 2) with no false rows added.
- **Silently damaged chunks**: a deleted chunk row can come back with its start intact and its
  tail overwritten by another row's text, not marked partial. `rebuild.py` reports every join
  where two chunks' recorded positions say they overlap but their text does not
  (`suspect_joins`), and the report warns on that document.
- **Short overlaps** are trimmed only when they are whole lines (as AnythingLLM's splitter makes
  them), so a word that repeats across a join by chance is not cut.
- `python -m tracellm.selftest` runs all eight self-checks; `parsers/openwebui.py` has one now.
- **Limit seen in the final test (12-13 Nov, real apps):** adding a new knowledge base file and a new chat
  overwrote the space of a deleted chat, a deleted row and 70 deleted knowledge-base chunk copies. The
  raw bytes confirmed they were gone, so recovery fails once the space is reused.
- **Open WebUI does not remove a deleted file's vectors** from ChromaDB: after the file is deleted its
  chunks are still live there.
- **Proof that reused space is not shown as the old row.** A newer row can start anywhere inside a
  deleted row's bytes, and the overwritten bytes can still decode. `sqlite_deleted.py` therefore
  proves each recovered row: (1) if another cell starts inside the row's bytes, only the bytes before
  it are read and the row is partial (`_overwritten_from`, which also detects a later row whose start
  is covered by a free-block header); (2) text holding control characters is cut back before them and
  later columns dropped (`_mark_damage`); (3) a freelist trunk page's list of free pages is skipped;
  (4) the parsers treat a time outside 2000-2100 as overwritten. `_selftest_overwrite` checks that every
  recovered row is exactly a written row, or partial with only values from one written row. Rule for
  the whole tool: show what the evidence proves, mark what is damaged, drop what cannot be told apart.
- **Chunks with no name, and files stored twice (25 Nov, Open WebUI test C5).** Two deleted chunks
  came back with their text but without the rows naming their file. Chunk rows are numbered in the
  order they are stored and one file's chunks are stored together, so a nameless chunk whose row
  number lies inside exactly one document's run of rows, with no other document's rows in that run,
  is filed under it (`_by_row_number`); otherwise it stays unnamed. A file in a knowledge base is
  stored twice (rows 1..n, then n+1..2n), and ordering by row number put a chunk that survived only
  in the second copy after the end of the first; the gap between the copies is read from chunks
  that survived in both, and each chunk is ordered by its row within its own copy (`_stored_order`).
  C5 after the fix: the deleted file rebuilt from 57 chunks, 93.6%, every paragraph real and in
  order; its 8 missing sections were overwritten. Stress test on the copies from tests B2, B5 and C5
  (random 0-50% loss, shuffled): 1,920 runs, 0 failures.
- **Deleted knowledge base search entry (25 Nov, test C6).** Deleting a knowledge base also deletes
  its own ChromaDB entry ("<name>

<description>"). Recovered, it has no file id, so it showed as
  an unnamed document. It is now matched to the knowledge base by its text and reported as that
  knowledge base's search entry. Deleted knowledge-base/file links now name both sides instead of
  showing two ids.

## Not done and not recoverable

Not tested:

1. ~~A real Ollama install~~ Done 12-13 Nov (see Implementation notes).
2. macOS (documented as unverified).
3. Whether AnythingLLM's background job `cleanup-orphan-documents` ever deletes the orphaned
   `vector-cache` / `documents` JSON, whether it ever calls LanceDB `optimize()`/prune (which would
   destroy old versions), and files attached directly to a chat (`direct-uploads/`) after that job runs.
4. ~~The pinned `mintplexlabs/anythingllm:1.16.1` image~~ Done 25 Nov (test plan B1-B5: remove from
   workspace, `/reset`, delete thread, delete workspace; same results as the desktop app).
5. A comparison with Autopsy and LangurTrace on the same images.
6. TRIM on a physical SSD (the VM result does not transfer), and whether the guest could use TRIM at all.
7. Longer delete-to-capture gaps on ext4; the Ubuntu result is one run with a 27 second gap.
8. Open WebUI Desktop. (A deleted chat with an uploaded file was tested on 25 Nov, test C4: the
   chat came back with its prompts whole and its replies partial, still linked to the file.)

Not supported or not recoverable:

- E01 images: not supported, raw images only (`.dd`, `.raw`, a flat `.vmdk`, a fixed `.vhd`).
- Deleted files on NTFS after the clusters and file record are reused (4 minutes after the delete: none;
  about 30 seconds: some). Which files survive varies from run to run.
- Deleted files on ext4 through the file system: none (ext4 clears the block pointers); only carving works.
- Open WebUI's older page copies after the next restart (the WAL is merged and overwritten).
- Rows whose space was reused by a newer row (partial or gone). Rows under 50 bytes.
- Deleted SQLite journal files (`anythingllm.db-journal`) are found but not parsed.
- A deleted file's data on a physical SSD with TRIM on (freed blocks are erased within seconds).

## To do (updated 24 Nov 2026)

Final deliverables are due **Sun 29 Nov 2026**. The code is frozen apart from fixes.

1. ~~**Real Ollama install**~~ Done 12-13 Nov.
2. **Comparison with Autopsy and LangurTrace**, or a comparison by documented features (report).
3. **AnythingLLM owner**: draft the LanceDB report section. (The delete scenarios on the pinned
   v1.16.1 Docker image were re-run on 25 Nov, test plan B1-B5.)
4. **Open WebUI owner**: review the Open WebUI parser changes (`parsers/openwebui.py`).
5. **Optional**: parse the deleted `anythingllm.db-journal` files; fix the path label in `image.py`
   (see Known gaps).
6. **Deliverables**: user manual (start from the README "How to run"), 6-10 page IEEE report (at least 10
   references, 70% journals or conferences), 5-10 minute subtitled video.

## Known gaps

- Recovered rows shorter than 50 bytes are skipped (`MIN_PAYLOAD`, to avoid false hits). In Open WebUI
  this loses some short ChromaDB metadata rows, so a deleted file comes back with 12 of 16 chunks.
- Two tables with the same number of columns can match the same cell (Open WebUI's `chat_file` and
  `knowledge_file`); the parser filters the known case, but other pairs could still be confused.
- The extraction line for an ext4 image prints a wrong path prefix
  (`/usr/src/linux-headers-.../asm//home/ubuntu/...`); only the label is wrong, not the data.

## Repo

```
tracellm/
  record.py              the shared contract — every parser returns list[Record]
  cli.py                 entry point
  image.py, carve.py     disk-image intake + raw Lance carving
  parsers/ollama.py
  parsers/anythingllm.py chats, documents, Lance versions
  parsers/openwebui.py
  recovery/sqlite_deleted.py
  recovery/rebuild.py
  sqlite_ro.py                                              opens evidence databases without touching them
experiments/             proofs of concept + results README — NOT the tool, rewrite properly
```

`Record` fields: `timestamp, app, type, status, content, source_file, sha256, details`.
`sqlite_deleted.py` covers freelist pages, unused space in live pages, overwritten cell heads, WAL page history and partial rows.

## How to run

```
pip install pylance pytsk3
python -m tracellm.cli                     # this machine's apps, Open WebUI found via Docker
python -m tracellm.cli <evidence> -o output/<run name>
```

`output/` (gitignored) is the default.
Use a fresh subfolder per run for disk images.

`<evidence>` is an app data folder (or a folder containing several), or a raw disk image
(`.dd`, `.raw`, or a VMware `-flat.vmdk`). For an image it finds the app folders inside,
extracts them, recovers deleted files, carves Lance fragments, then runs the parsers. The output
dir gets `report.html`, `timeline.csv`, and `hashes_before.json` / `hashes_after.json`.

Each module has a self-check: `python -m tracellm.recovery.sqlite_deleted --selftest`,
`python -m tracellm.image --selftest`, `python -m tracellm.carve --selftest`,
`python -m tracellm.parsers.anythingllm --selftest`. The SQLite recovery also runs on its own:
`python -m tracellm.recovery.sqlite_deleted <db> [table ...]`.

Working experiment scripts (all verified against real evidence):

- `experiments/sqlite_deleted_rows.py <db> <table>` — freelist scan + record-header decode; the
  schema validation (column count + length checks) is what stops false positives. Has `--selftest`.
- `experiments/lancedb_versions.py <table dir>` — version diffing; `--fragment` reads a carved file.
- `experiments/carve_disk_image.py <image> --find TEXT` — TSK deleted entries + raw content scan.

Deps: `pylance`, `pytsk3` (both install cleanly on Windows via pip).

## Team split

| Person | Owns |
|---|---|
| Lead | app detection across OS, hashing/chain of custody, Ollama parser, HTML+CSV report, integration |
| AnythingLLM owner | AnythingLLM: chats, documents, LanceDB version recovery |
| Open WebUI owner | Open WebUI: chats, uploaded files, live ChromaDB chunks |
| SQLite and rebuild owner | deleted SQLite rows (shared by both apps), rebuilding documents from chunks |

## Test environment

- AnythingLLM in Docker, storage bind-mounted to a host folder so evidence is directly readable.
  Pin `mintplexlabs/anythingllm:1.16.1`; the dev container ran the `master` build (16 Sep 2026).
- Any chat model works (dev used LM Studio with `qwen2.5-coder-14b`); the model does not affect
  where data is stored. Record which model each test folder used.
- Scenario procedure: snapshot/copy the storage folder, start container, perform ONE action, stop
  container, analyse. Restore the copy before the next scenario.
- Never commit real evidence or "SIT Restricted" material to the repo; use made-up test documents.

## Exact versions (as of 4 Nov 2026)

Read from the machines themselves, not from memory. Put these in the report's evaluation setup.

**Where TraceLLM runs (host)**

| Item | Version |
|---|---|
| OS | Windows 11 Home 23H2, build 22631.6199 (the registry label says "Windows 10 Home"; build 22631 is Windows 11) |
| Python | 3.10.11, 64-bit |
| pylance (module `lance`) | 13.0.0 |
| pyarrow / numpy / lance-namespace | 25.0.1 / 2.2.6 / 0.11.1 |
| pytsk3 (The Sleuth Kit bindings) | 20260715 |
| SQLite inside Python (`sqlite3`) | 3.40.1 |
| git / Docker | 2.46.0.windows.1 / 29.9.2 |
| VMware Workstation | 26.0.1 build-25688693, virtual hardware version 22 |

`pyproject.toml` pins `pylance==13.0.0` (module `lance`) and `pytsk3==20260715`; `lancedb` was removed
because nothing used it. If a pin fails to install on another OS, relax it and record the version here.

**Windows test VM (the NTFS images)**

| Item | Version |
|---|---|
| Guest OS | Windows 10 Home x64, 22H2, OS build 19045.6456 (from `winver`) |
| Virtual machine | 4 cores in 1 processor, 8192 MB RAM (2 vCPU and 4096 MB for the 29 Oct - 3 Nov rounds), 60 GB growable disk on a virtual NVMe controller, GPT, NTFS, 4096-byte clusters |
| TRIM | off in the guest (`fsutil behavior set DisableDeleteNotify 1`) |
| AnythingLLM Desktop | 1.19.0 (product version of `AnythingLLM.exe`) |
| LLM / embedder | OpenRouter, model "cohere: north mini code"; the app's built-in embedder |
| Database | `anythingllm.db` last written by SQLite 3.41.2, page size 4096, `journal_mode = delete` |
| LanceDB tables | Lance data storage version 2.0 |
| Raw image export | `vmware-vdiskmanager -r <current .vmdk> -t 2`; the `-flat.vmdk` is the raw image |

**Docker evidence (Sept 2026)**

| Item | Version |
|---|---|
| AnythingLLM | Docker `master` build of 16 Sep 2026; the pinned `mintplexlabs/anythingllm:1.16.1` has not been re-tested |
| Database / Lance | SQLite 3.41.2 last writer, Lance data storage version 2.0 (same as Desktop) |
| Chat model | LM Studio with `qwen2.5-coder-14b` |

**FAT16 lab images**: built by `experiments/make_test_image.sh` in an `alpine` Docker container
with `mtools` and `dosfstools` from `apk`. The alpine and package versions were not pinned.

**Open WebUI (Docker, 5 Nov 2026)**

| Item | Version |
|---|---|
| Open WebUI | v0.13.0, the latest stable release (published 3 Nov 2026), image digest `sha256:2272b0fb7c8783a016bcc179abb467cfa34590c99c5e6560fe0e9155b4820a09`, 6.46 GB |
| Docker | 29.9.2 on the Windows 11 host |
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2` (downloaded on first start) |
| LLM | OpenRouter (model chosen in the app) |
| Database | `webui.db` and `chroma.sqlite3` (ChromaDB), `webui.db` in WAL mode |

The 14 Oct Open WebUI evidence in `projectesting/open-webui` came from an earlier, unrecorded version.

**Ubuntu VM (Linux test)**

| Item | Version |
|---|---|
| OS | Ubuntu 26.04.1 LTS, VMware virtual machine |
| Python | 3.14.4 (a venv; `pip install -e .` pulled pylance 13.0.0 `cp310-abi3`, pytsk3 20260715 `cp314`, pyarrow 26.0.1, numpy 2.5.4) |
| SQLite inside Python | 3.46.1, built with `SECURE_DELETE` (the default is on, which zeroes deleted data; the tests turn it off) |
| AnythingLLM Desktop | AppImage (needs `libfuse2`); data in `~/.config/anythingllm-desktop/storage` |

The `sqlite_deleted` selftest builds its test data with the system SQLite, so it must not depend
on where a given SQLite version places a new cell (it failed on 3.46.1 until it was made
independent of that).

**Not tested**: a real Ollama install, macOS.
