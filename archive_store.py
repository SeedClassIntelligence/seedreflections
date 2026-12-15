"""Persistent archive normalization for Seed Reflections.

This module owns imported conversation records and their source messages.  It is
deliberately independent of the presentation layer so local, hosted, and
enterprise runtimes can use the same archive contract.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import os
import sqlite3
import uuid
import shutil
import itertools
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import thread_paths


ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("SEED_REFLECTIONS_DATA_DIR", ROOT / "data")) / "archive.db"


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@contextmanager
def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
        db.commit()
    finally:
        db.close()


def initialize():
    with _connect() as db:
        thread_paths.initialize(db)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS imports(
          id TEXT PRIMARY KEY, filename TEXT NOT NULL, platform TEXT NOT NULL,
          sha256 TEXT NOT NULL, conversation_count INTEGER NOT NULL,
          message_count INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS conversations(
          id TEXT PRIMARY KEY, import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
          source_id TEXT, platform TEXT NOT NULL, title TEXT NOT NULL,
          snippet TEXT NOT NULL, created_at TEXT, updated_at TEXT,
          message_count INTEGER NOT NULL, raw_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS archive_conversations_recent
          ON conversations(COALESCE(updated_at, created_at), title);
        CREATE TABLE IF NOT EXISTS messages(
          id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          source_id TEXT, parent_source_id TEXT, ordinal INTEGER NOT NULL,
          role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT
        );
        CREATE INDEX IF NOT EXISTS archive_messages_conversation
          ON messages(conversation_id, ordinal);
        CREATE VIRTUAL TABLE IF NOT EXISTS archive_search USING fts5(
          conversation_id UNINDEXED, title, content
        );
        CREATE TABLE IF NOT EXISTS source_files(
          id TEXT PRIMARY KEY, import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
          filename TEXT NOT NULL, media_type TEXT NOT NULL, sha256 TEXT NOT NULL,
          byte_count INTEGER NOT NULL, content BLOB NOT NULL, coverage_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS import_jobs(
          id TEXT PRIMARY KEY, filename TEXT NOT NULL, status TEXT NOT NULL,
          stage TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
          error TEXT, result_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS idea_candidates(
          id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
          message_id TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
          kind TEXT NOT NULL, title TEXT NOT NULL, interpretation TEXT NOT NULL,
          excerpt TEXT NOT NULL, confidence REAL NOT NULL, rationale TEXT NOT NULL,
          extraction_method TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
          reviewed_at TEXT, created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS candidate_review_queue ON idea_candidates(status,created_at);
        CREATE TABLE IF NOT EXISTS conversation_analysis(
          conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
          method TEXT NOT NULL, status TEXT NOT NULL, candidate_count INTEGER NOT NULL DEFAULT 0,
          analyzed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS analysis_jobs(
          id TEXT PRIMARY KEY, status TEXT NOT NULL, total INTEGER NOT NULL DEFAULT 0,
          processed INTEGER NOT NULL DEFAULT 0, candidates_created INTEGER NOT NULL DEFAULT 0,
          existing_candidates INTEGER NOT NULL DEFAULT 0, abstained INTEGER NOT NULL DEFAULT 0,
          error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS candidate_links(
          id TEXT PRIMARY KEY,
          left_candidate_id TEXT NOT NULL REFERENCES idea_candidates(id) ON DELETE CASCADE,
          right_candidate_id TEXT NOT NULL REFERENCES idea_candidates(id) ON DELETE CASCADE,
          relation_type TEXT NOT NULL, shared_terms_json TEXT NOT NULL, score REAL NOT NULL,
          rationale TEXT NOT NULL, method TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
          reviewed_at TEXT, created_at TEXT NOT NULL,
          UNIQUE(left_candidate_id,right_candidate_id)
        );
        CREATE INDEX IF NOT EXISTS candidate_link_review_queue ON candidate_links(status,score DESC);
        CREATE TABLE IF NOT EXISTS bulk_review_batches(
          id TEXT PRIMARY KEY, action TEXT NOT NULL, scope TEXT NOT NULL,
          items_json TEXT NOT NULL, created_at TEXT NOT NULL, undone_at TEXT
        );
        """)
        columns = {row[1] for row in db.execute("PRAGMA table_info(source_files)")}
        if "source_path" not in columns:
            db.execute("ALTER TABLE source_files ADD COLUMN source_path TEXT")
    _migrate_existing_archive_once()


def _migrate_existing_archive_once():
    """Carry forward conversations normalized by the earlier runtime."""
    if DB_PATH.resolve() != (ROOT / "data" / "archive.db").resolve():
        return
    previous = ROOT / "data" / "seed_reflections.db"
    if not previous.exists() or previous.resolve() == DB_PATH.resolve():
        return
    with _connect() as target:
        if target.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]:
            return
        source = sqlite3.connect(previous)
        source.row_factory = sqlite3.Row
        try:
            rows = source.execute("SELECT * FROM conversations ORDER BY COALESCE(updated_at,created_at)").fetchall()
            if not rows:
                return
            import_id = "existing-archive-migration"
            all_messages = 0
            target.execute("INSERT OR IGNORE INTO imports VALUES(?,?,?,?,?,?,?)", (
                import_id, "Existing Seed Reflections Archive", "mixed", "legacy-normalized",
                len(rows), 0, _now(),
            ))
            for conversation in rows:
                messages = source.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY ordinal", (conversation["id"],)).fetchall()
                raw = {"id": conversation["source_id"], "title": conversation["title"], "messages": [
                    {"id": m["source_id"], "role": m["role"], "content": m["content"], "created_at": m["created_at"]}
                    for m in messages
                ]}
                first_user = next((m["content"] for m in messages if m["role"].lower() in {"user", "human", "customer"}), "")
                target.execute("INSERT OR IGNORE INTO conversations VALUES(?,?,?,?,?,?,?,?,?,?)", (
                    conversation["id"], import_id, conversation["source_id"], conversation["platform"],
                    conversation["title"], " ".join(first_user.split())[:240], conversation["created_at"],
                    conversation["updated_at"], len(messages), json.dumps(raw, ensure_ascii=False),
                ))
                for message in messages:
                    target.execute("INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?,?,?)", (
                        message["id"], conversation["id"], message["source_id"], message["parent_source_id"],
                        message["ordinal"], message["role"], message["content"], message["created_at"],
                    ))
                    target.execute("INSERT INTO archive_search VALUES(?,?,?)", (conversation["id"], conversation["title"], message["content"]))
                all_messages += len(messages)
            target.execute("UPDATE imports SET message_count=? WHERE id=?", (all_messages, import_id))
        finally:
            source.close()


def _text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (_text(item) for item in value)))
    if isinstance(value, dict):
        return _text(value.get("parts") or value.get("text") or value.get("content") or value.get("value"))
    return str(value)


def _message_text(message):
    """Keep Claude file references and exported attachment text with their message."""
    body = _text(message.get("text") or message.get("content")).strip()
    sections = [body] if body else []
    attached_names = set()
    for attachment in message.get("attachments") or []:
        if not isinstance(attachment, dict):
            continue
        name = str(attachment.get("file_name") or "unnamed file").strip().replace("\n", " ")
        attached_names.add(name)
        extracted = _text(attachment.get("extracted_content")).strip()
        sections.append(f"[Attached file: {name}]" + (f"\n{extracted}" if extracted else ""))
    for file in message.get("files") or []:
        if not isinstance(file, dict):
            continue
        name = str(file.get("file_name") or "unnamed file").strip().replace("\n", " ")
        if name not in attached_names:
            sections.append(f"[File: {name}]")
    return "\n\n".join(sections)


def _timestamp(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, timezone.utc).isoformat()
        except (ValueError, OSError, OverflowError):
            return None
    return str(value)


def _platform(data, filename):
    sample = next((item for item in data if isinstance(item, dict)), {})
    explicit = sample.get("platform") or sample.get("provider") or sample.get("source_platform")
    if explicit:
        return re.sub(r"[^a-z0-9_-]+", "_", str(explicit).strip().lower()).strip("_") or "unknown"
    if "mapping" in sample:
        return "chatgpt"
    if "chat_messages" in sample:
        return "claude"
    if "chunkedPrompt" in sample or "modelResponse" in sample or "safeHtmlItem" in sample or str(sample.get("header", "")).lower().startswith("gemini"):
        return "gemini"
    if "rollout" in sample or "turns" in sample or sample.get("platform") == "codex":
        return "codex"
    name = filename.lower()
    aliases = {
        "openai":"chatgpt", "chatgpt":"chatgpt", "claude":"claude", "anthropic":"claude",
        "gemini":"gemini", "bard":"gemini", "codex":"codex", "deepseek":"deepseek",
        "perplexity":"perplexity", "grok":"grok", "xai":"grok", "mistral":"mistral",
        "qwen":"qwen", "openrouter":"openrouter", "cursor":"cursor", "copilot":"copilot",
    }
    for provider, normalized in aliases.items():
        if provider in name: return normalized
    return "generic"


def _source_id(raw, index):
    """Use the export's own id; otherwise derive one from the content so separate files never collide."""
    explicit = raw.get("id") or raw.get("uuid") or raw.get("conversation_id")
    if explicit:
        return str(explicit)
    digest = hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]
    return f"conversation-{digest}"


def _gemini_items(raw, source_id):
    """Gemini AI Studio (chunkedPrompt.chunks) and Google Takeout activity entries."""
    prompt = raw.get("chunkedPrompt")
    if isinstance(prompt, dict) and isinstance(prompt.get("chunks"), list):
        return [{"id": f"{source_id}-{i}", "role": "assistant" if str(c.get("role")).lower() == "model" else c.get("role") or "user",
                 "content": c.get("text") or c.get("content")} for i, c in enumerate(prompt["chunks"]) if isinstance(c, dict) and not c.get("isThought")]
    if "safeHtmlItem" in raw or str(raw.get("header", "")).lower().startswith("gemini"):
        title = str(raw.get("title") or "")
        asked = re.sub(r"^(Prompted|Asked|Said)\s+", "", title)
        answer = " ".join(_text([h.get("html") if isinstance(h, dict) else h for h in raw.get("safeHtmlItem") or []]).split())
        answer = re.sub(r"<[^>]+>", " ", answer)
        answer = re.sub(r"\s+", " ", answer).strip()
        items = [{"id": f"{source_id}-prompt", "role": "user", "content": asked, "created_at": raw.get("time")}]
        if answer:
            items.append({"id": f"{source_id}-response", "role": "assistant", "content": answer, "created_at": raw.get("time")})
        return items
    return None


