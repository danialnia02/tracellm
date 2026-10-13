# TraceLLM

See [CONTEXT.md](CONTEXT.md) for full project context, findings and open questions.

Forensic tool that recovers chats and uploaded document text from local LLM apps,
including data the user deleted or cleared.

**Targets:** AnythingLLM (LanceDB), Open WebUI (ChromaDB), Ollama.

## Test environment

| Component | Version |
|---|---|
| AnythingLLM | v1.16.1 (Docker image `mintplexlabs/anythingllm:1.16.1`) |
| Chat model | Any; use whatever model you like. Write down which one you used for each test folder. |

Everyone tests on AnythingLLM v1.16.1 so our results match.
The chat model does not affect where or how data is stored.

Run it (PowerShell, from the folder where you want the data stored):

```powershell
docker run -d --name anythingllm -p 3001:3001 -v "${PWD}\anythingllm:/app/server/storage" -e STORAGE_DIR=/app/server/storage mintplexlabs/anythingllm:1.16.1
```

Then open http://localhost:3001. The app's data appears in the `anythingllm` folder.

## Confirmed so far (AnythingLLM v1.16.1)

| User action | What TraceLLM can still recover |
|---|---|
| Delete document | All chunk text from old LanceDB versions + time of deletion |
| `/reset` chat | Full chats (`workspace_chats.include = 0`, only hidden) |
| Both | All of the above |

## Who owns what

| Person | Area | Files |
|---|---|---|
| Danial | App detection (Win/Linux/macOS), hashing, Ollama, HTML/CSV report, integration | `cli.py`, `parsers/ollama.py` |
| Yu Heng | AnythingLLM: chats, documents, LanceDB version recovery | `parsers/anythingllm.py` |
| Naqib | Open WebUI: chats, files, live ChromaDB chunks | `parsers/openwebui.py` |
| Emily | Deleted SQLite rows, rebuilding documents from chunks | `recovery/` |

## How the pieces connect

`tracellm <evidence folder>` finds each app's data folder, hashes every file,
calls each parser's `parse(folder)`, hashes again, then writes the report.

Every parser returns a list of `Record` (see `tracellm/record.py`).
**Don't change `Record` without telling the team.**

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate        # Linux/macOS: source .venv/bin/activate
pip install -e .
```

Run your own parser on a data folder while developing:

```bash
python -m tracellm.parsers.anythingllm path/to/anythingllm/storage
```

## Rules

- Work on your own branch, merge into `main` via pull request.
- Never commit real evidence, school documents or anything "SIT Restricted".
  Test data = our own made-up documents only.
- Record the exact app version used for every test folder.
