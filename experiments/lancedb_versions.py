"""Find document chunks deleted from a LanceDB table by diffing its versions.

LanceDB keeps every version on disk until a cleanup runs, so rows present in version N and
missing from N+1 were deleted at N+1's timestamp - with their text still readable.

Proven 25 Sep 2026 on AnythingLLM: after deleting a document from a workspace, all 8 chunks
were still readable from earlier versions.

    python lancedb_versions.py <table dir>      e.g. .../lancedb/my-workspace.lance
    python lancedb_versions.py <fragment.lance> --fragment    (carved file, no manifest)
"""
import sys

import lance


def diff_versions(table_dir):
    ds = lance.dataset(table_dir)
    previous, out = None, []
    for info in ds.versions():
        v = info["version"]
        rows = lance.dataset(table_dir, version=v).to_table().to_pylist()
        by_id = {r.get("id"): r for r in rows}
        print(f"version {v}  {info.get('timestamp')}  rows {len(rows)}")
        if previous is not None:
            for rid in previous.keys() - by_id.keys():
                out.append((v, info.get("timestamp"), previous[rid]))
        previous = by_id
    return out


def read_fragment(path):
    """Read a lone .lance data file - e.g. one carved out of unallocated space.

    lance.dataset() refuses these (no manifest); the low-level file reader does not.
    """
    from lance.file import LanceFileReader
    return LanceFileReader(path).read_all().to_table().to_pylist()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if "--fragment" in sys.argv:
        rows = read_fragment(sys.argv[1])
        print(f"{len(rows)} rows in fragment")
    else:
        rows = [r for _, _, r in diff_versions(sys.argv[1])]
        print(f"\n{len(rows)} deleted chunk(s) recovered")
    for r in rows:
        print(f"  {r.get('title')}: {str(r.get('text'))[:100]!r}")