def _messages(raw, source_id):
    result = []
    mapping = raw.get("mapping")
    if isinstance(mapping, dict):
        staged = []
        for node_id, node in mapping.items():
            message = node.get("message") if isinstance(node, dict) else None
            if not isinstance(message, dict):
                continue
            content = _text(message.get("content")).strip()
            meta = message.get("metadata")
            files = meta.get("attachments") if isinstance(meta, dict) else None
            body = message.get("content")
            parts = body.get("parts") if isinstance(body, dict) else None
            media = isinstance(parts, list) and any(isinstance(part, dict) and part.get("asset_pointer") for part in parts)
            if not content and not files and not media:
                continue
            created = message.get("create_time")
            staged.append((created if isinstance(created, (int, float)) else 0, str(node_id), node, message, content))
        staged.sort(key=lambda item: (item[0], item[1]))
        for ordinal, (_, node_id, node, message, content) in enumerate(staged):
            result.append({
                "node_id": node_id,
                "source_id": str(message.get("id") or node_id),
                "parent_source_id": node.get("parent"),
                "ordinal": ordinal,
                "role": str((message.get("author") or {}).get("role") or "unknown"),
                "content": content,
                "created_at": _timestamp(message.get("create_time")),
            })
        return result
    gemini = _gemini_items(raw, source_id)
    items = gemini or raw.get("chat_messages") or raw.get("messages") or raw.get("turns") or raw.get("items") or []
    if not items and (raw.get("chunkedPrompt") is not None or raw.get("modelResponse") is not None):
        items = []
        if raw.get("chunkedPrompt") is not None:
            items.append({"id": f"{source_id}-prompt", "role": "user", "content": raw.get("chunkedPrompt"), "created_at": raw.get("timestamp")})
        if raw.get("modelResponse") is not None:
            items.append({"id": f"{source_id}-response", "role": "assistant", "content": raw.get("modelResponse"), "created_at": raw.get("timestamp")})
    for ordinal, message in enumerate(items if isinstance(items, list) else []):
        if not isinstance(message, dict):
            continue
        content = _message_text(message)
        if not content:
            continue
        result.append({
            "source_id": str(message.get("id") or message.get("uuid") or f"{source_id}-{ordinal}"),
            "parent_source_id": message.get("parent_source_id") or message.get("parent_message_uuid"),
            "ordinal": ordinal,
            "role": str(message.get("role") or message.get("sender") or "unknown"),
            "content": content,
            "created_at": _timestamp(message.get("created_at") or message.get("create_time")),
        })
    return result


def import_json(content, filename="export.json", skip_work_package_index=False):
    initialize()
    raw_bytes = content if isinstance(content, bytes) else str(content).encode("utf-8")
    data = json.loads(raw_bytes.decode("utf-8-sig"))
    if isinstance(data, dict):
        data = data.get("conversations") or data.get("data") or [data]
    if not isinstance(data, list):
        raise ValueError("Expected a conversation array or an object containing conversations")
    platform = _platform(data, filename)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    with _connect() as db:
        existing = db.execute("SELECT * FROM imports WHERE sha256=? ORDER BY created_at DESC LIMIT 1", (digest,)).fetchone()
        if existing:
            rows = db.execute("SELECT * FROM conversations WHERE import_id=? ORDER BY COALESCE(updated_at,created_at) DESC", (existing["id"],)).fetchall()
            conversations = [{"id": row["id"], "source_id": row["source_id"], "title": row["title"],
                              "snippet": row["snippet"], "created_at": row["created_at"] or "—",
                              "depth": row["message_count"], "platform": row["platform"], "import_id": row["import_id"]}
                             for row in rows]
            return {"import_id": existing["id"], "platform": existing["platform"],
                    "message_count": existing["message_count"], "conversations": conversations,
                    "duplicate": True, "duplicate_reason": "The exact source file was already imported."}
    import_id = uuid.uuid4().hex
    normalized = []
    message_total = 0
    added_count = 0
    updated_count = 0
    unchanged_count = 0
    pending_wp = []
    with _connect() as db:
        db.execute("INSERT INTO imports VALUES(?,?,?,?,?,?,?)", (
            import_id, Path(filename).name, platform, digest,
            0, 0, _now(),
        ))
        for index, raw in enumerate(data):
            if not isinstance(raw, dict):
                continue
            source_id = _source_id(raw, index)
            title = str(raw.get("title") or raw.get("name") or raw.get("subject") or f"Conversation {index + 1}")
            messages = _messages(raw, source_id)
            item_platform = _platform([raw], filename) if (raw.get("source_platform") or raw.get("platform") or raw.get("provider")) else platform
            raw_json = json.dumps(raw, ensure_ascii=False, sort_keys=True)
            existing_conversation = db.execute(
                "SELECT * FROM conversations WHERE source_id=? AND platform=? ORDER BY COALESCE(updated_at,created_at) DESC LIMIT 1",
                (source_id, item_platform),
            ).fetchone()
            if existing_conversation and json.dumps(json.loads(existing_conversation["raw_json"]), ensure_ascii=False, sort_keys=True) == raw_json:
                unchanged_count += 1
                normalized.append({"id": existing_conversation["id"], "source_id": source_id,
                                   "title": existing_conversation["title"], "snippet": existing_conversation["snippet"],
                                   "created_at": existing_conversation["created_at"] or "—",
                                   "depth": existing_conversation["message_count"], "platform": item_platform,
                                   "import_id": existing_conversation["import_id"], "change": "unchanged"})
                message_total += existing_conversation["message_count"]
                continue
            conversation_id = existing_conversation["id"] if existing_conversation else uuid.uuid4().hex
            first_user = next((m["content"] for m in messages if m["role"].lower() in {"user", "human", "customer"}), "")
            snippet = " ".join(first_user.split())[:240]
            created_at = _timestamp(raw.get("create_time") or raw.get("created_at"))
            updated_at = _timestamp(raw.get("update_time") or raw.get("updated_at"))
            if existing_conversation:
                db.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))
                db.execute("DELETE FROM archive_search WHERE conversation_id=?", (conversation_id,))
                db.execute("""UPDATE conversations SET import_id=?,title=?,snippet=?,created_at=?,updated_at=?,
                              message_count=?,raw_json=? WHERE id=?""",
                           (import_id, title, snippet, created_at, updated_at, len(messages), raw_json, conversation_id))
                updated_count += 1
                change = "updated"
            else:
                db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?,?,?,?)", (
                    conversation_id, import_id, source_id, item_platform, title, snippet,
                    created_at, updated_at, len(messages), raw_json,
                ))
                added_count += 1
                change = "added"
            for message in messages:
                db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?)", (
                    uuid.uuid4().hex, conversation_id, message["source_id"], message["parent_source_id"],
                    message["ordinal"], message["role"], message["content"], message["created_at"],
                ))
                db.execute("INSERT INTO archive_search VALUES(?,?,?)", (conversation_id, title, message["content"]))
            message_total += len(messages)
            thread_paths.record(db, "local", conversation_id, raw, messages)
            if not skip_work_package_index:
                pending_wp.append((conversation_id, raw, messages))
            normalized.append({"id": conversation_id, "source_id": source_id, "title": title,
                               "snippet": snippet, "created_at": created_at or "—", "depth": len(messages),
                               "platform": platform, "import_id": import_id, "change": change})
        db.execute("UPDATE imports SET conversation_count=?,message_count=? WHERE id=?",
                   (len(normalized), message_total, import_id))
    if pending_wp and not skip_work_package_index:
        try:
            import work_package_store
            work_package_store.initialize()
            with work_package_store._connect() as wp_db:
                for wp_cid, wp_raw, wp_msgs in pending_wp:
                    work_package_store.index_conversation_attachments("local", wp_cid, wp_raw, wp_msgs, source_origin="export_json", db=wp_db)
        except Exception:
            pass
    return {"import_id": import_id, "platform": platform, "message_count": message_total,
            "conversations": normalized, "duplicate": False,
            "reconciliation": {"added": added_count, "updated": updated_count, "unchanged": unchanged_count}}


def iter_json_array(path, chunk_size=1024 * 1024):
    """Incrementally decode a top-level or conversations/data-wrapped array."""
    decoder = json.JSONDecoder()
    with Path(path).open("r", encoding="utf-8-sig") as stream:
        buffer = ""
        started = False
        ended = False
        wrapped = False
        while not ended:
            chunk = stream.read(chunk_size)
            if chunk:
                buffer += chunk
            position = 0
            while True:
                while position < len(buffer) and buffer[position].isspace(): position += 1
                if not started:
                    if position >= len(buffer): break
                    if buffer[position] == "[":
                        started = True; position += 1
                    elif buffer[position] == "{":
                        match = re.search(r'"(?:conversations|data)"\s*:\s*\[', buffer[position:])
                        if not match:
                            if chunk: break
                            raise ValueError("Wrapped JSON export does not contain a conversations or data array")
                        position += match.end(); started = True; wrapped = True
                    else:
                        raise ValueError("JSON export must be an array or contain a conversations/data array")
                while position < len(buffer) and (buffer[position].isspace() or buffer[position] == ","): position += 1
                if position < len(buffer) and buffer[position] == "]":
                    ended = True; position += 1; break
                if position >= len(buffer): break
                try:
                    value, end = decoder.raw_decode(buffer, position)
                except json.JSONDecodeError:
                    break
                yield value
                position = end
            buffer = buffer[position:]
            if not chunk:
                if not ended:
                    raise ValueError("JSON archive ended before the top-level array was complete")
                if buffer.strip() and not wrapped:
                    raise ValueError("Unexpected data follows the JSON conversation array")
                break


