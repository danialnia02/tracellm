# Handoff: project status as of 24 Nov 2026

Deadline is **Sun 29 Nov 2026**. The code is frozen apart from fixes.

| File         | What it is for                                                                                                           |
| ------------ | ------------------------------------------------------------------------------------------------------------------------ |
| `TEST.md`    | how to test, and what to expect (start here if you are testing)                                                          |
| `HANDOFF.md` | this file: what is done, what is left, who does it                                                                       |
| `CONTEXT.md` | the reference: findings with numbers, design facts, versions, what is not recoverable. It is the evidence for the report |
| `README.md`  | what the tool is and how to run it                                                                                       |

## Done and tested

| Area                                                                  | State                                                                                                                |
| --------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| AnythingLLM (Docker, Windows desktop on NTFS, Ubuntu desktop on ext4) | chats, hidden chats, deleted documents, threads and workspaces, Lance version diff, orphaned caches                  |
| Open WebUI v0.13.0 (Docker)                                           | delete chat, archive chat, remove file from a knowledge base, delete a knowledge base (WAL history + ChromaDB)       |
| Disk images                                                           | NTFS file-table (MFT) recovery of deleted files, raw Lance carving, partition and folder extraction                  |
| TRIM on versus off                                                    | done: no difference in the VMware VM                                                                                 |
| SQLite recovery                                                       | rows rebuilt from free space and old page versions; a later row that overwrote a deleted one is detected (`96a893b`) |
| Team work                                                             | AnythingLLM owner: HTML report, Documents tab, read-only SQLite, row verification. Rebuild owner: document rebuilder |
| E01 images                                                            | dropped: raw images only                                                                                             |

## Left (anything not done goes in the report as a limitation)

1. **Real Ollama install** (friend): see the Ollama section of `TEST.md`.
2. **Comparison with Autopsy and LangurTrace** on the same data, or by documented features (report).
3. **AnythingLLM owner**: re-run the delete scenarios on the pinned `mintplexlabs/anythingllm:1.16.1` image, draft the LanceDB report section.
4. **Open WebUI owner**: review the Open WebUI parser changes (`parsers/openwebui.py`).
5. **Lead, optional**: parse deleted `anythingllm.db-journal` files; fix the path label for ext4 images in `image.py`.
6. **macOS**: not tested, documented as unverified.
7. **Deliverables**: user manual, 6-10 page IEEE report (Google Doc, "DF Final 2 Report" tab), 5-10 minute subtitled video.

## Data that is not in the repo (the lead's machine)

- `../projectesting/owui-v0.13.0/{s0..s4}`: Open WebUI states after each action.
- `../projectesting/ntfs-out-2`, `ntfs-out-3`: folders extracted from the Windows 10 VM; the VMware VMs and snapshots.
- The disk images were deleted to save space; `CONTEXT.md` says how to export them again
  (`vmware-vdiskmanager -r <current .vmdk> -t 2`; the `-flat.vmdk` is the raw image).

## Rules

- Do not change the `Record` fields (`tracellm/record.py`) without telling the team.
- Write analysis output to `project/output/<run>` (gitignored), never to the repo or `projectesting`.
- No `Co-Authored-By` lines or session links in commit messages.
- Report limits honestly: results depend on how soon the data is captured, and the VM TRIM result does
  not transfer to a physical SSD.
