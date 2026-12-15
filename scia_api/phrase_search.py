"""Literal message evidence across the SQLite stores. Never combine words across turns."""
import re
from itertools import chain

import archive_store
import tenant_archive_store


def literal(query):
    query = (query or "").strip()
    if len(query) > 2 and query.startswith('"') and query.endswith('"'):
        return query[1:-1].strip()
    return ""


def find(runtime, workspace, phrase, *, platform="", allowed_ids=None):
    if not phrase or (allowed_ids is not None and not allowed_ids):
        return []
    pattern = re.compile(re.escape(phrase), re.IGNORECASE)
    found = {}
    stores = [(runtime.repo.db.connect, "", True)]
    if runtime.legacy_data_bridge:
        hosted = workspace != "local"
        store = tenant_archive_store if hosted else archive_store
        stores.append((store._connect, "tenant_" if hosted else "", hosted))
    for index, (connect, prefix, scoped) in enumerate(stores):
        with connect() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                              (prefix + "messages",)).fetchone():
                continue
            scope = " AND c.workspace_id=m.workspace_id AND m.workspace_id=?" if scoped else ""
            params = [workspace] if scoped else []
            if platform:
                scope += " AND lower(c.platform)=?"
                params.append(platform.lower())
            db.create_function("sr_phrase_pos", 1, lambda text: (
                match.start() + 1 if (match := pattern.search(text or "")) else 0))
            rows = db.execute(f"""SELECT c.id,c.platform,c.title,c.created_at,c.updated_at,c.message_count,
                    m.id AS mid,m.ordinal,m.role,m.content,m.created_at AS message_date
                FROM {prefix}messages m JOIN {prefix}conversations c ON c.id=m.conversation_id
                WHERE 1=1 {scope} AND sr_phrase_pos(m.content)>0""", params)
            extra = ()
            if index and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='thread_paths'").fetchone():
                # Recovery never alters the original messages table. Search its additional turns too.
                extra_scope = " AND c.workspace_id=p.workspace_id" if scoped else ""
                if platform:
                    extra_scope += " AND lower(c.platform)=?"
                extra = db.execute(f"""SELECT c.id,c.platform,c.title,c.created_at,c.updated_at,c.message_count,
                          json_extract(j.value,'$.id') mid,json_extract(j.value,'$.ordinal') ordinal,
                          json_extract(j.value,'$.role') role,json_extract(j.value,'$.content') content,
                          json_extract(j.value,'$.created_at') message_date
                      FROM thread_paths p JOIN {prefix}conversations c ON c.id=p.conversation_id
                      JOIN json_each(p.graph,'$.supplemental') j
                      WHERE p.workspace_id=? {extra_scope} AND sr_phrase_pos(json_extract(j.value,'$.content'))>0""",
                      [workspace] + ([platform.lower()] if platform else []))
            for row in chain(rows, extra):
                cid = row["id"]
                if allowed_ids is not None and cid not in allowed_ids:
                    continue
                previous = found.get(cid)
                if previous and previous["match_ordinal"] <= row["ordinal"]:
                    continue
                body = row["content"]
                hit = pattern.search(body)
                excerpt = body[max(0, hit.start()-120):hit.end()+260]
                found[cid] = dict(id=cid, conversation_id=cid, title=row["title"],
                                  created_at=row["created_at"], updated_at=row["updated_at"],
                                  platform=row["platform"], message_count=row["message_count"],
                                  preview=excerpt, snippet=excerpt, match_message_id=row["mid"],
                                  match_ordinal=row["ordinal"], match_role=row["role"],
                                  match_date=row["message_date"], match_kind="literal_message")
    return list(found.values())