def import_json_path(path, filename="export.json", skip_work_package_index=False):
    """Normalize a provider export incrementally from disk."""
    source_path = Path(path)
    digest_builder = hashlib.sha256()
    with source_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest_builder.update(chunk)
    digest = digest_builder.hexdigest()
    initialize()
    with _connect() as db:
        existing = db.execute("SELECT * FROM imports WHERE sha256=? ORDER BY created_at DESC LIMIT 1", (digest,)).fetchone()
        if existing:
            rows = db.execute("SELECT * FROM conversations WHERE import_id=? ORDER BY COALESCE(updated_at,created_at) DESC", (existing["id"],)).fetchall()
            return {"import_id": existing["id"], "platform": existing["platform"], "message_count": existing["message_count"],
                    "conversations": [{"id":r["id"],"source_id":r["source_id"],"title":r["title"],"snippet":r["snippet"],
                    "created_at":r["created_at"] or "—","depth":r["message_count"],"platform":r["platform"],"import_id":r["import_id"]} for r in rows],
                    "duplicate": True, "duplicate_reason": "The exact source file was already imported."}
    iterator = iter_json_array(source_path)
    try:
        first = next(iterator)
    except StopIteration:
        raise ValueError("The JSON archive contains no conversations")
    platform = _platform([first], filename)
    import_id = uuid.uuid4().hex
    normalized=[]; message_total=0; added=updated=unchanged=0; pending_wp=[]
    with _connect() as db:
        db.execute("INSERT INTO imports VALUES(?,?,?,?,?,?,?)", (import_id, Path(filename).name, platform, digest, 0, 0, _now()))
        for index, raw in enumerate(itertools.chain([first], iterator)):
            if not isinstance(raw, dict): continue
            source_id=_source_id(raw, index)
            item_platform = _platform([raw], filename) if (raw.get("source_platform") or raw.get("platform") or raw.get("provider")) else platform
            title=str(raw.get("title") or raw.get("name") or raw.get("subject") or f"Conversation {index+1}")
            messages=_messages(raw, source_id); raw_json=json.dumps(raw,ensure_ascii=False,sort_keys=True)
            prior=db.execute("SELECT * FROM conversations WHERE source_id=? AND platform=? ORDER BY COALESCE(updated_at,created_at) DESC LIMIT 1",(source_id,item_platform)).fetchone()
            if prior and json.dumps(json.loads(prior["raw_json"]),ensure_ascii=False,sort_keys=True)==raw_json:
                unchanged+=1; message_total+=prior["message_count"]
                normalized.append({"id":prior["id"],"source_id":source_id,"title":prior["title"],"snippet":prior["snippet"],"created_at":prior["created_at"] or "—","depth":prior["message_count"],"platform":item_platform,"import_id":prior["import_id"],"change":"unchanged"}); continue
            conversation_id=prior["id"] if prior else uuid.uuid4().hex
            snippet=" ".join(next((m["content"] for m in messages if m["role"].lower() in {"user","human","customer"}),"").split())[:240]
            created_at=_timestamp(raw.get("create_time") or raw.get("created_at")); updated_at=_timestamp(raw.get("update_time") or raw.get("updated_at"))
            if prior:
                db.execute("DELETE FROM messages WHERE conversation_id=?",(conversation_id,)); db.execute("DELETE FROM archive_search WHERE conversation_id=?",(conversation_id,))
                db.execute("UPDATE conversations SET import_id=?,title=?,snippet=?,created_at=?,updated_at=?,message_count=?,raw_json=? WHERE id=?",(import_id,title,snippet,created_at,updated_at,len(messages),raw_json,conversation_id)); updated+=1; change="updated"
            else:
                db.execute("INSERT INTO conversations VALUES(?,?,?,?,?,?,?,?,?,?)",(conversation_id,import_id,source_id,item_platform,title,snippet,created_at,updated_at,len(messages),raw_json)); added+=1; change="added"
            for message in messages:
                message_id=uuid.uuid4().hex; db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?)",(message_id,conversation_id,message["source_id"],message["parent_source_id"],message["ordinal"],message["role"],message["content"],message["created_at"]))
                db.execute("INSERT INTO archive_search VALUES(?,?,?)",(conversation_id,title,message["content"]))
            thread_paths.record(db, "local", conversation_id, raw, messages)
            message_total += len(messages)
            if not skip_work_package_index:
                pending_wp.append((conversation_id, raw, messages))
            normalized.append({"id":conversation_id,"source_id":source_id,"title":title,"snippet":snippet,"created_at":created_at or "—","depth":len(messages),"platform":item_platform,"import_id":import_id,"change":change})
        db.execute("UPDATE imports SET conversation_count=?,message_count=? WHERE id=?",(len(normalized),message_total,import_id))
    if pending_wp and not skip_work_package_index:
        try:
            import work_package_store
            work_package_store.initialize()
            with work_package_store._connect() as wp_db:
                for wp_cid, wp_raw, wp_msgs in pending_wp:
                    work_package_store.index_conversation_attachments("local", wp_cid, wp_raw, wp_msgs, source_origin="export_json", db=wp_db)
        except Exception:
            pass
    return {"import_id":import_id,"platform":platform,"message_count":message_total,"conversations":normalized,"duplicate":False,"reconciliation":{"added":added,"updated":updated,"unchanged":unchanged}}


_ROLE_MAP = {
    "user": "user",
    "human": "user",
    "you": "user",
    "assistant": "assistant",
    "chatgpt": "assistant",
    "claude": "assistant",
    "gemini": "assistant",
    "deepseek": "assistant",
    "perplexity": "assistant",
    "grok": "assistant",
    "system": "system",
}


