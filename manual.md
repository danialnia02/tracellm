# TraceLLM user manual

TraceLLM is a read-only forensic tool. It examines the data folders of AnythingLLM, Open WebUI and
Ollama, or a raw disk image that contains them, and writes a report of the chats, documents and events
it finds, including data the user deleted.

Contents: [1 Before you start](#1-before-you-start) · [2 Install](#2-install) ·
[3 Run it](#3-run-it) · [4 Read the report](#4-read-the-report) · [5 Examine a disk image](#5-examine-a-disk-image) ·
[6 What can and cannot be recovered](#6-what-can-and-cannot-be-recovered) · [7 Troubleshooting](#7-troubleshooting) ·
[8 Check that it works](#8-check-that-it-works) · [9 How it works](#9-how-it-works) · [10 Build the exe](#10-build-the-windows-executable)

## 1. Before you start

**Supported evidence**

| App | Where its data lives | Found automatically |
|---|---|---|
| AnythingLLM Desktop | Windows `%APPDATA%\anythingllm-desktop\storage`, Linux `~/.config/anythingllm-desktop/storage` | yes |
| AnythingLLM in Docker | the folder you mounted as `/app/server/storage` | no, name the folder |
| Open WebUI in Docker | the volume or folder mounted as `/app/backend/data` | when Docker Desktop is open (see 3.2) |
| Ollama | `~/.ollama` (prompt history, model list) | yes |
| Ollama desktop app (Windows) | `%LOCALAPPDATA%\Ollama` (chat database) | yes |
| Disk image | `.dd`, `.raw`, VMware `-flat.vmdk`, fixed `.vhd` | no, name the file |

Tested on Windows 10 and 11 and Ubuntu. macOS is not tested. E01 images are not supported: convert to raw first.

**Do this first, in this order**

1. **Quit the apps.** Close AnythingLLM and Ollama (also from the system tray) and stop the Open WebUI
   container (`docker stop <name>`). A running app keeps writing to its files, and the report will say
   a file changed.
2. **Do not restart Open WebUI** before you examine it. Its older database pages vanish at the next restart.
3. **Examine as soon as you can.** Deleted data disappears when the space is reused. On a disk image it
   can be gone within minutes (NTFS) or is not recoverable at all (ext4 files, see section 6).
4. If the evidence matters, copy it first and examine the copy. TraceLLM never writes to the evidence,
   but a copy protects you from the app starting up by mistake.

## 2. Install

**Option A: the executable (Windows, no Python needed).** Download `tracellm.exe` from the
[Releases page](https://github.com/danialnia02/tracellm/releases) and put it anywhere. It is one file of about 430 MB.

**Option B: from source.** Needs Python 3.10 or newer.

```powershell
git clone https://github.com/danialnia02/tracellm.git
cd tracellm
python -m venv .venv
.venv\Scripts\activate          # Linux and macOS: source .venv/bin/activate
pip install -e .
```

This installs the two libraries it needs (`pylance`, `pytsk3`) and a `tracellm` command. In the examples
below, `tracellm` means either `tracellm.exe` or `python -m tracellm.cli`.

## 3. Run it

### 3.1 Examine this machine

```powershell
tracellm -o output\live
```

With no folder given, TraceLLM looks for AnythingLLM Desktop, Ollama and the Ollama app in their normal
install folders, and for Open WebUI through Docker. It prints what it found at step 1.

### 3.2 Open WebUI in Docker

Open WebUI keeps its data in a folder or volume you chose, so TraceLLM does not guess it. If Docker Desktop
is open, it asks Docker (`docker inspect`, read only) and finds it by itself. If it cannot, name the folder:

```powershell
tracellm --live C:\owui-data -o output\live
```

`--live` adds the folder to the apps on this machine. For a Docker named volume on Windows the folder is
`\\wsl.localhost\docker-desktop\mnt\docker-desktop-disk\data\docker\volumes\<volume name>\_data`.

### 3.3 Examine copied evidence

Name the folder or folders. Only what you name is examined:

```powershell
tracellm D:\evidence\anythingllm-storage D:\evidence\openwebui-data -o output\case1
tracellm D:\evidence -o output\case1       # a parent folder that holds several app folders
```

### 3.4 Options

| Option | Meaning |
|---|---|
| `evidence ...` | one or more app folders, a parent folder, or one raw disk image |
| `--live` | also examine this machine's apps, on top of what you named |
| `-o OUTPUT` | output folder (default `output`). Each run overwrites it, so give each case its own name |
| `-h` | help |

### 3.5 What the run prints

```
[1/5] Looking for LLM app data ...        which folders were found
[2/5] Fingerprinting evidence files        SHA-256 of every file, before
[3/5] Recovering chats, documents, events  records found per app, and how many were deleted
[4/5] Fingerprinting again                 must say "all N unchanged"
[5/5] Writing report
```

If step 4 names a file whose fingerprint changed, an app was still running. Close it and run again.

## 4. Read the report

Open `report.html` in the output folder in any browser. It works offline.

| Tab | What it shows |
|---|---|
| Overview | the findings at the top (for example a deleted document that was used to answer chats), counts of what was found, and which recovery method found what |
| Chats | every conversation, as the app showed it. Deleted messages have a red badge and dashed bubbles. A source chip under an answer opens the document the AI read |
| Documents | every document, with its text. A deleted document is rebuilt from its chunks, in reading order. If the original file still exists, a "Rebuild check" compares the two word for word. Also lists chunks, knowledge bases and installed models |
| Timeline | every record in time order, filterable by app, type and status. Records with no known time are listed first |
| Integrity | the SHA-256 of every evidence file before and after, and whether they match |

**Status labels**

| Label | Meaning |
|---|---|
| Live | still visible in the app |
| Hidden by app | still in the database, but the app no longer shows it (for example after `/reset`, or an archived chat) |
| Deleted · recovered | the user deleted it and TraceLLM recovered it |
| Partial | part of the record was overwritten later. Only what survived is shown. TraceLLM never fills gaps by guessing |

**Other files in the output folder**

| File | Contents |
|---|---|
| `timeline.csv` | one row per record: `timestamp`, `app`, `type`, `status`, `content`, `source_file`, `sha256`, `details`. Open it in a spreadsheet and filter `status` for `deleted_recovered` |
| `hashes_before.json`, `hashes_after.json` | the SHA-256 of every evidence file. They must be identical |
| `extracted\` | for a disk image: the app folders and recovered files copied out of the image |

Every record names the file it came from (`source_file`), so another examiner can check it.

## 5. Examine a disk image

An image is an exact copy of a whole drive, including the space the system marks as free. Use it when the
user deleted whole files, such as the database of a deleted workspace.

```powershell
tracellm D:\images\suspect-flat.vmdk -o output\image1
```

- Give the raw file. For a VMware machine that is the `-flat.vmdk`, not the small `.vmdk` description file.
  If you only have the virtual machine, make the raw file with the machine **powered off**:
  `vmware-vdiskmanager.exe -r "<current disk>.vmdk" -t 2 "<out>.vmdk"`. It writes `<out>-flat.vmdk`.
- TraceLLM finds the app folders inside the image (NTFS and ext4), copies them to `extracted\`, then
  recovers deleted files from the file table (NTFS) and carves LanceDB fragments from free space.
- A 60 GB image takes about 4 to 10 minutes and writes about 3 GB into the output folder. Check that the
  disk has room, and use a new `-o` name each time, because a reused folder keeps old extracted files.
- To capture the evidence quickly, shut the machine down right after the deletion. A shutdown from the
  guest is fine.

## 6. What can and cannot be recovered

| User action | What TraceLLM recovers |
|---|---|
| Remove a document from an AnythingLLM workspace | all its chunk text from older LanceDB versions, and when it was removed |
| `/reset` a chat | the full chat, marked Hidden |
| Delete a chat thread | the prompts and answers. AnythingLLM keeps them in its database after the thread is gone, so they come back in full. Messages the app did erase are recovered from free space in the database (some may be Partial) |
| Delete a workspace | the workspace row (name, slug, created time), its chats, and orphaned vector and document files |
| Open WebUI: delete a chat | the title and prompt in full, and the reply, which may be Partial |
| Open WebUI: archive a chat | the chat and its messages, marked Hidden |
| Open WebUI: remove a file from a knowledge base | the file row, the link row, and most of the file's text chunks |
| Open WebUI: delete a knowledge base | its name and about 150 chunks, plus rebuilt documents |
| Ollama: deleted chats and prompts | prompts from `~/.ollama/history`, the model list, and the app's chat database on Windows |
| Disk image (NTFS) | deleted files found through the file table, if their space was not reused |
| Disk image (ext4) | the databases and carved vector files. The file system itself lists no deleted files |

**What it will not recover** (not a fault of the tool):

- Rows whose space a later write reused (they come back Partial or not at all), and rows under 50 bytes.
- Open WebUI's older data after the next restart of the app.
- Deleted files on an NTFS image after a few minutes, and on a physical SSD with TRIM, where the system
  may erase freed space within seconds.
- Deleted `-journal` files are found but not read.
- E01 images (raw only), and macOS (not tested).

Results depend most on how soon the evidence is captured after the deletion.

## 7. Troubleshooting

| Problem | Cause and fix |
|---|---|
| Step 4 says "WARNING: N file(s) differ", or the report says "Evidence changed" or "CHANGES FOUND" | an app was running. Quit it fully (also from the system tray, including the Ollama app) and run again |
| `Open WebUI not found` | open Docker Desktop, or name the folder with `--live` (section 3.2) |
| `Found 0 record(s)` with the exe | you are using an exe built without `--collect-submodules tracellm`. Download the release build or rebuild (section 10) |
| `No module named tracellm` | run from the repository folder, or run `pip install -e .` |
| An image run finds the wrong or old files | use a new `-o` folder. A reused folder keeps files from the last run |
| Recovered chats are shorter than expected | the rows are marked Partial: a later write overwrote part of them |
| The run on an image is slow | normal for 50 to 60 GB. Check the free space on the output drive |

## 8. Check that it works

These need no evidence and no apps. The first must end with `8 of 8 checks passed` and the others with `selftest ok`:

```powershell
python -m tracellm.selftest
python -m tracellm.recovery.sqlite_deleted --selftest
python -m tracellm.recovery.rebuild --selftest
python -m tracellm.carve --selftest
python -m tracellm.image --selftest
```

They build their own test databases and images and check the code, not any real deletion.

## 9. How it works

`tracellm <evidence>` takes an app data folder, or a raw disk image. For an image it first finds the app
folders inside, extracts them, recovers deleted files and carves Lance fragments from free space. It then
hashes every file, runs each app's parser, hashes again, and writes the report. Recovery happens in three
layers:

1. **Live and hidden data:** chats, documents, chunks and events as the app stores them.
2. **Application and database recovery:** older LanceDB versions (a chunk in an old version but not the
   newest was deleted), deleted SQLite rows from free pages, unused space and older page versions (WAL), and
   document rebuilding from chunks.
3. **Disk images:** NTFS file-table recovery, and carving of Lance files by their own footer.

All evidence is opened read-only (databases are opened from a copy). Every parser returns the same
`Record` (`tracellm/record.py`).

## 10. Build the Windows executable

From the repository folder. It takes a few minutes. The result is about 430 MB, so attach it to a GitHub
Release instead of committing it:

```powershell
pip install pyinstaller
python -c "open('entry.py','w').write('from tracellm.cli import main\nmain()\n')"
python -m PyInstaller --onefile --name tracellm --paths . --collect-submodules tracellm --collect-all lance --collect-all pytsk3 --collect-all pyarrow entry.py
```

The file appears at `dist\tracellm.exe`. Delete `entry.py` and `tracellm.spec` afterwards.
`--collect-submodules tracellm` is required: the parsers are loaded by name at run time.
Tested on 29 Nov 2026: the release exe gives the same records as the Python tool on six test-case folders.
An earlier build gave the same records as the Python tool on a Windows disk image.
