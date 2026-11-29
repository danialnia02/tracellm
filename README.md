# TraceLLM

A forensic tool that recovers chats and document text from local LLM apps, including what the user deleted.

**Supports:** AnythingLLM (LanceDB), Open WebUI (ChromaDB) and Ollama, from a data folder or a raw disk image.

## The problem

People now keep private conversations and documents in AI apps that run on their own computer. When a
user deletes a chat or a document, the app hides it, but the data usually stays on disk. An investigator
who opens the app sees nothing, and a general forensic tool sees only database and vector-store files it
cannot read. Existing tools read only live rows, so what was deleted is missed.

## What TraceLLM does

- **Recovers at three layers:** the app's own history (older LanceDB versions), deleted rows inside its
  SQLite databases, and deleted files on a disk image (NTFS file-table recovery and carving).
- **Rebuilds documents:** puts the recovered chunks back in order, so a deleted document can be read again.
- **Labels every record** as live, hidden, deleted-recovered or partial, and ties it to the file it came from.
  Parts that were overwritten are marked partial, never guessed.
- **Preserves the evidence:** it opens everything read-only, and fingerprints (SHA-256) every file before
  and after to prove nothing changed.
- **Reports:** an HTML report (overview, chats, documents, timeline, integrity) and a `timeline.csv`.

| User action | Still recoverable |
|---|---|
| Remove a document from a workspace | all its chunk text, and when it was removed |
| Delete a chat or thread | the prompts and answers, from the database or its free space |
| Delete a workspace or knowledge base | its name, chats and rebuilt documents |
| Delete files on a disk image | files and vector data, if the space was not reused |

Results depend most on how soon the evidence is captured after the deletion. The full list, with its
limits, is in the [manual](manual.md#6-what-can-and-cannot-be-recovered).

## Quick start

Needs Python 3.10 or newer, or `tracellm.exe` from the [Releases page](https://github.com/danialnia02/tracellm/releases) (no Python needed).

```powershell
pip install -e .
```

Quit the apps first (also from the system tray), then:

```powershell
python -m tracellm.cli -o output\live                       # this machine's apps
python -m tracellm.cli D:\evidence\storage -o output\case1  # a copied data folder
python -m tracellm.cli D:\images\disk-flat.vmdk -o output\image1   # a raw disk image
```

Open `output\<name>\report.html`. The last line of the run must say that all files are unchanged.

Full instructions (every option, reading the report, limits, troubleshooting): [manual.md](manual.md).

Course project for ICT3215 Digital Forensics, Singapore Institute of Technology.