def _chunk_long_message(role, text, max_chunk_chars=6000):
    """Split an overlong message on [Page N] or paragraph boundaries so nothing is truncated."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return []
    if max_chunk_chars <= 0 or len(cleaned) <= max_chunk_chars:
        return [{"role": role, "content": cleaned}]
    # Prefer splitting at [Page N] markers when present (e.g. multi-page PDFs), then double-newlines.
    if "[Page " in cleaned:
        blocks = re.split(r"(?=\[Page \d+\])", cleaned)
    else:
        blocks = re.split(r"\n{2,}", cleaned)
    chunks = []
    buf = []
    buf_len = 0
    for block in blocks:
        part = block.strip()
        if not part:
            continue
        if len(part) > max_chunk_chars:
            if buf:
                chunks.append({"role": role, "content": "\n\n".join(buf)})
                buf, buf_len = [], 0
            for pos in range(0, len(part), max_chunk_chars):
                piece = part[pos : pos + max_chunk_chars].strip()
                if piece:
                    chunks.append({"role": role, "content": piece})
            continue
        if buf and buf_len + len(part) + 2 > max_chunk_chars:
            chunks.append({"role": role, "content": "\n\n".join(buf)})
            buf, buf_len = [part], len(part)
        else:
            buf.append(part)
            buf_len += len(part) + (2 if buf_len else 0)
    if buf:
        chunks.append({"role": role, "content": "\n\n".join(buf)})
    return chunks


def split_text_into_messages(text, max_chunk_chars=6000):
    """Parse pasted text, Markdown transcripts, or multi-page PDFs into structured, readable message chunks."""
    content = str(text or "").strip()
    if not content:
        return []
    raw_messages = []
    current_role = "user"
    buffer = []
    in_fence = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            buffer.append(line)
            continue
        mapped = None
        remainder = ""
        if not in_fence:
            # 1) Markdown heading speakers from SeedReflections Capture (.md): "## You", "## ChatGPT", "## Assistant"
            heading_match = re.match(r"^#{1,3}\s+([A-Za-z][A-Za-z0-9 _-]{0,24})\s*$", stripped)
            if heading_match:
                mapped = _ROLE_MAP.get(heading_match.group(1).strip().lower())
            # 2) Colon-delimited labels: "You: ...", "ChatGPT: ...", "User: ..."
            if not mapped:
                label, separator, rem = stripped.partition(":")
                if separator and len(label) <= 24:
                    mapped = _ROLE_MAP.get(label.strip().lower())
                    if mapped:
                        remainder = rem.strip()
            # 3) Standalone speaker line from browser-printed ChatGPT/Claude PDFs ("You" / "ChatGPT")
            if not mapped and stripped.lower() in {"you", "chatgpt", "claude", "gemini", "deepseek"}:
                mapped = _ROLE_MAP.get(stripped.lower())
        if mapped:
            if buffer:
                body = "\n".join(buffer).strip()
                if body and body != "---":
                    raw_messages.append({"role": current_role, "content": body})
            current_role = mapped
            buffer = [remainder] if remainder else []
        else:
            buffer.append(line)
    if buffer:
        body = "\n".join(buffer).strip()
        if body and body != "---":
            raw_messages.append({"role": current_role, "content": body})
    raw_messages = [m for m in raw_messages if m["content"]]
    if not raw_messages:
        raw_messages = [{"role": "user", "content": content}]
    chunked = []
    for msg in raw_messages:
        chunked.extend(_chunk_long_message(msg["role"], msg["content"], max_chunk_chars=max_chunk_chars))
    return chunked


def import_text(text, title="Pasted conversation", filename="pasted-conversation.txt"):
    content = str(text or "").strip()
    if not content:
        raise ValueError("Conversation text is required")
    messages = split_text_into_messages(content, max_chunk_chars=6000)
    payload = [{"id": uuid.uuid4().hex, "title": str(title or "Pasted conversation"),
                "created_at": _now(), "messages": messages}]
    return import_json(json.dumps(payload, ensure_ascii=False), filename)


def _search_filter(query):
    """Return (sql_where, params) shared by list and count so they always agree.

    The query is tokenised into quoted FTS terms, so punctuation such as
    "C++", "what?" or a bare AND cannot raise an FTS syntax error. Titles are
    matched too, so conversations without messages stay findable.
    """
    text = (query or "").strip()
    if not text:
        return "1=1", ()
    tokens = re.findall(r"\w+", text, re.UNICODE)
    like = f"%{text}%"
    if not tokens:
        return "c.title LIKE ?", (like,)
    fts = " ".join(f'"{token}"' for token in tokens)
    return ("(c.id IN (SELECT conversation_id FROM archive_search WHERE archive_search MATCH ?) OR c.title LIKE ?)",
            (fts, like))


def list_conversations(query="", limit=500, offset=0, platform=""):
    initialize()
    limit = max(1, min(int(limit), 2000))
    where, params = _search_filter(query)
    plat = str(platform or "").strip().lower()
    if plat:
        where = f"({where}) AND LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))=?"
        params = (*params, plat)
    with _connect() as db:
        rows = db.execute(
            f"SELECT c.id, c.source_id, c.title, c.snippet, c.created_at, c.updated_at, "
            f"c.message_count, c.platform, c.import_id FROM conversations c WHERE {where} "
            "ORDER BY COALESCE(c.updated_at,c.created_at) DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [{"id": row["id"], "source_id": row["source_id"], "title": row["title"],
             "snippet": row["snippet"], "created_at": row["created_at"] or "—",
             "depth": row["message_count"], "platform": row["platform"], "import_id": row["import_id"]}
            for row in rows]


def count_conversations(query="", platform=""):
    initialize()
    where, params = _search_filter(query)
    plat = str(platform or "").strip().lower()
    if plat:
        where = f"({where}) AND LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))=?"
        params = (*params, plat)
    with _connect() as db:
        return db.execute(f"SELECT COUNT(*) FROM conversations c WHERE {where}", params).fetchone()[0]


def get_conversation_messages_page(conversation_id, offset=0, limit=60, around_message_id=None, branch=None):
    initialize()
    lim = max(1, min(int(limit or 60), 250))
    with _connect() as db:
        conversation = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        if not conversation:
            return None
        projected = thread_paths.page(db, "local", conversation_id, conversation, offset, lim, around_message_id, branch, hosted=False)
        if projected is not None:
            return projected
        total = int(db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=?", (conversation_id,)).fetchone()[0])
        off = max(0, int(offset or 0))
        if around_message_id:
            hit = db.execute("SELECT ordinal FROM messages WHERE id=? AND conversation_id=?", (str(around_message_id), conversation_id)).fetchone()
            if hit is not None:
                off = max(0, int(hit["ordinal"]) - lim // 2)
        rows = db.execute(
            "SELECT id,source_id,role,content,created_at,ordinal FROM messages WHERE conversation_id=? ORDER BY ordinal LIMIT ? OFFSET ?",
            (conversation_id, lim, off),
        ).fetchall()
    msgs = [dict(row) for row in rows]
    return {
        "conversation": dict(conversation),
        "messages": msgs,
        "total_messages": total,
        "offset": off,
        "limit": lim,
        "has_prev": off > 0,
        "has_next": (off + len(msgs)) < total,
    }


def get_conversation(conversation_id):
    initialize()
    with _connect() as db:
        conversation = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        if not conversation:
            return None
        messages = db.execute("SELECT id,source_id,role,content,created_at,ordinal FROM messages WHERE conversation_id=? ORDER BY ordinal", (conversation_id,)).fetchall()
        return thread_paths.full(db, "local", conversation_id, conversation, messages)


def raw_conversations(conversation_ids):
    initialize()
    if not conversation_ids:
        return []
    placeholders = ",".join("?" for _ in conversation_ids)
    with _connect() as db:
        rows = db.execute(f"SELECT raw_json FROM conversations WHERE id IN ({placeholders})", tuple(conversation_ids)).fetchall()
    return [json.loads(row["raw_json"]) for row in rows]


def preserve_source(import_id, filename, media_type, content, coverage):
    initialize()
    payload = bytes(content)
    with _connect() as db:
        digest = hashlib.sha256(payload).hexdigest()
        if db.execute("SELECT 1 FROM source_files WHERE import_id=? AND sha256=?", (import_id, digest)).fetchone():
            return
        db.execute("INSERT INTO source_files(id,import_id,filename,media_type,sha256,byte_count,content,coverage_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (
            uuid.uuid4().hex, import_id, Path(filename).name, media_type,
            digest, len(payload), payload,
            json.dumps(coverage, ensure_ascii=False), _now(),
        ))


def preserve_source_path(import_id, filename, media_type, staged_path, coverage):
    initialize()
    source = Path(staged_path)
    digest_builder = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest_builder.update(chunk)
    digest = digest_builder.hexdigest()
    managed_dir = DB_PATH.parent / "sources"
    managed_dir.mkdir(parents=True, exist_ok=True)
    destination = managed_dir / f"{digest}{Path(filename).suffix.lower()}"
    if not destination.exists():
        staging = managed_dir / (uuid.uuid4().hex + ".partial")
        try:
            shutil.copyfile(source, staging)
            staging.replace(destination)
        finally:
            staging.unlink(missing_ok=True)
    with _connect() as db:
        if db.execute("SELECT 1 FROM source_files WHERE import_id=? AND sha256=?", (import_id, digest)).fetchone(): return
        db.execute("INSERT INTO source_files(id,import_id,filename,media_type,sha256,byte_count,content,coverage_json,created_at,source_path) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (uuid.uuid4().hex, import_id, Path(filename).name, media_type, digest, source.stat().st_size, b"",
                    json.dumps(coverage,ensure_ascii=False), _now(), str(destination)))


def find_source_import(content):
    initialize()
    digest = hashlib.sha256(bytes(content)).hexdigest()
    with _connect() as db:
        source = db.execute("SELECT * FROM source_files WHERE sha256=? ORDER BY created_at DESC LIMIT 1", (digest,)).fetchone()
        if not source:
            return None
        imported = db.execute("SELECT * FROM imports WHERE id=?", (source["import_id"],)).fetchone()
        rows = db.execute("SELECT * FROM conversations WHERE import_id=? ORDER BY COALESCE(updated_at,created_at) DESC", (source["import_id"],)).fetchall()
    conversations = [{"id": row["id"], "source_id": row["source_id"], "title": row["title"],
                      "snippet": row["snippet"], "created_at": row["created_at"] or "—",
                      "depth": row["message_count"], "platform": row["platform"], "import_id": row["import_id"]}
                     for row in rows]
    return {"import_id": imported["id"], "platform": imported["platform"],
            "message_count": imported["message_count"], "conversations": conversations,
            "coverage": json.loads(source["coverage_json"]), "duplicate": True,
            "duplicate_reason": "The exact source file was already imported."}


def list_imports(limit=50):
    initialize()
    with _connect() as db:
        rows = db.execute("""SELECT i.*,s.media_type,s.byte_count,s.coverage_json
          FROM imports i LEFT JOIN source_files s ON s.import_id=i.id
          ORDER BY i.created_at DESC LIMIT ?""", (max(1, min(int(limit), 200)),)).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        item["coverage"] = json.loads(item.pop("coverage_json") or "null")
        results.append(item)
    return results


def create_import_job(filename):
    initialize()
    job_id = uuid.uuid4().hex
    now = _now()
    with _connect() as db:
        db.execute("INSERT INTO import_jobs VALUES(?,?,?,?,?,?,?,?,?)",
                   (job_id, Path(filename).name, "queued", "received", 5, None, None, now, now))
    return job_id


def update_import_job(job_id, status=None, stage=None, progress=None, error=None, result=None):
    fields, values = [], []
    for column, value in (("status", status), ("stage", stage), ("progress", progress), ("error", error)):
        if value is not None:
            fields.append(column + "=?"); values.append(value)
    if result is not None:
        fields.append("result_json=?"); values.append(json.dumps(result, ensure_ascii=False))
    fields.append("updated_at=?"); values.append(_now())
    values.append(job_id)
    with _connect() as db:
        db.execute("UPDATE import_jobs SET " + ",".join(fields) + " WHERE id=?", values)


def get_import_job(job_id):
    initialize()
    with _connect() as db:
        row = db.execute("SELECT * FROM import_jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None
    return item


def list_import_jobs(limit=25):
    initialize()
    with _connect() as db:
        rows = db.execute("SELECT * FROM import_jobs ORDER BY created_at DESC LIMIT ?", (max(1, min(int(limit), 100)),)).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json")) if item.get("result_json") else None
        results.append(item)
    return results


_CANDIDATE_PATTERNS = [
    ("decision", re.compile(r"\b(?:we decided|decision:|we will use|we chose|i decided)\s+(.{12,400})", re.I)),
    ("requirement", re.compile(r"\b(?:must|needs? to|required to|requirement:)\s+(.{12,400})", re.I)),
    ("constraint", re.compile(r"\b(?:must not|cannot|never|constraint:)\s+(.{12,400})", re.I)),
    ("task", re.compile(r"\b(?:next step|next action|todo|need to|have to)\s*:?\s+(.{12,400})", re.I)),
    ("idea", re.compile(r"\b(?:i want(?: to)?|we should|let's|idea:|what if we|could build)\s+(.{12,400})", re.I)),
    ("question", re.compile(r"\b(?:open question|we need to figure out|should we)\s+(.{12,400})", re.I)),
    ("abandoned", re.compile(r"\b(?:abandon|dropped|no longer|decided against|not pursuing)\s+(.{12,400})", re.I)),
]


USER_ROLES = {"user", "human", "customer"}
DETECTION_METHOD = "evidence_rules_v1"


def detect_candidates(role, content, seen=None):
    """The single phrase-rule detector shared by local and hosted analysis.

    Pure: no database access. Returns dicts with kind, title, interpretation, excerpt,
    confidence and rationale for each new phrase match in a user-authored message.
    ``seen`` de-duplicates across the messages of one conversation."""
    if str(role).lower() not in USER_ROLES:
        return []
    # Attached documents remain searchable, but their words are not automatically
    # attributed to the user as ideas or decisions.
    authored_content = re.split(r"(?:^|\n\n)\[(?:Attached file|File): ", content or "", maxsplit=1)[0]
    seen = set() if seen is None else seen
    found = []
    for kind, pattern in _CANDIDATE_PATTERNS:
        for match in pattern.finditer(authored_content):
            interpretation = re.split(r"[\n.!?](?:\s|$)", match.group(1).strip(), maxsplit=1)[0].strip()
            key = re.sub(r"\W+", " ", interpretation.lower()).strip()
            if len(key) < 12 or key in seen:
                continue
            seen.add(key); words = interpretation.split()
            confidence = min(.9, .58 + min(len(interpretation), 180) / 1800 + (.08 if kind in {"decision", "constraint", "requirement"} else 0))
            found.append({"kind": kind, "title": " ".join(words[:12]) + ("…" if len(words) > 12 else ""),
                          "interpretation": interpretation, "excerpt": match.group(0)[:700], "confidence": round(confidence, 2),
                          "rationale": f"Direct {kind} language found in a user-authored source message. Human confirmation required."})
    return found


def analyze_conversation(conversation_id):
    initialize()
    with _connect() as db:
        conversation = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        if not conversation: raise ValueError("Conversation not found")
        messages = db.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY ordinal", (conversation_id,)).fetchall()
        existing = db.execute("SELECT COUNT(*) FROM idea_candidates WHERE conversation_id=?", (conversation_id,)).fetchone()[0]
        if existing:
            db.execute("""INSERT OR REPLACE INTO conversation_analysis
              (conversation_id,method,status,candidate_count,analyzed_at) VALUES(?,?,?,?,?)""",
              (conversation_id,"evidence_rules_v1","mapped",existing,_now()))
            return {"created":0,"existing":existing,"abstained":False,"method":"evidence_rules_v1"}
        created=0; seen=set()
        for message in messages:
            for found in detect_candidates(message["role"], message["content"], seen):
                db.execute("INSERT INTO idea_candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(
                    uuid.uuid4().hex,conversation_id,message["id"],found["kind"],found["title"],found["interpretation"],found["excerpt"],found["confidence"],
                    found["rationale"],DETECTION_METHOD,"pending",None,_now()))
                created+=1
        db.execute("""INSERT OR REPLACE INTO conversation_analysis
          (conversation_id,method,status,candidate_count,analyzed_at) VALUES(?,?,?,?,?)""",
          (conversation_id,"evidence_rules_v1","mapped" if created else "no_explicit_evidence",created,_now()))
        return {"created":created,"existing":0,"abstained":created==0,"method":"evidence_rules_v1"}


def insert_ai_candidates(conversation_id, findings, model_label):
    """Persist verified AI architectural findings as pending review candidates (local mode)."""
    initialize()
    method_tag = f"ai_architectural:{str(model_label or 'ai').strip()}"
    created = 0
    skipped = 0
    with _connect() as db:
        existing_titles = {
            re.sub(r"\s+", " ", str(row[0] or "").strip().lower())
            for row in db.execute("SELECT title FROM idea_candidates WHERE conversation_id=?", (conversation_id,))
        }
        now = _now()
        for item in findings:
            norm = re.sub(r"\s+", " ", str(item.get("title") or "").strip().lower())
            if not norm or norm in existing_titles:
                skipped += 1
                continue
            existing_titles.add(norm)
            db.execute(
                "INSERT INTO idea_candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    uuid.uuid4().hex,
                    conversation_id,
                    str(item["message_id"]),
                    str(item.get("kind") or "idea"),
                    str(item["title"])[:240],
                    str(item["interpretation"])[:2000],
                    str(item.get("quote") or item["interpretation"])[:600],
                    float(item.get("confidence") or 0.8),
                    str(item.get("rationale") or f"AI architectural analysis ({model_label})"),
                    method_tag,
                    "pending",
                    None,
                    now,
                ),
            )
            created += 1
        total_for_conv = db.execute("SELECT COUNT(*) FROM idea_candidates WHERE conversation_id=?", (conversation_id,)).fetchone()[0]
        db.execute(
            """INSERT OR REPLACE INTO conversation_analysis
               (conversation_id,method,status,candidate_count,analyzed_at) VALUES(?,?,?,?,?)""",
            (conversation_id, method_tag, "mapped" if total_for_conv else "no_explicit_evidence", total_for_conv, now),
        )
    return {"conversation_id": conversation_id, "created": created, "skipped_duplicates": skipped, "method": method_tag}


def list_conversations_needing_ai_map(limit=5):
    """Return substantive local conversations that do not yet have AI architectural findings."""
    initialize()
    lim = max(1, min(int(limit or 5), 25))
    with _connect() as db:
        rows = db.execute(
            """SELECT v.id FROM conversations v
               WHERE v.message_count >= 2
                 AND NOT EXISTS (
                   SELECT 1 FROM idea_candidates c
                   WHERE c.conversation_id=v.id
                     AND c.extraction_method LIKE 'ai_architectural%'
                 )
               ORDER BY v.message_count DESC, COALESCE(v.updated_at, v.created_at) DESC
               LIMIT ?""",
            (lim,),
        ).fetchall()
    return [row[0] for row in rows]


def create_analysis_job():
    initialize(); job_id=uuid.uuid4().hex; now=_now()
    with _connect() as db:
        total=db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        db.execute("INSERT INTO analysis_jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
          (job_id,"queued",total,0,0,0,0,None,now,now))
    return get_analysis_job(job_id)


def get_analysis_job(job_id):
    initialize()
    with _connect() as db:
        row=db.execute("SELECT * FROM analysis_jobs WHERE id=?",(job_id,)).fetchone()
    return dict(row) if row else None


def archive_analysis_overview():
    initialize()
    with _connect() as db:
        total=db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        mapped=db.execute("SELECT COUNT(*) FROM conversation_analysis").fetchone()[0]
        with_evidence=db.execute("SELECT COUNT(*) FROM conversation_analysis WHERE candidate_count>0").fetchone()[0]
        no_evidence=db.execute("SELECT COUNT(*) FROM conversation_analysis WHERE status='no_explicit_evidence'").fetchone()[0]
        pending=db.execute("SELECT COUNT(*) FROM idea_candidates WHERE status='pending'").fetchone()[0]
    return {"total":total,"mapped":mapped,"unmapped":max(total-mapped,0),"with_evidence":with_evidence,
            "no_explicit_evidence":no_evidence,"pending_candidates":pending,"method":"evidence_rules_v1"}


def source_coverage():
    """Return the providers actually represented in the archive.

    Coverage is deliberately data-driven: new/custom providers appear without a
    frontend release, and unidentified records remain visible for correction.
    """
    initialize()
    with _connect() as db:
        rows=db.execute("""SELECT LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown')) provider,
          COUNT(DISTINCT c.import_id) imports, COUNT(*) conversations,
          COALESCE(SUM(c.message_count),0) messages,
          SUM(CASE WHEN c.message_count=0 THEN 1 ELSE 0 END) unreadable,
          SUM(CASE WHEN a.conversation_id IS NOT NULL THEN 1 ELSE 0 END) analyzed,
          MAX(COALESCE(c.updated_at,c.created_at,i.created_at)) last_activity
          FROM conversations c LEFT JOIN imports i ON i.id=c.import_id
          LEFT JOIN conversation_analysis a ON a.conversation_id=c.id
          GROUP BY LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))
          ORDER BY conversations DESC,provider""").fetchall()
        pending={row[0]:row[1] for row in db.execute("""SELECT LOWER(COALESCE(NULLIF(TRIM(v.platform),''),'unknown')),COUNT(*)
          FROM idea_candidates k JOIN conversations v ON v.id=k.conversation_id WHERE k.status='pending' GROUP BY 1""")}
    result=[dict(row) for row in rows]
    for item in result: item["pending"]=pending.get(item["provider"],0)
    return result


def run_archive_analysis(job_id):
    with _connect() as db:
        ids=[row[0] for row in db.execute("SELECT id FROM conversations ORDER BY COALESCE(updated_at,created_at),id")]
        db.execute("UPDATE analysis_jobs SET status='running',total=?,updated_at=? WHERE id=?",(len(ids),_now(),job_id))
    created=existing=abstained=processed=0
    try:
        for conversation_id in ids:
            result=analyze_conversation(conversation_id)
            processed+=1; created+=result["created"]; existing+=result["existing"]
            abstained+=1 if result["abstained"] else 0
            with _connect() as db:
                db.execute("""UPDATE analysis_jobs SET processed=?,candidates_created=?,existing_candidates=?,
                  abstained=?,updated_at=? WHERE id=?""",(processed,created,existing,abstained,_now(),job_id))
        generate_candidate_links()
        with _connect() as db:
            db.execute("UPDATE analysis_jobs SET status='complete',updated_at=? WHERE id=?",(_now(),job_id))
    except Exception as exc:
        with _connect() as db:
            db.execute("UPDATE analysis_jobs SET status='failed',error=?,updated_at=? WHERE id=?",(str(exc),_now(),job_id))
        raise
    return get_analysis_job(job_id)


_LINK_STOPWORDS = {
    "about","above","across","action","actions","actual","actually","after","again","against","allow",
    "already","also","always","another","around","assistant","back","based","because","been","before",
    "being","below","between","both","build","building","built","cannot","change","changed","changes",
    "chat","chats","check","code","continue","conversation","conversations","could","create","created",
    "current","data","decided","decision","decisions","different","does","doing","done","down","each",
    "enable","ensure","every","existing","feature","features","file","files","find","first","from",
    "full","given","goal","goals","going","good","great","handle","have","having","help","here",
    "idea","ideas","implement","implementation","important","into","issue","issues","item","items",
    "just","keep","know","like","line","list","local","look","looking","made","main","make","making",
    "many","maybe","message","messages","might","model","models","more","most","move","much","must",
    "need","needed","needs","never","next","note","notes","only","open","option","order","other",
    "over","page","part","path","people","plan","planning","platform","platforms","point","possible",
    "problem","process","product","project","projects","prompt","prompts","question","read","ready",
    "real","really","remove","report","request","required","requirement","result","results","return",
    "review","right","running","same","save","saved","second","section","send","separate","server",
    "service","session","sessions","setup","share","should","show","simple","since","single","site",
    "some","something","source","sources","specific","start","started","starting","state","status",
    "step","steps","still","stop","store","such","support","sure","system","systems","take","task",
    "tasks","tell","test","testing","text","than","that","their","them","then","there","these","they",
    "thing","things","think","this","those","thread","threads","through","time","title","today","todo",
    "tool","tools","toward","track","trying","turn","under","until","update","updated","used","user",
    "users","using","very","view","want","wanted","wants","well","were","what","when","where","which",
    "while","will","with","within","without","work","working","workspace","would","write","your"
}

_ACRONYM_WHITELIST_3 = frozenset({
    "api","aws","cli","crm","css","csv","dns","erp","gcp","git","gpu","hls","jwt","llm","mcp",
    "nda","ocr","orm","pat","pdf","pos","rag","rpc","rss","sdk","seo","sla","sms","sql","ssh",
    "ssl","sso","svg","tls","tts","usb","ux","vps","vpn","xml","zdr","zip"
})


def _stem_link_token(token):
    w = token.lower().strip("_-")
    if len(w) < 3 or w.isdigit() or w in _LINK_STOPWORDS:
        return ""
    if len(w) == 3:
        return w if w in _ACRONYM_WHITELIST_3 else ""
    base = w
    if len(base) > 5 and base.endswith("ies"):
        base = base[:-3] + "y"
    elif len(base) > 6 and base.endswith(("sses", "shes", "ches", "xes", "zes")):
        base = base[:-2]
    elif len(base) > 6 and base.endswith("ing"):
        base = base[:-3]
        if len(base) >= 4 and base[-1] == base[-2] and base[-1] not in "lsz":
            base = base[:-1]
    elif len(base) > 6 and base.endswith("ers"):
        base = base[:-3]
    elif len(base) > 5 and base.endswith("er") and not base.endswith(("ter", "ber", "der", "ger", "ver", "ner")):
        base = base[:-2]
    elif len(base) > 5 and base.endswith("ed") and not base.endswith(("eed", "ted", "ded")):
        base = base[:-2]
    elif len(base) > 4 and base.endswith("s") and not base.endswith(("ss", "us", "is", "as")):
        base = base[:-1]
    if len(base) > 5 and base.endswith("e") and not base.endswith(("ee", "oe", "ye")):
        base = base[:-1]
    if len(base) < 3 or base in _LINK_STOPWORDS or w in _LINK_STOPWORDS:
        return ""
    return base


def _link_term_map(text):
    """Map normalized stems -> cleanest readable surface word from text."""
    raw = str(text or "")
    mapping = {}
    for match in re.finditer(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}", raw):
        word = match.group(0)
        low = word.lower().strip("_-")
        if len(low) == 3 and not (word.isupper() or low in _ACRONYM_WHITELIST_3):
            continue
        stem = _stem_link_token(low)
        if not stem:
            continue
        prev = mapping.get(stem)
        if prev is None or len(low) < len(prev):
            mapping[stem] = low
    return mapping


def _link_terms(text):
    return set(_link_term_map(text).keys())


MAX_LINKS_PER_CANDIDATE = 8


def bounded_term_pairs(term_sets, conversation_ids, min_shared=2, max_per_item=MAX_LINKS_PER_CANDIDATE):
    """Yield (i, j, shared_terms) for likely-related candidates without all-pairs work.

    An inverted index finds only candidates that share terms; for terms common to a
    large share of the archive only a bounded window of nearby postings is
    inspected (so work stays linear without discarding the signal); and each candidate keeps at most
    ``max_per_item`` links, so stored links grow linearly with candidates.
    """
    count = len(term_sets)
    postings = {}
    for index, terms in enumerate(term_sets):
        for term in terms:
            postings.setdefault(term, []).append(index)
    document_frequency_cap = max(50, int(count * 0.02))
    common_window = 200
    degree = [0] * count
    for i, left_terms in enumerate(term_sets):
        if len(left_terms) < min_shared or degree[i] >= max_per_item:
            continue
        overlap = {}
        for term in left_terms:
            posting = postings.get(term, ())
            if len(posting) > document_frequency_cap:
                # Very common term: inspect only the next ``common_window`` postings
                # so work stays linear, without discarding the signal entirely.
                start = bisect.bisect_right(posting, i)
                neighbours = posting[start:start + common_window]
            else:
                neighbours = (j for j in posting if j > i)
            for j in neighbours:
                overlap[j] = overlap.get(j, 0) + 1
        scored = []
        for j, hits in overlap.items():
            if hits < min_shared or conversation_ids[i] == conversation_ids[j]:
                continue
            shared = left_terms & term_sets[j]
            if len(shared) >= min_shared:
                scored.append((len(shared) / len(left_terms | term_sets[j]), -j, j, shared))
        scored.sort(reverse=True)
        for _, _, j, shared in scored:
            if degree[i] >= max_per_item:
                break
            if degree[j] >= max_per_item:
                continue
            degree[i] += 1; degree[j] += 1
            yield i, j, shared


def generate_candidate_links(min_score=.18, min_shared=2):
    """Propose lexical overlap across conversations; never asserts semantic equivalence."""
    initialize(); created=0
    with _connect() as db:
        rows=db.execute("""SELECT c.*,v.title conversation_title FROM idea_candidates c
          JOIN conversations v ON v.id=c.conversation_id WHERE c.status!='rejected' ORDER BY c.created_at,c.id""").fetchall()
        prepared=[]
        for row in rows:
            tmap = _link_term_map(
                f"{row['conversation_title'] or ''} {row['title'] or ''} {row['interpretation'] or ''} {row['excerpt'] or ''}"
            )
            prepared.append((row, set(tmap.keys()), tmap))
        term_sets=[terms for _,terms,_ in prepared]; conversation_ids=[row["conversation_id"] for row,_,_ in prepared]
        for left_index,right_index,shared_set in bounded_term_pairs(term_sets,conversation_ids,min_shared):
            left,left_terms,left_map=prepared[left_index]; right,right_terms,right_map=prepared[right_index]
            jaccard=len(shared_set)/len(left_terms | right_terms)
            overlap_coeff=len(shared_set)/max(1, min(len(left_terms), len(right_terms)))
            score=min(0.98, max(jaccard, 0.75 * overlap_coeff))
            threshold = min_score if len(shared_set) >= 3 else max(min_score, 0.22)
            if score < threshold: continue
            shared = sorted({
                (left_map.get(s) if len(left_map.get(s, s)) <= len(right_map.get(s, s)) else right_map.get(s, s))
                for s in shared_set
            })
            kinds={left["kind"],right["kind"]}
            if "abandoned" in kinds:
                relation_type="possible_abandonment"
                rationale="One source explicitly uses abandonment language and both candidates share specific terms. Review whether it actually closes or abandons the related work."
            elif "decision" in kinds and kinds & {"idea","requirement","constraint"}:
                relation_type="possible_decision_link"
                rationale="A decision candidate and related work share specific source terms. Review whether the decision governs that work."
            elif "task" in kinds and "idea" in kinds:
                relation_type="possible_next_step"
                rationale="An idea and task candidate share specific source terms. Review whether the task advances that idea."
            elif kinds & {"constraint","requirement"} and kinds & {"idea","task"}:
                relation_type="possible_boundary"
                rationale="A requirement or constraint shares specific source terms with related work. Review whether it defines a real boundary for that work."
            else:
                relation_type="possible_overlap"
                rationale="These candidates share specific source-language terms across different conversations. Lexical overlap does not prove they are the same idea."
            left_id,right_id=sorted((left["id"],right["id"]))
            cursor=db.execute("""INSERT OR IGNORE INTO candidate_links VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(
                uuid.uuid4().hex,left_id,right_id,relation_type,json.dumps(shared),round(score,3),rationale,
                "lexical_overlap_v2","pending",None,_now()))
            created += cursor.rowcount
    return {"created":created,"method":"lexical_overlap_v2"}


