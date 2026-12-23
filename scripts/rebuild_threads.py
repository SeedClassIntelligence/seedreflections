"""Rehearse additive thread reconstruction in an isolated SQLite backup.

Never opens the input for writing. No user content, paths or IDs in reports.
"""
import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import time
import uuid
from collections import Counter
from contextlib import closing
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The legacy module initializes its database at import. Never point it at the source.
if __name__ == "__main__":
    import os
    with tempfile.TemporaryDirectory() as sandbox:
        os.environ["SEED_REFLECTIONS_DATA_DIR"] = sandbox
        import archive_store
else:
    import archive_store
import thread_paths


def tables(db):
    return {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def fingerprint(db):
    """Stream all original tables, including opaque application state and original messages."""
    result = {}
    # Version counters change with the derived paths. Verify them separately.
    for name in sorted(tables(db) - {"thread_paths", "evidence_versions"}):
        digest = hashlib.sha256()
        n = 0
        quoted = '"' + name.replace('"', '""') + '"'
        for row in db.execute(f"SELECT * FROM {quoted}"):
            for value in row:
                data = value if isinstance(value, bytes) else str(value).encode("utf8")
                digest.update(type(value).__name__.encode() + len(data).to_bytes(8, "big"))
                digest.update(data)
            n += 1
        result[name] = (n, digest.hexdigest())
    return result


def recover(db):
    """Add derived rows only. Caller owns transaction, backup and cutover."""
    stats = Counter()
    thread_paths.initialize(db)
    for prefix in ("", "tenant_"):
        if prefix + "conversations" not in tables(db):
            continue
        workspace = "workspace_id" if prefix else "'local'"
        for row in db.execute(f"SELECT {workspace},id,source_id,raw_json FROM {prefix}conversations"):
            ws, cid, source_id, data = row
            stats["threads"] += 1
            if db.execute("SELECT 1 FROM thread_paths WHERE workspace_id=? AND conversation_id=?",
                          (ws, cid)).fetchone():
                stats["previously_indexed"] += 1
                continue
            try:
                raw = json.loads(data)
                tree = thread_paths.tree_source(raw) if isinstance(raw, dict) else {}
                if not isinstance(raw, dict):
                    stats["malformed"] += 1
                    continue
                messages = archive_store._messages(raw, source_id)
            except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
                stats["malformed"] += 1
                continue
            where = "conversation_id=?" + (" AND workspace_id=?" if prefix else "")
            args = (cid, ws) if prefix else (cid,)
            original = list(db.execute(f"SELECT source_id,ordinal,role,content FROM {prefix}messages WHERE {where}", args))
            if not isinstance(tree.get("mapping"), dict):
                expected = [(m["source_id"], m["role"], m["content"]) for m in messages]
                rows = [(key, role, content) for key, _, role, content in sorted(original, key=lambda x: x[1])]
                if expected == rows:
                    stats["flat_verified" if rows else "empty"] += 1
                elif (len(rows) == len(expected) == 1 and rows[0][:2] == expected[0][:2]
                      and rows[0][0] and isinstance(raw.get("messages"), list)):
                    # A single normalized turn may have been enriched independently.
                    # Keep the existing ID and its reviews on the stored version only.
                    ordinal = original[0][1]
                    alternate = dict(messages[0], ordinal=ordinal + 1, conversation_id=cid,
                                     id="raw-" + hashlib.sha256(data.encode()).hexdigest())
                    graph = dict(parents={"stored": None, "export": None}, tips=["stored", "export"],
                                 current="stored", ordinals={"stored": ordinal, "export": ordinal+1},
                                 bad=False, versions=True, supplemental=[alternate])
                    db.execute("INSERT INTO thread_paths VALUES(?,?,?)", (ws, cid, json.dumps(graph)))
                    for key, version in (("stored", rows), ("export", expected)):
                        page = thread_paths.page(db, ws, cid, {}, 0, 1, None, key, hosted=bool(prefix))
                        if page["messages"][0]["content"] != version[0][2]:
                            raise RuntimeError("Version round trip failed")
                    stats["paired_versions"] += 1
                else:
                    stats["conflicts"] += 1
                continue
            by_id = {m[0]: m for m in original}
            extracted = {m["source_id"]: m for m in messages}
            if (len(by_id) != len(original) or len(extracted) != len(messages)
                    or len({m[1] for m in original}) != len(original)
                    or any(key not in extracted or extracted[key]["role"] != role or
                           extracted[key]["content"] != content for key, _, role, content in original)):
                stats["conflicts"] += 1
                continue
            next_ord = max((m[1] for m in original), default=-1) + 1
            supplemental = []
            for msg in messages:
                key = msg["source_id"]
                if key in by_id:
                    msg["ordinal"] = by_id[key][1]
                else:
                    msg["ordinal"] = next_ord
                    next_ord += 1
                    supplemental.append(dict(msg, id="recovered-" + uuid.uuid4().hex, conversation_id=cid))
            thread_paths.record(db, ws, cid, raw, messages)
            saved = db.execute("SELECT graph FROM thread_paths WHERE workspace_id=? AND conversation_id=?",
                               (ws, cid)).fetchone()
            if not saved:
                stats["no_parent_links"] += 1
                continue
            graph = json.loads(saved[0])
            if graph["bad"] or len(graph["ordinals"]) != len(messages):
                db.execute("DELETE FROM thread_paths WHERE workspace_id=? AND conversation_id=?", (ws, cid))
                stats["invalid_graph"] += 1
                continue
            if supplemental:
                graph["supplemental"] = supplemental
                db.execute("UPDATE thread_paths SET graph=? WHERE workspace_id=? AND conversation_id=?",
                           (json.dumps(graph), ws, cid))
            stats["reconstructed"] += 1
            stats["supplemental_turns"] += len(supplemental)
            stats["branched"] += int(len(graph["tips"]) > 1)
            stats["unresolved_active"] += int(not graph["current"])
            projection = thread_paths.project(db, ws, cid)
            if projection[1] is not None:
                expected = []
                node = graph["current"]
                while node:
                    message = tree["mapping"][node].get("message")
                    if message:
                        key = str(message.get("id") or node)
                        if key in extracted:
                            expected.append(key)
                    node = tree["mapping"][node].get("parent")
                target = list(reversed(expected))
                actual = []
                for offset in range(0, max(1, len(target)), 250):
                    page = thread_paths.page(db, ws, cid, {}, offset, 250, None, None, hosted=bool(prefix))
                    actual.extend(item["source_id"] for item in page["messages"])
                if actual != target:
                    raise RuntimeError("Active path did not reproduce original IDs")
                stats["verified_active"] += 1
    return stats


def _versions(db):
    if 'evidence_versions' not in tables(db):
        return {}
    return {(ws,cid):v for ws,cid,v in db.execute(
        'SELECT workspace_id,conversation_id,version FROM evidence_versions')}


def rehearse(path, destination):
    start = time.monotonic()
    if shutil.disk_usage(destination.parent).free < path.stat().st_size * 2 + 256 * 1024**2:
        raise RuntimeError("Insufficient free space for a safe rehearsal")
    with destination.open("xb"):
        pass
    with closing(sqlite3.connect(destination)) as db:
        db.row_factory = sqlite3.Row
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            source.backup(db, pages=1024)
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Input copy failed integrity check")
        before = fingerprint(db)
        versions = _versions(db)
        db.execute("BEGIN IMMEDIATE")
        stats = recover(db)
        after = _versions(db)
        if any(after.get(key,0)<v for key,v in versions.items()):
            raise RuntimeError("Evidence version regressed during reconstruction")
        if before != fingerprint(db):
            raise RuntimeError("Original table content changed")
        db.commit()
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Rebuilt copy failed integrity check")
        return dict(stats=stats, unchanged_tables=len(before), integrity="ok",
                    original_messages=sum(before.get(t, (0,))[0] for t in ("messages","tenant_messages")),
                    seconds=round(time.monotonic()-start, 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--retain-copy", type=Path, help="New private file, never overwrite a database")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sr-rehearsal-") as folder:
        print(json.dumps(rehearse(args.source, args.retain_copy or Path(folder) / "copy.db")))
