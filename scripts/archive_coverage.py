"""Read-only aggregate audit of retained exports against stored messages."""
import argparse
import json
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory() as folder:
        os.environ["SEED_REFLECTIONS_DATA_DIR"] = folder
        import archive_store
else:
    import archive_store


def audit(db, phrase=""):
    stats = Counter()
    platforms = {}
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for prefix in ("", "tenant_"):
        if prefix + "conversations" not in names:
            continue
        scope = "workspace_id" if prefix else "'local'"
        for ws, cid, sid, platform, data in db.execute(
                f"SELECT {scope},id,source_id,platform,raw_json FROM {prefix}conversations"):
            key = platform if platform in {
                "chatgpt", "claude", "codex", "gemini", "claude_code", "google_ai_studio",
                "antigravity", "antigravity_docs", "generic"} else "other"
            counts = platforms.setdefault(key, Counter())
            counts["threads"] += 1
            where = "conversation_id=?" + (" AND workspace_id=?" if prefix else "")
            args = (cid, ws) if prefix else (cid,)
            rows = db.execute(f"SELECT source_id,role,content FROM {prefix}messages "
                              f"WHERE {where} ORDER BY ordinal", args)
            stored = [tuple(row) for row in rows]
            stats["messages"] += len(stored)
            if phrase:
                hits = [1 for _, _, text in stored if text and phrase.casefold() in text.casefold()]
                if hits:
                    counts["phrase_threads"] += 1
                    stats["phrase_messages"] += len(hits)
                if all(any(term in (text or "").casefold() for _, _, text in stored)
                       for term in phrase.casefold().split()):
                    counts["all_words_threads"] += 1
            try:
                raw = json.loads(data)
                if not isinstance(raw, dict):
                    counts["unknown_shape"] += 1
                    continue
                if isinstance(raw.get("mapping"), dict):
                    counts["tree"] += 1
                    continue
                parsed = archive_store._messages(raw, sid)
            except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
                counts["parse_error"] += 1
                continue
            expected = [(m["source_id"], m["role"], m["content"]) for m in parsed]
            if not expected:
                counts["no_readable_turns"] += 1
                if stored:
                    counts["unparsed_stored_rows"] += len(stored)
                if raw.get("chat_messages") == []:
                    counts["empty_chat_messages"] += 1
            elif expected == stored:
                counts["ordered_match"] += 1
                links = Counter(m["parent_source_id"] for m in parsed if m.get("parent_source_id"))
                if any(n > 1 for n in links.values()):
                    counts["shared_parent"] += 1
                if links:
                    counts["has_parent_links"] += 1
            elif Counter(expected) == Counter(stored):
                counts["different_order"] += 1
            else:
                counts["different_messages"] += 1
                if [r[1:] for r in expected] == [r[1:] for r in stored]:
                    counts["ids_only"] += 1
                elif [r[2] for r in expected] == [r[2] for r in stored]:
                    counts["same_text"] += 1
                elif len(expected) != len(stored):
                    counts["different_length"] += 1
                else:
                    counts["changed_text"] += 1
    if "work_package_attachments" in names:
        for status, n in db.execute("SELECT status,count(*) FROM work_package_attachments GROUP BY status"):
            stats[status if status in {"reference_only_missing", "recovered_bytes", "inline_text_recovered", "failed"} else "other_records"] += n
        stats["blob_locators"] = db.execute(
            "SELECT count(*) FROM work_package_attachments WHERE length(blob_path)>0").fetchone()[0]
    return {"totals": stats, "platforms": platforms}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--phrase", default="")
    args = parser.parse_args()
    with closing(sqlite3.connect(args.source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        print(json.dumps(audit(db, args.phrase)))