def count_candidate_links(status="pending"):
    initialize()
    with _connect() as db:
        return db.execute("SELECT COUNT(*) FROM candidate_links WHERE status=?",(status,)).fetchone()[0]


def list_candidate_links(status="pending", limit=250, offset=0):
    initialize()
    with _connect() as db:
        rows=db.execute("""SELECT l.*,a.title left_title,a.interpretation left_interpretation,
          a.excerpt left_excerpt,av.title left_conversation,av.platform left_platform,
          b.title right_title,b.interpretation right_interpretation,
          b.excerpt right_excerpt,bv.title right_conversation,bv.platform right_platform FROM candidate_links l
          JOIN idea_candidates a ON a.id=l.left_candidate_id JOIN conversations av ON av.id=a.conversation_id
          JOIN idea_candidates b ON b.id=l.right_candidate_id JOIN conversations bv ON bv.id=b.conversation_id
          WHERE l.status=? ORDER BY (LOWER(COALESCE(av.platform,'')) != LOWER(COALESCE(bv.platform,''))) DESC,
          l.score DESC,l.created_at DESC,l.id LIMIT ? OFFSET ?""",
          (status,max(1,min(int(limit),1000)),max(0,int(offset)))).fetchall()
    result=[]
    for row in rows:
        item=dict(row); item["shared_terms"]=json.loads(item.pop("shared_terms_json"))
        lp=str(item.get("left_platform") or "").strip(); rp=str(item.get("right_platform") or "").strip()
        item["cross_platform"]=bool(lp and rp and lp.lower()!=rp.lower())
        item["evidence_origin"]="rule_based" if "lexical" in str(item.get("method") or "lexical").lower() else "model_assisted"
        result.append(item)
    return result


