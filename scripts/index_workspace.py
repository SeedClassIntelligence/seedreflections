"""Warm one hosted workspace's semantic cache. Read-only sources, aggregate logs."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from time import monotonic
from types import SimpleNamespace


def build(data, cache_root, workspace, query, expected=None):
    from scia_api import knowledge

    def connect(name):
        uri = (data / name).resolve().as_uri() + "?mode=ro"
        return closing(sqlite3.connect(uri, uri=True, timeout=30))

    with connect("archive.db") as archive:
        if not workspace:
            # Never infer membership in a multi-tenant archive from its size.
            scopes = archive.execute("SELECT DISTINCT workspace_id FROM tenant_conversations LIMIT 2").fetchall()
            if len(scopes) != 1 or expected is None:
                raise ValueError("Select a workspace or supply the expected size of a single hosted archive")
            workspace = scopes[0][0]
        ids = {r[0] for r in archive.execute(
            "SELECT id FROM tenant_conversations WHERE workspace_id=?", (workspace,))}
        if not ids or (expected is not None and len(ids) != expected):
            raise ValueError("Hosted conversation count changed. Verify the selected workspace.")
    with connect("unified.db") as db:
        ids.update(row[0] for row in db.execute(
            "SELECT id FROM conversations WHERE workspace_id=?", (workspace,)))

    def progress(n):
        if n % 10000 == 0:
            print(json.dumps({"messages_read": n}), flush=True)

    db = SimpleNamespace(db_path=cache_root / "unified.db", connect=lambda: connect("unified.db"))
    runtime = SimpleNamespace(repo=SimpleNamespace(db=db), legacy_data_bridge=True,
                              tenant_archive_connect=lambda: connect("archive.db"))
    start = monotonic()
    # Explicit scope also disables pruning, including during a concurrent import.
    result = knowledge.scan(runtime, workspace, query, allowed=ids, progress=progress, semantic=True)
    report = dict(seconds=round(monotonic() - start, 2), threads=len(ids),
                  scanned=result["scanned"], matches=len(result["events"]),
                  suggestions=len(result["candidates"]), **result["index"])
    if not report["chunks"] or report["cache_full"]:
        raise RuntimeError("Index incomplete. Check eligible messages and cache capacity.")
    return report


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("/data"))
    parser.add_argument("--cache-root", type=Path)
    parser.add_argument("--workspace")
    parser.add_argument("--expected", type=int)
    parser.add_argument("--query", default="recover deleted documents from backups")
    args = parser.parse_args()
    print(json.dumps(build(args.data, args.cache_root or args.data,
                           args.workspace, args.query, args.expected)), flush=True)
