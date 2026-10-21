# Experiments

Proof-of-concept scripts and results from the feasibility tests. These are **not** the tool.
Each one proves that one recovery technique works, so the real parsers can be built with
confidence. Rewrite them properly in `tracellm/`; don't ship these.

Setup:

```bash
pip install pylance pytsk3
```

## Results (25 Sep 2026, AnythingLLM Docker `master` build, Windows 11)

| User action | What the app shows | What we recovered | Script |
|---|---|---|---|
| Delete document from workspace | nothing | all 8 chunks with full text, from older LanceDB versions | `lancedb_versions.py` |
| `/reset` the chat | empty chat | every prompt and reply; rows only get `include = 0` | plain SQL query |
| Delete a chat thread | nothing | all 4 chats rebuilt: prompt, reply, timestamp, thread, from freelist pages | `sqlite_deleted_rows.py` |
| Delete the whole workspace | nothing | full document text from the orphaned `vector-cache/*.json` and `documents/*.json` that survive unreferenced; the `.lance` folder itself is unlinked | — |
| Deleted files on a disk image | nothing | `.lance` fragment and vector cache carved back **byte-identical** (SHA-256 matched) | `carve_disk_image.py` |

## Scripts

### `sqlite_deleted_rows.py`
Reads a SQLite file directly, follows the freelist, and decodes deleted rows from the raw
pages (record header -> serial types -> values). Validation against the table schema is what
makes it usable: without the column-count and length checks, most candidate offsets decode
into plausible-looking garbage.

```bash
python sqlite_deleted_rows.py path/to/anythingllm.db workspace_chats
python sqlite_deleted_rows.py --selftest
```

Notes: AnythingLLM uses `journal_mode = delete`, so there is no `-wal` file to parse; check
Open WebUI and ChromaDB separately. Recovery only works while the freed pages have not been
reused, and `VACUUM` or `secure_delete` destroys everything.

### `lancedb_versions.py`
Diffs consecutive LanceDB versions: rows in version N missing from N+1 were deleted at N+1's
timestamp. `--fragment` reads a lone `.lance` data file, e.g. one carved from unallocated
space, which `lance.dataset()` refuses because it has no manifest.

```bash
python lancedb_versions.py .../storage/lancedb/my-workspace.lance
python lancedb_versions.py carved_fragment.lance --fragment
```

### `carve_disk_image.py`
Two passes over a disk image: deleted directory entries via The Sleuth Kit, then a raw content
scan for files whose records are gone. Both are needed - in our test only 1 of 4 deleted
entries still had a usable record, while content carving recovered all of them.

```bash
python carve_disk_image.py evidence.dd --out carved --find "CANARY-ALPHA-1111"
```

### `make_test_image.sh`
Builds a 64 MB FAT16 image holding an AnythingLLM storage folder with one file deleted, using
mtools inside a container - no admin rights, no VM. Also stages a Lance fragment that is deleted *and* has its directory entry zeroed, which only raw carving can find. Used to test `tracellm <image>` intake:
on 21 Oct 2026 the deleted `documents/deleteme.json` came back byte-identical (SHA-256
`5fe32e9c...`) and was reported as `deleted_recovered`.

```bash
./make_test_image.sh "$APPDATA/anythingllm-desktop/storage" /tmp/imgbuild
python -m tracellm.cli /tmp/imgbuild/test.img -o out
```

## Caveats to repeat in the report

- **TRIM**: on an SSD the drive erases freed blocks within seconds of a delete. Carving worked
  on a fixed VHD (a VM's disk behaves the same); expect it to fail on a live NVMe system disk.
- **Write caching**: files copied and then quickly deleted never reached the disk at all in our
  first run - only the file records survived, with the right sizes and no content.
- **Reuse**: SQLite hands out freed pages to the *next* write, so deleted chats are overwritten
  soon, not eventually. Seize the machine quickly.
- Open WebUI / ChromaDB: nothing verified yet.