def review_candidate_link(link_id, action):
    if action not in {"accept","reject","defer"}: raise ValueError("Review action must be accept, reject, or defer")
    initialize(); new_status={"accept":"accepted","reject":"rejected","defer":"deferred"}[action]
    with _connect() as db:
        row=db.execute("SELECT * FROM candidate_links WHERE id=? AND status='pending'",(link_id,)).fetchone()
        if not row: raise ValueError("Pending relationship suggestion not found")
        db.execute("UPDATE candidate_links SET status=?,reviewed_at=? WHERE id=?",(new_status,_now(),link_id))
    return dict(row) | {"status":new_status}


CANDIDATE_STATUSES = ("pending", "deferred", "accepted", "rejected")


def _candidate_filter(status, kind=None, platform=None, query=None, method=None):
    clauses, params = ["c.status=?"], [status]
    if kind:
        clauses.append("c.kind=?"); params.append(kind)
    if platform:
        clauses.append("LOWER(COALESCE(NULLIF(TRIM(v.platform),''),'unknown'))=?"); params.append(str(platform).lower())
    if method == "ai":
        clauses.append("c.extraction_method LIKE 'ai_architectural%'")
    elif method == "rule":
        clauses.append("(c.extraction_method IS NULL OR c.extraction_method NOT LIKE 'ai_architectural%')")
    if query and str(query).strip():
        like = f"%{str(query).strip()}%"
        clauses.append("(c.title LIKE ? OR c.interpretation LIKE ? OR v.title LIKE ?)"); params += [like, like, like]
    return " AND ".join(clauses), params


