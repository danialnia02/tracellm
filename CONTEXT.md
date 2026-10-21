# TraceLLM — project context

Handoff notes so anyone (human or AI) can pick this up without re-deriving the work.
Last updated 21 Oct 2026.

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
2. **Application-level recovery** — LanceDB version diffing, chats only *flagged* hidden, deleted
   SQLite rows rebuilt from freelist pages, orphaned caches left after workspace deletion.
3. **Storage-level recovery** — works from a disk image (.dd/.E01) or mounted volume via `pytsk3`,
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

## Corrections to earlier assumptions (do not regress these)

- **No custom Lance format parser is needed for intact fragments.** `lance.dataset()` refuses a
  carved fragment with no manifest, but `lance.file.LanceFileReader` reads it fine (all rows, all
  columns, text + vectors). The genuinely hard parts are *carving boundaries* out of unallocated
  space (Lance files end with the ASCII marker `LANC`) and *salvaging damaged fragments* —
  truncating a fragment to 90% makes the reader reject the whole file.
- **AnythingLLM has no WAL.** `journal_mode = delete`, so WAL parsing only applies to Open WebUI /
  ChromaDB. Check their journal mode before scoping that work.
- **AnythingLLM GitHub issues #6212 / #6301 do not support the pitch.** #6212 is about failed
  deletes against remote vector DBs; #6301 leaked `document_vectors` *SQLite* rows only, is fixed
  (PR #6323), and never concerned text. The real argument is LanceDB's by-design version retention.
- **"Autopsy-compatible CSV" is wrong** — Autopsy cannot import a CSV as artifacts. Say "CSV
  timeline", or build an Autopsy ingest module as a stretch goal.
- **Prior art to cite and differentiate from**: LangurTrace (chat apps, live rows only, KAPE
  layout), Ghost Vectors arXiv 2606.18497 (deleted embeddings persist, but index-layer attack
  study, no tool, no apps), bring2lite / FQLite / SQLite Dissect (generic rows, no app semantics,
  cannot read LanceDB).

## Still untested

1. Does `cleanup-orphan-documents` (an AnythingLLM background job) eventually delete the orphaned
   `vector-cache` / `documents` JSON?
2. File attached directly in chat (`direct-uploads/`) — recoverable after that job removes it?
3. Open WebUI / ChromaDB: **all** scenarios. Nothing verified. Its actions differ (delete chat,
   archive chat, delete file from a knowledge base) — `/reset` is AnythingLLM-only.
4. Re-run the 4 scenarios on the pinned `mintplexlabs/anythingllm:1.16.1` image; findings so far are
   from the newer `master` build.
5. Whether AnythingLLM ever calls LanceDB `optimize()`/prune, which would destroy old versions.
6. Native installs in VMs (Windows 11 + Ubuntu) for the final evaluation set and disk images.
   (Windows desktop install **confirmed 21 Oct 2026**: the folder layout, the 12 columns of
   `workspace_chats`, `journal_mode = delete` and page size 4096 all match Docker, and
   `detect.py` finds `%APPDATA%\anythingllm-desktop\storage` unaided. Extra folders are
   cosmetic: `engines/`, `hotdir/`, `logs/`. It hashes ~705 files because `models/` holds the
   bundled embedder — consider excluding or hashing that separately.)

## Repo

```
tracellm/
  record.py              the shared contract — every parser returns list[Record]
  cli.py                 entry point                        (Danial)
  image.py, carve.py     disk-image intake + raw Lance carving (Danial)
  parsers/ollama.py                                         (Danial)
  parsers/anythingllm.py                                    (Yue Heng)
  parsers/openwebui.py                                      (Naqib)
  recovery/sqlite_deleted.py, rebuild.py                    (Emily)
experiments/             proofs of concept + results README — NOT the tool, rewrite properly
```

`Record` fields: `timestamp, app, type, status, content, source_file, sha256, details`.
Only `recovery/sqlite_deleted.py` and `recovery/rebuild.py` are still `NotImplementedError` stubs.

Working experiment scripts (all verified against real evidence):

- `experiments/sqlite_deleted_rows.py <db> <table>` — freelist scan + record-header decode; the
  schema validation (column count + length checks) is what stops false positives. Has `--selftest`.
- `experiments/lancedb_versions.py <table dir>` — version diffing; `--fragment` reads a carved file.
- `experiments/carve_disk_image.py <image> --find TEXT` — TSK deleted entries + raw content scan.

Deps: `pylance`, `pytsk3` (both install cleanly on Windows via pip).

## Team split

| Person | Owns |
|---|---|
| Danial (lead) | app detection across OS, hashing/chain of custody, Ollama parser, HTML+CSV report, integration |
| Yue Heng | AnythingLLM: chats, documents, LanceDB version recovery |
| Naqib | Open WebUI: chats, uploaded files, live ChromaDB chunks |
| Emily | deleted SQLite rows (shared by both apps), rebuilding documents from chunks |

## Test environment

- AnythingLLM in Docker, storage bind-mounted to a host folder so evidence is directly readable.
  Pin `mintplexlabs/anythingllm:1.16.1`; the dev container ran the `master` build (16 Sep 2026).
- Any chat model works (dev used LM Studio with `qwen2.5-coder-14b`); the model does not affect
  where data is stored. Record which model each test folder used.
- Scenario procedure: snapshot/copy the storage folder, start container, perform ONE action, stop
  container, analyse. Restore the copy before the next scenario.
- Never commit real evidence or "SIT Restricted" material to the repo; use made-up test documents.
