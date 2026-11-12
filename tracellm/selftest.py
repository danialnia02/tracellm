"""Run every module's self-check in one go:  python -m tracellm.selftest

Each check builds its own small test data in a temporary folder, so this needs no evidence and
changes nothing. It is the quick way to see that an install (or a change) still works.
"""
import subprocess
import sys

CHECKS = [
    ("tracellm.sqlite_ro", "evidence databases are opened without changing the evidence folder"),
    ("tracellm.recovery.sqlite_deleted", "deleted SQLite rows are recovered"),
    ("tracellm.recovery.rebuild", "documents are rebuilt from chunks"),
    ("tracellm.parsers.anythingllm", "AnythingLLM: deleted chunks from LanceDB version history"),
    ("tracellm.parsers.openwebui", "Open WebUI: chats, knowledge bases, live and deleted chunks"),
    ("tracellm.parsers.ollama", "Ollama: terminal history, app chats, models, server log"),
    ("tracellm.image", "disk image: app folders are recognised"),
    ("tracellm.carve", "disk image: Lance fragments are carved"),
]


def main():
    failed = 0
    for module, what in CHECKS:
        run = subprocess.run([sys.executable, "-m", module, "--selftest"], capture_output=True, text=True)
        ok = run.returncode == 0
        failed += not ok
        print(f"  {'PASS' if ok else 'FAIL'}  {what}  ({module})")
        if not ok:
            print("        " + (run.stderr or run.stdout).strip().replace("\n", "\n        "))
    print(f"\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