def list_candidates(status="pending", limit=250, offset=0, kind=None, platform=None, query=None, sort="newest", method=None):
    initialize()
    where, params = _candidate_filter(status, kind, platform, query, method=method)
    order = {"confidence": "c.confidence DESC,c.id", "oldest": "c.created_at ASC,c.id",
             "reviewed": "c.reviewed_at DESC,c.id"}.get(sort, "c.created_at DESC,c.id")
    with _connect() as db:
        rows=db.execute(f"""SELECT c.*,v.title conversation_title,v.platform,m.ordinal message_ordinal
          FROM idea_candidates c JOIN conversations v ON v.id=c.conversation_id
          JOIN messages m ON m.id=c.message_id WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?""",
          (*params,max(1,min(int(limit),1000)),max(0,int(offset)))).fetchall()
    return [dict(row) for row in rows]


def count_candidates(status="pending", kind=None, platform=None, query=None, method=None):
    initialize()
    where, params = _candidate_filter(status, kind, platform, query, method=method)
    with _connect() as db:
        return db.execute(f"""SELECT COUNT(*) FROM idea_candidates c JOIN conversations v ON v.id=c.conversation_id
          WHERE {where}""", params).fetchone()[0]


def candidate_facets(status="pending"):
    """Counts the inbox needs: every review status, plus type and source breakdowns for one status."""
    initialize()
    with _connect() as db:
        statuses={row[0]:row[1] for row in db.execute("SELECT status,COUNT(*) FROM idea_candidates GROUP BY status")}
        kinds={row[0]:row[1] for row in db.execute("SELECT kind,COUNT(*) FROM idea_candidates WHERE status=? GROUP BY kind",(status,))}
        sources={row[0]:row[1] for row in db.execute("""SELECT LOWER(COALESCE(NULLIF(TRIM(v.platform),''),'unknown')),COUNT(*)
          FROM idea_candidates c JOIN conversations v ON v.id=c.conversation_id WHERE c.status=? GROUP BY 1""",(status,))}
    return {"statuses":{name:statuses.get(name,0) for name in CANDIDATE_STATUSES},"kinds":kinds,"sources":sources}


def get_candidate_detail(candidate_id, window=2):
    """One candidate with the exact passage and the messages around it, so it can be judged in context."""
    initialize(); window=max(0,min(int(window),6))
    with _connect() as db:
        row=db.execute("""SELECT c.*,v.title conversation_title,v.platform,v.created_at conversation_created_at,
          m.ordinal message_ordinal,m.content excerpt_full FROM idea_candidates c
          JOIN conversations v ON v.id=c.conversation_id JOIN messages m ON m.id=c.message_id WHERE c.id=?""",(candidate_id,)).fetchone()
        if not row: return None
        ordinal=row["message_ordinal"]
        context=db.execute("""SELECT id,role,content,ordinal FROM messages WHERE conversation_id=? AND ordinal BETWEEN ? AND ? ORDER BY ordinal""",
                           (row["conversation_id"],ordinal-window,ordinal+window)).fetchall()
        total=db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=?",(row["conversation_id"],)).fetchone()[0]
        related=db.execute("""SELECT COUNT(*) FROM candidate_links WHERE status='pending' AND (left_candidate_id=? OR right_candidate_id=?)""",
                           (candidate_id,candidate_id)).fetchone()[0]
    return {"candidate":dict(row),"context":[dict(item)|{"is_source":item["id"]==row["message_id"]} for item in context],
            "message_total":total,"related_suggestions":related,"method":row["extraction_method"]}


def review_candidate(candidate_id, action):
    """accept / defer / reject from pending (or deferred); reopen returns a deferred or rejected item to pending.

    Accepted items are not reopened here: accepting creates a decision or idea elsewhere in the workspace."""
    if action not in {"accept","reject","defer","reopen"}: raise ValueError("Review action must be accept, reject, defer, or reopen")
    initialize()
    allowed=("deferred","rejected") if action=="reopen" else ("pending","deferred")
    with _connect() as db:
        row=db.execute(f"""SELECT c.*,v.title conversation_title,v.platform,m.source_id message_source_id
          FROM idea_candidates c JOIN conversations v ON v.id=c.conversation_id
          JOIN messages m ON m.id=c.message_id WHERE c.id=? AND c.status IN ({",".join("?"*len(allowed))})""",(candidate_id,*allowed)).fetchone()
        if not row: raise ValueError("Candidate not found in a reviewable state")
        status={"accept":"accepted","reject":"rejected","defer":"deferred","reopen":"pending"}[action]
        db.execute("UPDATE idea_candidates SET status=?,reviewed_at=? WHERE id=?",(status,None if action=="reopen" else _now(),candidate_id))
    return dict(row) | {"status":status}


def bulk_review_preview(scope="rule_based", kind=None, platform=None, query=None):
    """Read-only preview of local rule-based findings eligible for bulk cleanup."""
    initialize()
    if scope not in {"rule_based", "all_pending", "filtered"}:
        raise ValueError("Bulk review scope must be rule_based, all_pending, or filtered")
    clauses, params = [], []
    clauses.append("status='pending'" if scope == "all_pending" else "status IN ('pending','deferred')")
    if scope == "rule_based":
        clauses.append("(extraction_method IS NULL OR extraction_method NOT LIKE 'ai_architectural%')")
    if kind:
        clauses.append("kind=?"); params.append(kind)
    if platform:
        clauses.append("conversation_id IN (SELECT id FROM conversations WHERE LOWER(COALESCE(NULLIF(TRIM(platform),''),'unknown'))=?)")
        params.append(str(platform).lower())
    if query and str(query).strip():
        like = f"%{str(query).strip()}%"
        clauses.append("(title LIKE ? OR interpretation LIKE ?)"); params.extend([like, like])
    where_sql = " AND ".join(clauses)
    with _connect() as db:
        count = int(db.execute(f"SELECT COUNT(*) FROM idea_candidates WHERE {where_sql}", params).fetchone()[0])
        ai_preserved = int(db.execute(
            "SELECT COUNT(*) FROM idea_candidates WHERE status IN ('pending','deferred') AND extraction_method LIKE 'ai_architectural%'",
        ).fetchone()[0])
        samples = [
            {"id": r["id"], "title": r["title"], "kind": r["kind"]}
            for r in db.execute(f"SELECT id, title, kind FROM idea_candidates WHERE {where_sql} ORDER BY created_at DESC LIMIT 6", params).fetchall()
        ]
    return {"count": count, "ai_preserved_count": ai_preserved, "sample_items": samples, "scope": scope}


def undo_bulk_review(batch_id):
    """Restore ONLY the exact candidates mutated by `batch_id` back to their recorded prior statuses."""
    initialize()
    bid = str(batch_id or "").strip()
    if not bid:
        raise ValueError("batch_id is required to undo a bulk review batch")
    mapped = {"reject": "rejected", "defer": "deferred"}
    with _connect() as db:
        row = db.execute("SELECT * FROM bulk_review_batches WHERE id=?", (bid,)).fetchone()
        if not row:
            raise KeyError("Bulk review batch not found")
        if row["undone_at"]:
            return {"updated": 0, "restored": 0, "already_undone": True, "batch_id": bid, "action": "undo"}
        expected_status = mapped.get(str(row["action"] or ""))
        items = json.loads(row["items_json"] or "[]")
        restored = 0
        for item in items:
            cid = item.get("id")
            prev_status = item.get("prev_status")
            prev_reviewed_at = item.get("prev_reviewed_at")
            if not cid or prev_status not in {"pending", "deferred", "rejected"}:
                continue
            # Only restore if the candidate is still in the status set by this batch (never clobber later manual edits).
            cur = db.execute(
                "UPDATE idea_candidates SET status=?,reviewed_at=? WHERE id=? AND status=?",
                (prev_status, prev_reviewed_at, cid, expected_status),
            )
            restored += int(cur.rowcount or 0)
        db.execute("UPDATE bulk_review_batches SET undone_at=? WHERE id=?", (_now(), bid))
    return {"updated": restored, "restored": restored, "batch_id": bid, "action": "undo"}


def bulk_review_candidates(action, scope="rule_based", kind=None, platform=None, query=None, batch_id=None):
    """Bulk-dismiss or defer local candidates (never bulk-accept); undo requires an explicit batch_id."""
    initialize()
    if action in {"undo", "reopen"}:
        if not str(batch_id or "").strip():
            raise ValueError("batch_id is required to undo a bulk review batch")
        return undo_bulk_review(batch_id)
    mapped = {"reject": "rejected", "defer": "deferred"}
    if action not in mapped:
        raise ValueError("Bulk review action must be reject, defer, or undo")
    if scope not in {"rule_based", "all_pending", "filtered"}:
        raise ValueError("Bulk review scope must be rule_based, all_pending, or filtered")

    clauses, params = [], []
    if scope == "all_pending":
        clauses.append("status='pending'")
    else:
        clauses.append("status IN ('pending','deferred')")

    if scope == "rule_based":
        clauses.append("(extraction_method IS NULL OR extraction_method NOT LIKE 'ai_architectural%')")
    if kind:
        clauses.append("kind=?"); params.append(kind)
    if platform:
        clauses.append("conversation_id IN (SELECT id FROM conversations WHERE LOWER(COALESCE(NULLIF(TRIM(platform),''),'unknown'))=?)")
        params.append(str(platform).lower())
    if query and str(query).strip():
        like = f"%{str(query).strip()}%"
        clauses.append("(title LIKE ? OR interpretation LIKE ?)"); params.extend([like, like])

    now = _now()
    where_sql = " AND ".join(clauses)
    with _connect() as db:
        rows = db.execute(
            f"SELECT id, status, reviewed_at FROM idea_candidates WHERE {where_sql}",
            params,
        ).fetchall()
        if not rows:
            return {"updated": 0, "action": action, "scope": scope, "batch_id": None}
        snapshot = [
            {"id": r["id"], "prev_status": r["status"], "prev_reviewed_at": r["reviewed_at"]}
            for r in rows
        ]
        target_ids = [r["id"] for r in rows]
        placeholders = ",".join("?" for _ in target_ids)
        db.execute(
            f"UPDATE idea_candidates SET status=?,reviewed_at=? WHERE id IN ({placeholders})",
            (mapped[action], now, *target_ids),
        )
        new_batch_id = uuid.uuid4().hex
        db.execute(
            "INSERT INTO bulk_review_batches(id,action,scope,items_json,created_at,undone_at) VALUES(?,?,?,?,?,NULL)",
            (new_batch_id, action, scope, json.dumps(snapshot), now),
        )
    return {"updated": len(snapshot), "action": action, "scope": scope, "batch_id": new_batch_id}


