"""Run on an isolated SQLite copy. Verify all literal hits through the Library page reader."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace


def check(path, phrase):
    import archive_store
    import tenant_archive_store
    from scia_api import archive_bridge
    source = path.resolve().as_uri() + "?mode=ro"

    def connect():
        db = sqlite3.connect(source, uri=True)
        db.row_factory = sqlite3.Row
        return closing(db)

    # Supply an empty primary for the legacy-only database under test.
    runtime = SimpleNamespace(repo=SimpleNamespace(db=SimpleNamespace(
        connect=lambda: closing(sqlite3.connect(":memory:")),
    )), legacy_data_bridge=True)
    count = verified = 0
    from unittest.mock import patch
    with connect() as db, patch.object(archive_store, "_connect", connect), \
            patch.object(tenant_archive_store, "_connect", connect):
        workspaces = []
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "tenant_conversations" in tables:
            workspaces.extend(r[0] for r in db.execute("SELECT DISTINCT workspace_id FROM tenant_conversations"))
        if "conversations" in tables:
            workspaces.append("local")
        import thread_paths
        for ws in workspaces:
            rows, total = archive_bridge.list_conversations(runtime, ws, query='"' + phrase + '"', limit=10**9)
            count += total
            if total != len(rows):
                raise RuntimeError("Incomplete search")
            correlation = archive_bridge.correlate_concept_across_archive(runtime, ws, phrase)
            if correlation["total_matching_threads"] != total:
                raise RuntimeError("Assistant and Library disagree")
            for row in rows:
                mid, cid = row["match_message_id"], row["id"]
                page = thread_paths.page(db, ws, cid, {}, 0, 60, mid, None, hosted=ws != "local") if "thread_paths" in tables else None
                if page:
                    matches = [m["content"] for m in page["messages"] if m["id"] == mid]
                elif ws == "local":
                    matches = [r[0] for r in db.execute("SELECT content FROM messages WHERE conversation_id=? AND id=?", (cid,mid))]
                else:
                    matches = [r[0] for r in db.execute("SELECT content FROM tenant_messages WHERE workspace_id=? AND conversation_id=? AND id=?", (ws,cid,mid))]
                if len(matches) != 1 or row["snippet"] not in matches[0]:
                    raise RuntimeError("Citation mismatch")
                verified += 1
    return {"matching_threads": count, "verified_citations": verified}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("phrase")
    args = parser.parse_args()
    if not args.phrase.strip():
        parser.error("Provide a phrase")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory() as root:
        os.environ["SEED_REFLECTIONS_DATA_DIR"] = root
        print(check(args.source, args.phrase.strip()))