def bulk_review_links(action, scope="all_pending", max_score=1.0):
    """Bulk-dismiss or defer pending local relationship suggestions."""
    initialize()
    mapped = {"reject": "rejected", "defer": "deferred"}
    if action not in mapped:
        raise ValueError("Bulk relationship action must be reject or defer")
    if scope not in {"all_pending", "low_confidence"}:
        raise ValueError("Bulk relationship scope must be all_pending or low_confidence")
    clauses = ["status='pending'"]
    params = [mapped[action], _now()]
    if scope == "low_confidence":
        clauses.append("score <= ?")
        params.append(float(max_score))
    with _connect() as db:
        cur = db.execute(f"UPDATE candidate_links SET status=?,reviewed_at=? WHERE {' AND '.join(clauses)}", params)
    return {"updated": int(cur.rowcount or 0), "action": action, "scope": scope}


initialize()


def export_local_backup_archive():
    """Build a read-only, consistent ZIP snapshot of the local archive.

    Uses SQLite's online backup API, so it is safe while the server is running.
    Stored model credentials are removed from the snapshot: a backup must never
    carry secrets. Returns the path of a temporary ZIP the caller must delete.
    """
    import hashlib, tempfile, zipfile
    initialize()
    work = Path(tempfile.mkdtemp(prefix="seed-backup-"))
    snapshot = work / "archive.db"
    try:
        source = sqlite3.connect(DB_PATH, timeout=30); target = sqlite3.connect(snapshot)
        try:
            source.backup(target)
            tables = {row[0] for row in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "model_credentials" in tables:
                target.execute("DELETE FROM model_credentials")
            target.commit(); target.execute("VACUUM")
        finally:
            target.close(); source.close()
        digest = hashlib.sha256(); size = 0
        with snapshot.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk); size += len(chunk)
        manifest = {"format": "seedreflections-local-snapshot-v1", "created_at": _now(),
                    "database": "archive.db", "sha256": digest.hexdigest(), "byte_count": size,
                    "credentials_included": False}
        fd, archive_name = tempfile.mkstemp(prefix="seed-backup-", suffix=".zip"); os.close(fd)
        with zipfile.ZipFile(archive_name, "w", zipfile.ZIP_DEFLATED) as package:
            package.write(snapshot, "archive.db")
            package.writestr("manifest.json", json.dumps(manifest, indent=2))
        return Path(archive_name)
    finally:
        shutil.rmtree(work, ignore_errors=True)



# ── Verified local restore ────────────────────────────────────────────────────
RESTORE_PRESERVED_TABLES = ("model_credentials", "api_integrations", "runtime_users", "runtime_workspaces",
                            "runtime_memberships", "runtime_sessions", "runtime_invitations", "runtime_auth_attempts")
RESTORE_COUNT_TABLES = (("conversations", "Conversations"), ("messages", "Messages"), ("imports", "Imports"),
                        ("source_files", "Preserved source files"), ("idea_candidates", "Candidates"),
                        ("workspace_seeds", "Accepted ideas"), ("workspace_decisions", "Decisions"),
                        ("workspace_projects", "Projects"), ("workspace_artifacts", "Work artifacts"))
RESTORE_STAGING_SECONDS = 30 * 60


class RestoreError(ValueError):
    """A restore was refused or rolled back; the message is safe to show the user."""


def _table_counts(path):
    connection = sqlite3.connect(path)
    try:
        existing = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {label: (connection.execute(f"SELECT COUNT(*) FROM [{table}]").fetchone()[0] if table in existing else 0)
                for table, label in RESTORE_COUNT_TABLES}
    finally:
        connection.close()


def _restore_staging_dir():
    directory = DB_PATH.parent / "restore-staging"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _purge_stale_staging():
    cutoff = datetime.now().timestamp() - RESTORE_STAGING_SECONDS
    for item in _restore_staging_dir().glob("*.db"):
        if item.stat().st_mtime < cutoff:
            item.unlink(missing_ok=True)


def preview_local_restore(zip_path):
    """Verify a local backup ZIP completely, stage it, and describe what a restore would replace.

    Nothing live is modified. Raises RestoreError for anything unverifiable.
    """
    import hashlib, secrets, zipfile
    initialize(); _purge_stale_staging()
    try:
        package = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise RestoreError("File is not a SeedReflections backup ZIP") from exc
    with package:
        names = set(package.namelist())
        if names != {"archive.db", "manifest.json"}:
            raise RestoreError("Not a SeedReflections local backup (unexpected contents). Hosted backups restore only through a hosted workspace.")
        try:
            manifest = json.loads(package.read("manifest.json"))
        except ValueError as exc:
            raise RestoreError("Backup manifest is unreadable") from exc
        if manifest.get("format") != "seedreflections-local-snapshot-v1" or not manifest.get("sha256"):
            raise RestoreError("Unsupported or incomplete backup manifest")
        declared = int(manifest.get("byte_count") or 0)
        if package.getinfo("archive.db").file_size != declared:
            raise RestoreError("Backup size does not match its manifest")
        token = secrets.token_hex(16); staged = _restore_staging_dir() / f"{token}.db"
        digest = hashlib.sha256(); written = 0
        try:
            with package.open("archive.db") as source, staged.open("wb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    written += len(chunk)
                    if written > declared:
                        raise RestoreError("Backup contains more data than its manifest declares")
                    digest.update(chunk); target.write(chunk)
            if digest.hexdigest() != manifest["sha256"]:
                raise RestoreError("Backup checksum verification failed; the file is corrupt or has been modified")
            check = sqlite3.connect(staged)
            try:
                if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RestoreError("Backup database failed its integrity check")
                tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            finally:
                check.close()
            if not {"conversations", "messages", "imports"} <= tables:
                raise RestoreError("Backup database is missing core archive tables")
            incoming = _table_counts(staged)
        except Exception:
            staged.unlink(missing_ok=True)
            raise
    return {"token": token, "created_at": manifest.get("created_at"), "backup": incoming,
            "current": _table_counts(DB_PATH), "preserved": list(RESTORE_PRESERVED_TABLES),
            "expires_in_seconds": RESTORE_STAGING_SECONDS,
            "notice": "Everything in your archive and work history will be replaced by this backup. A safety snapshot is taken first and the restore is rolled back automatically if anything fails. Model keys, integration tokens and account sessions are kept as they are now."}


def _read_rows(path, tables):
    saved = {}
    connection = sqlite3.connect(path)
    try:
        existing = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in tables:
            if table in existing:
                cursor = connection.execute(f"SELECT * FROM [{table}]")
                saved[table] = ([column[0] for column in cursor.description], cursor.fetchall())
    finally:
        connection.close()
    return saved


def _write_rows(path, saved):
    connection = sqlite3.connect(path, timeout=30)
    try:
        existing = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, (columns, rows) in saved.items():
            if table not in existing:
                continue
            connection.execute(f"DELETE FROM [{table}]")
            names = ",".join(f"[{c}]" for c in columns)
            connection.executemany(f"INSERT INTO [{table}]({names}) VALUES({','.join('?' * len(columns))})", rows)
        connection.commit()
    finally:
        connection.close()


def _copy_database(source_path, destination_path):
    source = sqlite3.connect(source_path); destination = sqlite3.connect(destination_path, timeout=60)
    try:
        source.backup(destination)
    finally:
        destination.close(); source.close()


def apply_local_restore(token):
    """Replace the local archive with a previously previewed, verified backup.

    Takes a safety snapshot first, preserves live credentials/tokens/identity, and rolls
    back to the snapshot if anything fails or the result does not match the backup.
    """
    import zipfile, tempfile
    initialize()
    if not re.fullmatch(r"[0-9a-f]{32}", str(token or "")):
        raise RestoreError("Restore token is invalid")
    staged = _restore_staging_dir() / f"{token}.db"
    if not staged.exists() or staged.stat().st_mtime < datetime.now().timestamp() - RESTORE_STAGING_SECONDS:
        staged.unlink(missing_ok=True)
        raise RestoreError("Restore preview expired or was not found; upload the backup again")
    with _connect() as db:
        running = db.execute("SELECT (SELECT COUNT(*) FROM import_jobs WHERE status IN ('queued','running')) + "
                             "(SELECT COUNT(*) FROM analysis_jobs WHERE status IN ('queued','running'))").fetchone()[0]
    if running:
        raise RestoreError("An import or analysis is still running. Wait for it to finish, then restore.")
    expected = _table_counts(staged)
    snapshot_dir = DB_PATH.parent / "safety-snapshots"; snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot_zip = export_local_backup_archive()
    snapshot = snapshot_dir / f"pre-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
    shutil.move(str(snapshot_zip), str(snapshot))
    preserved = _read_rows(DB_PATH, RESTORE_PRESERVED_TABLES)
    try:
        _copy_database(staged, DB_PATH)
        _write_rows(DB_PATH, preserved)
        check = sqlite3.connect(DB_PATH)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RestoreError("Restored database failed its integrity check")
        finally:
            check.close()
        if _table_counts(DB_PATH) != expected:
            raise RestoreError("Restored data does not match the backup")
        initialize()
    except Exception as exc:
        try:
            work = Path(tempfile.mkdtemp(prefix="seed-rollback-"))
            try:
                with zipfile.ZipFile(snapshot) as package:
                    package.extract("archive.db", work)
                _copy_database(work / "archive.db", DB_PATH)
                _write_rows(DB_PATH, preserved)
            finally:
                shutil.rmtree(work, ignore_errors=True)
        except Exception as rollback_error:
            raise RestoreError(f"Restore failed AND automatic rollback failed ({rollback_error}). "
                               f"Your pre-restore snapshot is at {snapshot}") from exc
        raise RestoreError(f"Restore failed and your previous archive was put back: {exc}") from exc
    finally:
        staged.unlink(missing_ok=True)
    return {"status": "restored", "restored": expected, "safety_snapshot": str(snapshot)}
