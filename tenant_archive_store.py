"""Workspace-scoped archive persistence for hosted Seed Reflections runtimes."""
import base64, hashlib, hmac, itertools, json, mimetypes, re, shutil, sqlite3, tempfile, uuid, zipfile
from contextlib import contextmanager
from pathlib import Path
import thread_paths

from archive_store import DB_PATH, _messages, _now, _platform, _source_id, _timestamp, iter_json_array
from scia_store.title_clean import clean_conversation_title
from workspace_store import load_workspace, save_workspace, save_workspace_in_transaction


@contextmanager
def _connect():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        yield db
        db.commit()
    finally:
        db.close()


def initialize():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as db:
        thread_paths.initialize(db)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS tenant_imports(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, filename TEXT NOT NULL,
          platform TEXT NOT NULL, sha256 TEXT NOT NULL, conversation_count INTEGER NOT NULL,
          message_count INTEGER NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(workspace_id,sha256));
        CREATE TABLE IF NOT EXISTS tenant_conversations(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, import_id TEXT NOT NULL,
          source_id TEXT NOT NULL, platform TEXT NOT NULL, title TEXT NOT NULL,
          snippet TEXT NOT NULL, created_at TEXT, updated_at TEXT,
          message_count INTEGER NOT NULL, raw_json TEXT NOT NULL,
          analysis_status TEXT NOT NULL DEFAULT 'not_analyzed',
          UNIQUE(workspace_id,platform,source_id));
        CREATE INDEX IF NOT EXISTS tenant_conversations_workspace
          ON tenant_conversations(workspace_id,updated_at);
        CREATE INDEX IF NOT EXISTS tenant_conversations_list_cov
          ON tenant_conversations(workspace_id,updated_at DESC,created_at DESC,id,import_id,source_id,platform,title,snippet,message_count,analysis_status);
        CREATE TABLE IF NOT EXISTS tenant_messages(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
          source_id TEXT, parent_source_id TEXT, ordinal INTEGER NOT NULL,
          role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT);
        CREATE INDEX IF NOT EXISTS tenant_messages_conversation
          ON tenant_messages(workspace_id,conversation_id,ordinal);
        CREATE TABLE IF NOT EXISTS tenant_candidates(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
          message_id TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
          interpretation TEXT NOT NULL, confidence REAL NOT NULL, rationale TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', reviewed_at TEXT, created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS tenant_candidates_review
          ON tenant_candidates(workspace_id,status,created_at);
        CREATE TABLE IF NOT EXISTS tenant_import_jobs(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, filename TEXT NOT NULL,
          status TEXT NOT NULL, stage TEXT NOT NULL, progress INTEGER NOT NULL,
          result_json TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tenant_analysis_jobs(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, status TEXT NOT NULL,
          total INTEGER NOT NULL, processed INTEGER NOT NULL, candidates_created INTEGER NOT NULL,
          error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tenant_candidate_links(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, left_candidate_id TEXT NOT NULL,
          right_candidate_id TEXT NOT NULL, shared_terms_json TEXT NOT NULL, score REAL NOT NULL,
          status TEXT NOT NULL, created_at TEXT NOT NULL, reviewed_at TEXT);
        CREATE INDEX IF NOT EXISTS tenant_links_review ON tenant_candidate_links(workspace_id,status,created_at);
        CREATE TABLE IF NOT EXISTS tenant_source_files(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, import_id TEXT NOT NULL,
          filename TEXT NOT NULL, media_type TEXT NOT NULL, sha256 TEXT NOT NULL,
          byte_count INTEGER NOT NULL, source_path TEXT NOT NULL, coverage_json TEXT NOT NULL,
          created_at TEXT NOT NULL, UNIQUE(workspace_id,sha256));
        CREATE TABLE IF NOT EXISTS tenant_bulk_review_batches(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, action TEXT NOT NULL,
          scope TEXT NOT NULL, items_json TEXT NOT NULL, created_at TEXT NOT NULL, undone_at TEXT);
        """)
        cand_cols = {row[1] for row in db.execute("PRAGMA table_info(tenant_candidates)")}
        if "extraction_method" not in cand_cols:
            db.execute("ALTER TABLE tenant_candidates ADD COLUMN extraction_method TEXT NOT NULL DEFAULT 'evidence_rules_v1'")
        if "source_quote" not in cand_cols:
            db.execute("ALTER TABLE tenant_candidates ADD COLUMN source_quote TEXT")


_SECONDARY_CAPTURE_PREFIXES = ("ext-", "pdf-", "md-")


def _cleanup_superseded_clipper_stub(db, workspace_id, item_platform, source_id, new_msg_count):
    """Remove smaller secondary captures (`ext-`/`pdf-`/`md-<platform>-<id>`) once a fuller canonical export arrives."""
    sid_str = str(source_id or "")
    if not sid_str or any(sid_str.startswith(p) for p in _SECONDARY_CAPTURE_PREFIXES):
        return
    for kind_prefix in _SECONDARY_CAPTURE_PREFIXES:
        stub_source_id = f"{kind_prefix}{item_platform}-{sid_str}"
        stub = db.execute(
            "SELECT id, message_count FROM tenant_conversations WHERE workspace_id=? AND platform=? AND source_id=?",
            (workspace_id, item_platform, stub_source_id),
        ).fetchone()
        if stub and int(stub["message_count"] or 0) <= int(new_msg_count or 0):
            db.execute("DELETE FROM tenant_messages WHERE workspace_id=? AND conversation_id=?", (workspace_id, stub["id"]))
            db.execute("DELETE FROM tenant_candidates WHERE workspace_id=? AND conversation_id=?", (workspace_id, stub["id"]))
            db.execute("DELETE FROM tenant_conversations WHERE id=? AND workspace_id=?", (stub["id"], workspace_id))


def _existing_fuller_canonical_for_clip(db, workspace_id, item_platform, source_id, clip_msg_count):
    """If a secondary capture (`ext-`/`pdf-`/`md-<platform>-<id>`) has <= messages than an already-imported canonical export, return the canonical row."""
    sid_str = str(source_id or "")
    if not sid_str:
        return None
    canonical_source_id = ""
    for kind_prefix in _SECONDARY_CAPTURE_PREFIXES:
        full_prefix = f"{kind_prefix}{item_platform}-"
        if sid_str.startswith(full_prefix):
            canonical_source_id = sid_str[len(full_prefix):]
            break
    if not canonical_source_id:
        return None
    canon = db.execute(
        "SELECT id, source_id, title, snippet, message_count, platform, import_id FROM tenant_conversations WHERE workspace_id=? AND platform=? AND source_id=?",
        (workspace_id, item_platform, canonical_source_id),
    ).fetchone()
    if canon and int(canon["message_count"] or 0) >= int(clip_msg_count or 0):
        return canon
    return None


def import_json(workspace_id, content, filename="export.json", skip_work_package_index=False):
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
        prior = db.execute("SELECT * FROM tenant_imports WHERE workspace_id=? AND sha256=?", (workspace_id, digest)).fetchone()
        if prior:
            return {"import_id": prior["id"], "platform": prior["platform"],
                    "conversations": prior["conversation_count"], "messages": prior["message_count"],
                    "message_count": prior["message_count"], "duplicate": True}
        import_id = uuid.uuid4().hex
        normalized, message_total, pending_wp = [], 0, []
        db.execute("INSERT INTO tenant_imports VALUES(?,?,?,?,?,?,?,?)",
                   (import_id, workspace_id, Path(filename).name, platform, digest, 0, 0, _now()))
        for index, raw in enumerate(data):
            if not isinstance(raw, dict):
                continue
            source_id = _source_id(raw, index)
            raw_title = str(raw.get("title") or raw.get("name") or raw.get("subject") or "")
            item_platform = _platform([raw], filename) if (raw.get("source_platform") or raw.get("platform")) else platform
            messages = _messages(raw, source_id)
            fuller_canon = _existing_fuller_canonical_for_clip(db, workspace_id, item_platform, source_id, len(messages))
            if fuller_canon is not None:
                message_total += int(fuller_canon["message_count"] or 0)
                normalized.append({"id": fuller_canon["id"], "source_id": fuller_canon["source_id"], "title": fuller_canon["title"],
                                   "snippet": fuller_canon["snippet"], "depth": int(fuller_canon["message_count"] or 0),
                                   "platform": fuller_canon["platform"], "import_id": fuller_canon["import_id"]})
                continue
            existing = db.execute("SELECT id FROM tenant_conversations WHERE workspace_id=? AND platform=? AND source_id=?",
                                  (workspace_id, item_platform, source_id)).fetchone()
            conversation_id = existing["id"] if existing else uuid.uuid4().hex
            snippet = " ".join(next((m["content"] for m in messages if m["role"].lower() in {"user","human","customer"}), "").split())[:240]
            title = clean_conversation_title(raw_title, messages=messages, snippet=snippet, platform=item_platform, fallback_index=index + 1)
            values = (import_id, title, snippet, _timestamp(raw.get("create_time") or raw.get("created_at")),
                      _timestamp(raw.get("update_time") or raw.get("updated_at")), len(messages),
                      json.dumps(raw, ensure_ascii=False, sort_keys=True), conversation_id, workspace_id)
            if existing:
                db.execute("DELETE FROM tenant_messages WHERE workspace_id=? AND conversation_id=?", (workspace_id, conversation_id))
                db.execute("DELETE FROM tenant_candidates WHERE workspace_id=? AND conversation_id=?", (workspace_id, conversation_id))
                db.execute("UPDATE tenant_conversations SET import_id=?,title=?,snippet=?,created_at=?,updated_at=?,message_count=?,raw_json=?,analysis_status='not_analyzed' WHERE id=? AND workspace_id=?", values)
            else:
                db.execute("INSERT INTO tenant_conversations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (conversation_id, workspace_id, import_id, source_id, item_platform, title, snippet,
                            values[3], values[4], len(messages), values[6], "not_analyzed"))
            for message in messages:
                db.execute("INSERT INTO tenant_messages VALUES(?,?,?,?,?,?,?,?,?)",
                           (uuid.uuid4().hex, workspace_id, conversation_id, message["source_id"], message["parent_source_id"],
                            message["ordinal"], message["role"], message["content"], message["created_at"]))
            _cleanup_superseded_clipper_stub(db, workspace_id, item_platform, source_id, len(messages))
            message_total += len(messages)
            thread_paths.record(db, workspace_id, conversation_id, raw, messages)
            if not skip_work_package_index:
                pending_wp.append((conversation_id, raw, messages))
            normalized.append({"id": conversation_id, "source_id": source_id, "title": title, "snippet": snippet,
                               "depth": len(messages), "platform": item_platform, "import_id": import_id})
        db.execute("UPDATE tenant_imports SET conversation_count=?,message_count=? WHERE id=? AND workspace_id=?",
                   (len(normalized), message_total, import_id, workspace_id))
    if pending_wp and not skip_work_package_index:
        try:
            import work_package_store
            work_package_store.initialize()
            with work_package_store._connect() as wp_db:
                for wp_cid, wp_raw, wp_msgs in pending_wp:
                    work_package_store.index_conversation_attachments(workspace_id, wp_cid, wp_raw, wp_msgs, source_origin="export_json", db=wp_db)
        except Exception:
            pass
    return {"import_id": import_id, "platform": platform, "conversations": len(normalized),
            "messages": message_total, "message_count": message_total, "items": normalized, "duplicate": False}


def overview(workspace_id):
    initialize()
    with _connect() as db:
        result = {}
        for key, table in (("imports","tenant_imports"),("conversations","tenant_conversations"),("messages","tenant_messages")):
            result[key] = db.execute(f"SELECT COUNT(*) FROM {table} WHERE workspace_id=?", (workspace_id,)).fetchone()[0]
        result["pending"] = db.execute("SELECT COUNT(*) FROM tenant_candidates WHERE workspace_id=? AND status='pending'", (workspace_id,)).fetchone()[0]
        result["mapped"] = db.execute("SELECT COUNT(*) FROM tenant_conversations WHERE workspace_id=? AND analysis_status='analyzed'",(workspace_id,)).fetchone()[0]
        result["unmapped"] = result["conversations"]-result["mapped"]
    return result


def source_coverage(workspace_id):
    initialize()
    with _connect() as db:
        rows=db.execute("""SELECT LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown')) provider,
          COUNT(DISTINCT c.import_id) imports, COUNT(*) conversations,
          COALESCE(SUM(c.message_count),0) messages,
          SUM(CASE WHEN c.message_count=0 THEN 1 ELSE 0 END) unreadable,
          SUM(CASE WHEN c.analysis_status='analyzed' THEN 1 ELSE 0 END) analyzed,
          MAX(COALESCE(c.updated_at,c.created_at,i.created_at)) last_activity
          FROM tenant_conversations c LEFT JOIN tenant_imports i
            ON i.id=c.import_id AND i.workspace_id=c.workspace_id
          WHERE c.workspace_id=?
          GROUP BY LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))
          ORDER BY conversations DESC,provider""",(workspace_id,)).fetchall()
        pending={row[0]:row[1] for row in db.execute("""SELECT LOWER(COALESCE(NULLIF(TRIM(v.platform),''),'unknown')),COUNT(*)
          FROM tenant_candidates k JOIN tenant_conversations v ON v.id=k.conversation_id AND v.workspace_id=k.workspace_id
          WHERE k.workspace_id=? AND k.status='pending' GROUP BY 1""",(workspace_id,))}
    result=[dict(row) for row in rows]
    for item in result: item["pending"]=pending.get(item["provider"],0)
    return result


def usage(workspace_id):
    initialize()
    with _connect() as db:
        source_bytes=int(db.execute("SELECT COALESCE(SUM(byte_count),0) FROM tenant_source_files WHERE workspace_id=?",(workspace_id,)).fetchone()[0] or 0)
        conversations=db.execute("SELECT COUNT(*) FROM tenant_conversations WHERE workspace_id=?",(workspace_id,)).fetchone()[0]
        analysis_jobs=db.execute("SELECT COUNT(*) FROM tenant_analysis_jobs WHERE workspace_id=?",(workspace_id,)).fetchone()[0]
    import work_package_store
    attachment_blob_bytes = int(work_package_store.workspace_blob_bytes(workspace_id))
    return {
        "source_bytes": source_bytes,
        "attachment_blob_bytes": attachment_blob_bytes,
        "total_storage_bytes": source_bytes + attachment_blob_bytes,
        "conversations": conversations,
        "analysis_jobs": analysis_jobs,
    }


_TENANT_CONV_META_COLS = (
    "id, workspace_id, import_id, source_id, platform, title, snippet, "
    "created_at, updated_at, message_count, analysis_status"
)
_TENANT_CONV_META_COLS_C = (
    "c.id, c.workspace_id, c.import_id, c.source_id, c.platform, c.title, c.snippet, "
    "c.created_at, c.updated_at, c.message_count, c.analysis_status"
)


def list_conversations(workspace_id, query="", limit=500, offset=0, platform=""):
    initialize()
    plat = str(platform or "").strip().lower()
    plat_clause = " AND LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))=?" if plat else ""
    plat_clause_plain = " AND LOWER(COALESCE(NULLIF(TRIM(platform),''),'unknown'))=?" if plat else ""
    with _connect() as db:
        if query.strip():
            tokens = [t for t in re.findall(r"[A-Za-z0-9_-]{2,}", query.strip())][:6]
            if len(tokens) > 1:
                clauses = []
                params = [workspace_id]
                for tok in tokens:
                    like_t = f"%{tok}%"
                    clauses.append("(c.title LIKE ? OR EXISTS (SELECT 1 FROM tenant_messages m WHERE m.conversation_id=c.id AND m.workspace_id=c.workspace_id AND m.content LIKE ?))")
                    params.extend([like_t, like_t])
                if plat:
                    clauses.append("LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))=?")
                    params.append(plat)
                rows = db.execute(
                    f"""SELECT {_TENANT_CONV_META_COLS_C} FROM tenant_conversations c
                        WHERE c.workspace_id=? AND {' AND '.join(clauses)}
                        ORDER BY c.updated_at DESC, c.created_at DESC LIMIT ? OFFSET ?""",
                    tuple(params + [limit, offset]),
                ).fetchall()
            else:
                like = f"%{query.strip()}%"
                args = [workspace_id, like, like] + ([plat] if plat else []) + [limit, offset]
                rows = db.execute(f"""SELECT DISTINCT {_TENANT_CONV_META_COLS_C} FROM tenant_conversations c LEFT JOIN tenant_messages m
                  ON m.conversation_id=c.id AND m.workspace_id=c.workspace_id
                  WHERE c.workspace_id=? AND (c.title LIKE ? OR m.content LIKE ?){plat_clause}
                  ORDER BY c.updated_at DESC, c.created_at DESC LIMIT ? OFFSET ?""", tuple(args)).fetchall()
        else:
            args = [workspace_id] + ([plat] if plat else []) + [limit, offset]
            rows = db.execute(f"SELECT {_TENANT_CONV_META_COLS} FROM tenant_conversations WHERE workspace_id=?{plat_clause_plain} ORDER BY updated_at DESC, created_at DESC LIMIT ? OFFSET ?", tuple(args)).fetchall()
    return [dict(row) for row in rows]


def count_conversations(workspace_id, query="", platform=""):
    initialize()
    plat = str(platform or "").strip().lower()
    plat_clause = " AND LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))=?" if plat else ""
    plat_clause_plain = " AND LOWER(COALESCE(NULLIF(TRIM(platform),''),'unknown'))=?" if plat else ""
    with _connect() as db:
        if query.strip():
            tokens = [t for t in re.findall(r"[A-Za-z0-9_-]{2,}", query.strip())][:6]
            if len(tokens) > 1:
                clauses = []
                params = [workspace_id]
                for tok in tokens:
                    like_t = f"%{tok}%"
                    clauses.append("(c.title LIKE ? OR EXISTS (SELECT 1 FROM tenant_messages m WHERE m.conversation_id=c.id AND m.workspace_id=c.workspace_id AND m.content LIKE ?))")
                    params.extend([like_t, like_t])
                if plat:
                    clauses.append("LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown'))=?")
                    params.append(plat)
                return db.execute(
                    f"SELECT COUNT(*) FROM tenant_conversations c WHERE c.workspace_id=? AND {' AND '.join(clauses)}",
                    tuple(params),
                ).fetchone()[0]
            like=f"%{query.strip()}%"
            args = [workspace_id, like, like] + ([plat] if plat else [])
            return db.execute(f"""SELECT COUNT(DISTINCT c.id) FROM tenant_conversations c LEFT JOIN tenant_messages m
              ON m.conversation_id=c.id AND m.workspace_id=c.workspace_id
              WHERE c.workspace_id=? AND (c.title LIKE ? OR m.content LIKE ?){plat_clause}""", tuple(args)).fetchone()[0]
        args = [workspace_id] + ([plat] if plat else [])
        return db.execute(f"SELECT COUNT(*) FROM tenant_conversations WHERE workspace_id=?{plat_clause_plain}", tuple(args)).fetchone()[0]


def get_conversation_messages_page(workspace_id, conversation_id, offset=0, limit=60, around_message_id=None, branch=None):
    initialize()
    lim = max(1, min(int(limit or 60), 250))
    with _connect() as db:
        row = db.execute(f"SELECT {_TENANT_CONV_META_COLS} FROM tenant_conversations WHERE id=? AND workspace_id=?", (conversation_id, workspace_id)).fetchone()
        if not row:
            return None
        projected = thread_paths.page(db, workspace_id, conversation_id, row, offset, lim, around_message_id, branch, hosted=True)
        if projected is not None:
            return projected
        total = int(db.execute("SELECT COUNT(*) FROM tenant_messages WHERE conversation_id=? AND workspace_id=?", (conversation_id, workspace_id)).fetchone()[0])
        off = max(0, int(offset or 0))
        if around_message_id:
            hit = db.execute("SELECT ordinal FROM tenant_messages WHERE id=? AND conversation_id=? AND workspace_id=?", (str(around_message_id), conversation_id, workspace_id)).fetchone()
            if hit is not None:
                off = max(0, int(hit["ordinal"]) - lim // 2)
        msgs = db.execute(
            "SELECT * FROM tenant_messages WHERE conversation_id=? AND workspace_id=? ORDER BY ordinal LIMIT ? OFFSET ?",
            (conversation_id, workspace_id, lim, off),
        ).fetchall()
    items = [dict(m) for m in msgs]
    return {
        "conversation": dict(row),
        "messages": items,
        "total_messages": total,
        "offset": off,
        "limit": lim,
        "has_prev": off > 0,
        "has_next": (off + len(items)) < total,
    }


def get_conversation(workspace_id, conversation_id):
    initialize()
    with _connect() as db:
        row = db.execute(f"SELECT {_TENANT_CONV_META_COLS} FROM tenant_conversations WHERE id=? AND workspace_id=?", (conversation_id, workspace_id)).fetchone()
        if not row:
            return None
        messages = db.execute("SELECT * FROM tenant_messages WHERE conversation_id=? AND workspace_id=? ORDER BY ordinal", (conversation_id, workspace_id)).fetchall()
        return thread_paths.full(db, workspace_id, conversation_id, row, messages)


def analyze(workspace_id, conversation_id):
    """Phrase-rule analysis using the same detector as local mode.

    Like local mode, a conversation that already has candidates is preserved as-is:
    re-analysis never recreates items the user already reviewed or dismissed."""
    from archive_store import detect_candidates
    detail = get_conversation(workspace_id, conversation_id)
    if not detail:
        raise KeyError("Conversation not found")
    created = 0
    with _connect() as db:
        existing = db.execute("SELECT COUNT(*) FROM tenant_candidates WHERE workspace_id=? AND conversation_id=?", (workspace_id, conversation_id)).fetchone()[0]
        if existing:
            db.execute("UPDATE tenant_conversations SET analysis_status='analyzed' WHERE id=? AND workspace_id=?", (conversation_id, workspace_id))
            return {"conversation_id": conversation_id, "candidates_created": 0, "existing": existing, "abstained": False}
        seen = set()
        for message in detail["messages"]:
            for found in detect_candidates(message["role"], message["content"], seen):
                db.execute(
                    """INSERT INTO tenant_candidates
                       (id, workspace_id, conversation_id, message_id, kind, title, interpretation,
                        confidence, rationale, status, reviewed_at, created_at, extraction_method, source_quote)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (uuid.uuid4().hex, workspace_id, conversation_id, message["id"], found["kind"], found["title"], found["interpretation"],
                     found["confidence"], found["rationale"], "pending", None, _now(), "evidence_rules_v1", found.get("excerpt")),
                )
                created += 1
        db.execute("UPDATE tenant_conversations SET analysis_status='analyzed' WHERE id=? AND workspace_id=?", (conversation_id, workspace_id))
    return {"conversation_id": conversation_id, "candidates_created": created, "existing": 0, "abstained": created == 0}


def insert_ai_candidates(workspace_id, conversation_id, findings, model_label):
    """Persist verified AI architectural findings as pending review candidates (never auto-accepted)."""
    initialize()
    method_tag = f"ai_architectural:{str(model_label or 'ai').strip()}"
    created = 0
    skipped = 0
    with _connect() as db:
        existing_titles = {
            re.sub(r"\s+", " ", str(row[0] or "").strip().lower())
            for row in db.execute(
                "SELECT title FROM tenant_candidates WHERE workspace_id=? AND conversation_id=?",
                (workspace_id, conversation_id),
            )
        }
        now = _now()
        for item in findings:
            norm = re.sub(r"\s+", " ", str(item.get("title") or "").strip().lower())
            if not norm or norm in existing_titles:
                skipped += 1
                continue
            existing_titles.add(norm)
            db.execute(
                """INSERT INTO tenant_candidates
                   (id, workspace_id, conversation_id, message_id, kind, title, interpretation,
                    confidence, rationale, status, reviewed_at, created_at, extraction_method, source_quote)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    uuid.uuid4().hex,
                    workspace_id,
                    conversation_id,
                    str(item["message_id"]),
                    str(item.get("kind") or "idea"),
                    str(item["title"])[:240],
                    str(item["interpretation"])[:2000],
                    float(item.get("confidence") or 0.8),
                    str(item.get("rationale") or f"AI architectural analysis ({model_label})"),
                    "pending",
                    None,
                    now,
                    method_tag,
                    str(item.get("quote") or "")[:600] or None,
                ),
            )
            created += 1
        db.execute(
            "UPDATE tenant_conversations SET analysis_status='analyzed' WHERE id=? AND workspace_id=?",
            (conversation_id, workspace_id),
        )
    return {"conversation_id": conversation_id, "created": created, "skipped_duplicates": skipped, "method": method_tag}


def list_conversations_needing_ai_map(workspace_id, limit=5):
    """Return substantive conversations that do not yet have AI architectural findings."""
    initialize()
    lim = max(1, min(int(limit or 5), 25))
    with _connect() as db:
        rows = db.execute(
            """SELECT v.id FROM tenant_conversations v
               WHERE v.workspace_id=? AND v.message_count >= 2
                 AND NOT EXISTS (
                   SELECT 1 FROM tenant_candidates c
                   WHERE c.workspace_id=v.workspace_id
                     AND c.conversation_id=v.id
                     AND c.extraction_method LIKE 'ai_architectural%'
                 )
               ORDER BY v.message_count DESC, COALESCE(v.updated_at, v.created_at) DESC
               LIMIT ?""",
            (workspace_id, lim),
        ).fetchall()
    return [row[0] for row in rows]


CANDIDATE_STATUSES = ("pending", "deferred", "accepted", "rejected")


def _candidate_filter(workspace_id, status, kind=None, platform=None, query=None, method=None):
    clauses, params = ["c.workspace_id=?", "c.status=?"], [workspace_id, status]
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


def list_candidates(workspace_id, status="pending", limit=250, offset=0, kind=None, platform=None, query=None, sort="newest", method=None):
    """Page through candidates; ``limit=None`` returns all (internal callers only)."""
    initialize()
    where, params = _candidate_filter(workspace_id, status, kind, platform, query, method=method)
    order = {"confidence": "c.confidence DESC,c.id", "oldest": "c.created_at ASC,c.id",
             "reviewed": "c.reviewed_at DESC,c.id"}.get(sort, "c.created_at DESC,c.id")
    paging = "" if limit is None else " LIMIT ? OFFSET ?"
    arguments = tuple(params) if limit is None else (*params, max(1,min(int(limit),1000)), max(0,int(offset)))
    with _connect() as db:
        rows = db.execute(f"""SELECT c.*,m.content excerpt,m.ordinal message_ordinal,v.title conversation_title,v.platform
          FROM tenant_candidates c JOIN tenant_messages m ON m.id=c.message_id AND m.workspace_id=c.workspace_id
          JOIN tenant_conversations v ON v.id=c.conversation_id AND v.workspace_id=c.workspace_id
          WHERE {where} ORDER BY {order}""" + paging, arguments).fetchall()
    return [dict(row) for row in rows]


def count_candidates(workspace_id, status="pending", kind=None, platform=None, query=None, method=None):
    initialize()
    where, params = _candidate_filter(workspace_id, status, kind, platform, query, method=method)
    with _connect() as db:
        return db.execute(f"""SELECT COUNT(*) FROM tenant_candidates c JOIN tenant_conversations v
          ON v.id=c.conversation_id AND v.workspace_id=c.workspace_id WHERE {where}""", params).fetchone()[0]


def candidate_facets(workspace_id, status="pending"):
    initialize()
    with _connect() as db:
        statuses={row[0]:row[1] for row in db.execute("SELECT status,COUNT(*) FROM tenant_candidates WHERE workspace_id=? GROUP BY status",(workspace_id,))}
        kinds={row[0]:row[1] for row in db.execute("SELECT kind,COUNT(*) FROM tenant_candidates WHERE workspace_id=? AND status=? GROUP BY kind",(workspace_id,status))}
        sources={row[0]:row[1] for row in db.execute("""SELECT LOWER(COALESCE(NULLIF(TRIM(v.platform),''),'unknown')),COUNT(*)
          FROM tenant_candidates c JOIN tenant_conversations v ON v.id=c.conversation_id AND v.workspace_id=c.workspace_id
          WHERE c.workspace_id=? AND c.status=? GROUP BY 1""",(workspace_id,status))}
    return {"statuses":{name:statuses.get(name,0) for name in CANDIDATE_STATUSES},"kinds":kinds,"sources":sources}


def get_candidate_detail(workspace_id, candidate_id, window=2):
    initialize(); window=max(0,min(int(window),6))
    with _connect() as db:
        row=db.execute("""SELECT c.*,v.title conversation_title,v.platform,v.created_at conversation_created_at,
          m.ordinal message_ordinal,m.content excerpt FROM tenant_candidates c
          JOIN tenant_conversations v ON v.id=c.conversation_id AND v.workspace_id=c.workspace_id
          JOIN tenant_messages m ON m.id=c.message_id AND m.workspace_id=c.workspace_id
          WHERE c.id=? AND c.workspace_id=?""",(candidate_id,workspace_id)).fetchone()
        if not row: return None
        ordinal=row["message_ordinal"]
        context=db.execute("""SELECT id,role,content,ordinal FROM tenant_messages WHERE workspace_id=? AND conversation_id=?
          AND ordinal BETWEEN ? AND ? ORDER BY ordinal""",(workspace_id,row["conversation_id"],ordinal-window,ordinal+window)).fetchall()
        total=db.execute("SELECT COUNT(*) FROM tenant_messages WHERE workspace_id=? AND conversation_id=?",(workspace_id,row["conversation_id"])).fetchone()[0]
        try:
            related=db.execute("""SELECT COUNT(*) FROM tenant_candidate_links WHERE workspace_id=? AND status='pending'
              AND (left_candidate_id=? OR right_candidate_id=?)""",(workspace_id,candidate_id,candidate_id)).fetchone()[0]
        except Exception: related=0
    row_dict = dict(row)
    return {"candidate":row_dict,"context":[dict(item)|{"is_source":item["id"]==row["message_id"]} for item in context],
            "message_total":total,"related_suggestions":related,"method":row_dict.get("extraction_method") or "evidence_rules_v1"}


def review(workspace_id, candidate_id, action):
    """accept / defer / reject from pending or deferred; reopen returns a deferred or rejected item to pending."""
    mapped = {"accept":"accepted", "reject":"rejected", "defer":"deferred", "reopen":"pending"}
    if action not in mapped:
        raise ValueError("Action must be accept, reject, defer, or reopen")
    allowed = ("deferred", "rejected") if action == "reopen" else ("pending", "deferred")
    with _connect() as db:
        candidate = db.execute("SELECT * FROM tenant_candidates WHERE id=? AND workspace_id=?", (candidate_id, workspace_id)).fetchone()
        if not candidate or candidate["status"] not in allowed:
            raise KeyError("Candidate not found in a reviewable state")
        db.execute("UPDATE tenant_candidates SET status=?,reviewed_at=? WHERE id=? AND workspace_id=?",
                   (mapped[action], None if action == "reopen" else _now(), candidate_id, workspace_id))
    result = dict(candidate)
    result["status"] = mapped[action]
    return result


def bulk_review_preview(workspace_id, scope="rule_based", kind=None, platform=None, query=None):
    """Read-only preview of what bulk_review(action='reject') would dismiss and what AI items remain untouched."""
    initialize()
    if scope not in {"rule_based", "all_pending", "filtered"}:
        raise ValueError("Bulk review scope must be rule_based, all_pending, or filtered")
    clauses = ["workspace_id=?"]
    params = [workspace_id]
    clauses.append("status='pending'" if scope == "all_pending" else "status IN ('pending','deferred')")
    if scope == "rule_based":
        clauses.append("(extraction_method IS NULL OR extraction_method NOT LIKE 'ai_architectural%')")
    if kind:
        clauses.append("kind=?"); params.append(kind)
    if platform:
        clauses.append("conversation_id IN (SELECT id FROM tenant_conversations WHERE workspace_id=? AND LOWER(COALESCE(NULLIF(TRIM(platform),''),'unknown'))=?)")
        params.extend([workspace_id, str(platform).lower()])
    if query and str(query).strip():
        like = f"%{str(query).strip()}%"
        clauses.append("(title LIKE ? OR interpretation LIKE ?)"); params.extend([like, like])
    where_sql = " AND ".join(clauses)
    with _connect() as db:
        count = int(db.execute(f"SELECT COUNT(*) FROM tenant_candidates WHERE {where_sql}", params).fetchone()[0])
        ai_preserved = int(db.execute(
            "SELECT COUNT(*) FROM tenant_candidates WHERE workspace_id=? AND status IN ('pending','deferred') AND extraction_method LIKE 'ai_architectural%'",
            (workspace_id,),
        ).fetchone()[0])
        samples = [
            {"id": r["id"], "title": r["title"], "kind": r["kind"]}
            for r in db.execute(f"SELECT id, title, kind FROM tenant_candidates WHERE {where_sql} ORDER BY created_at DESC LIMIT 6", params).fetchall()
        ]
    return {"count": count, "ai_preserved_count": ai_preserved, "sample_items": samples, "scope": scope}


def undo_bulk_review(workspace_id, batch_id):
    """Restore ONLY the exact tenant candidates mutated by `batch_id` back to their recorded prior statuses."""
    initialize()
    bid = str(batch_id or "").strip()
    if not bid:
        raise ValueError("batch_id is required to undo a bulk review batch")
    mapped = {"reject": "rejected", "defer": "deferred"}
    with _connect() as db:
        row = db.execute(
            "SELECT * FROM tenant_bulk_review_batches WHERE id=? AND workspace_id=?",
            (bid, workspace_id),
        ).fetchone()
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
            cur = db.execute(
                "UPDATE tenant_candidates SET status=?,reviewed_at=? WHERE id=? AND workspace_id=? AND status=?",
                (prev_status, prev_reviewed_at, cid, workspace_id, expected_status),
            )
            restored += int(cur.rowcount or 0)
        db.execute(
            "UPDATE tenant_bulk_review_batches SET undone_at=? WHERE id=? AND workspace_id=?",
            (_now(), bid, workspace_id),
        )
    return {"updated": restored, "restored": restored, "batch_id": bid, "action": "undo"}


def bulk_review(workspace_id, action, scope="rule_based", kind=None, platform=None, query=None, batch_id=None):
    """Bulk-dismiss or defer tenant candidates (never bulk-accept); undo requires an explicit batch_id."""
    initialize()
    if action in {"undo", "reopen"}:
        if not str(batch_id or "").strip():
            raise ValueError("batch_id is required to undo a bulk review batch")
        return undo_bulk_review(workspace_id, batch_id)
    mapped = {"reject": "rejected", "defer": "deferred"}
    if action not in mapped:
        raise ValueError("Bulk review action must be reject, defer, or undo")
    if scope not in {"rule_based", "all_pending", "filtered"}:
        raise ValueError("Bulk review scope must be rule_based, all_pending, or filtered")

    clauses, params = ["workspace_id=?"], [workspace_id]
    if scope == "all_pending":
        clauses.append("status='pending'")
    else:
        clauses.append("status IN ('pending','deferred')")

    if scope == "rule_based":
        clauses.append("(extraction_method IS NULL OR extraction_method NOT LIKE 'ai_architectural%')")
    if kind:
        clauses.append("kind=?"); params.append(kind)
    if platform:
        clauses.append("conversation_id IN (SELECT id FROM tenant_conversations WHERE workspace_id=? AND LOWER(COALESCE(NULLIF(TRIM(platform),''),'unknown'))=?)")
        params.extend([workspace_id, str(platform).lower()])
    if query and str(query).strip():
        like = f"%{str(query).strip()}%"
        clauses.append("(title LIKE ? OR interpretation LIKE ?)"); params.extend([like, like])

    now = _now()
    where_sql = " AND ".join(clauses)
    with _connect() as db:
        rows = db.execute(
            f"SELECT id, status, reviewed_at FROM tenant_candidates WHERE {where_sql}",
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
            f"UPDATE tenant_candidates SET status=?,reviewed_at=? WHERE workspace_id=? AND id IN ({placeholders})",
            (mapped[action], now, workspace_id, *target_ids),
        )
        new_batch_id = uuid.uuid4().hex
        db.execute(
            "INSERT INTO tenant_bulk_review_batches(id,workspace_id,action,scope,items_json,created_at,undone_at) VALUES(?,?,?,?,?,?,NULL)",
            (new_batch_id, workspace_id, action, scope, json.dumps(snapshot), now),
        )
    return {"updated": len(snapshot), "action": action, "scope": scope, "batch_id": new_batch_id}


def create_import_job(workspace_id, filename):
    initialize(); job_id=uuid.uuid4().hex; now=_now()
    with _connect() as db:
        db.execute("INSERT INTO tenant_import_jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (job_id,workspace_id,Path(filename).name,"queued","queued",0,None,None,now,now))
    return {"id":job_id,"status":"queued","stage":"queued","progress":0}


def update_import_job(workspace_id, job_id, **changes):
    allowed={"status","stage","progress","result_json","error"}; fields=[]; values=[]
    for key,value in changes.items():
        if key in allowed:
            fields.append(f"{key}=?"); values.append(json.dumps(value) if key=="result_json" and value is not None else value)
    fields.append("updated_at=?"); values.append(_now()); values.extend([job_id,workspace_id])
    with _connect() as db:
        changed=db.execute(f"UPDATE tenant_import_jobs SET {','.join(fields)} WHERE id=? AND workspace_id=?",values).rowcount
    if not changed: raise KeyError("Import job not found")


def get_import_job(workspace_id, job_id):
    initialize()
    with _connect() as db: row=db.execute("SELECT * FROM tenant_import_jobs WHERE id=? AND workspace_id=?",(job_id,workspace_id)).fetchone()
    if not row: return None
    item=dict(row); item["result"]=json.loads(item.pop("result_json")) if item.get("result_json") else None
    return item


def list_import_jobs(workspace_id):
    initialize()
    with _connect() as db: rows=db.execute("SELECT * FROM tenant_import_jobs WHERE workspace_id=? ORDER BY created_at DESC LIMIT 100",(workspace_id,)).fetchall()
    return [get_import_job(workspace_id,row["id"]) for row in rows]


def import_document_path(workspace_id, path, filename, progress_cb=None):
    source=Path(path)
    suffix=Path(filename).suffix.lower()
    if suffix==".json":
        result=import_json_path(workspace_id,source,filename)
        from document_ingest import archive_coverage
        result["coverage"]=archive_coverage(result.get("items") or [])
        if not result["coverage"]["detected"]:
            result["coverage"]={"unit":"archive","detected":result["conversations"],"processed":result["conversations"],"unreadable":[],"status":"complete"}
        return result
    if suffix==".zip":
        import work_package_store
        wp_result=work_package_store.import_export_zip(workspace_id,source,filename,progress_cb=progress_cb)
        if wp_result is not None:
            return wp_result
    from archive_store import split_text_into_messages
    from document_ingest import extract_document
    raw_bytes=source.read_bytes()
    file_digest=hashlib.sha256(raw_bytes).hexdigest()
    doc_source_id=f"doc-{file_digest[:24]}"
    extracted=extract_document(raw_bytes,filename,progress_cb=progress_cb)
    chunks=split_text_into_messages(extracted["text"],max_chunk_chars=6000)
    messages=chunks if chunks else [{"role":"user","content":extracted["text"]}]
    payload=[{"id":doc_source_id,"title":Path(filename).stem,"created_at":_now(),
              "messages":messages}]
    result=import_json(workspace_id,json.dumps(payload,ensure_ascii=False),filename)
    result["coverage"]=extracted["coverage"]
    return result


def deduplicate_exact_duplicates(workspace_id, *, dry_run=True):
    """Identify (and when dry_run=False, remove) provably redundant duplicates in a workspace:
    1) Partial browser-clipper stubs (`ext-<platform>-<id>`) superseded by a fuller export `<id>`.
    2) Exact duplicate uploaded document copies (`generic` / `document_upload`) sharing title + content hash.
    Never removes distinct sessions that merely share a title.
    """
    initialize()
    remove_ids = []
    details = []
    with _connect() as db:
        rows = db.execute(
            "SELECT id, source_id, platform, title, message_count, created_at FROM tenant_conversations WHERE workspace_id=?",
            (workspace_id,),
        ).fetchall()
        by_plat_src = {(r["platform"], r["source_id"]): r for r in rows}

        # 1) Superseded secondary captures (ext-/pdf-/md-<platform>-<id>) covered by a fuller canonical export
        for r in rows:
            sid = str(r["source_id"] or "")
            plat = str(r["platform"] or "")
            for kind_prefix in _SECONDARY_CAPTURE_PREFIXES:
                prefix = f"{kind_prefix}{plat}-"
                if sid.startswith(prefix):
                    canon = by_plat_src.get((plat, sid[len(prefix):]))
                    if canon and int(canon["message_count"] or 0) >= int(r["message_count"] or 0):
                        remove_ids.append(r["id"])
                        details.append({
                            "id": r["id"],
                            "title": r["title"],
                            "platform": plat,
                            "reason": f"superseded_{kind_prefix.rstrip('-')}_capture",
                            "kept_id": canon["id"],
                        })
                    break

        # 2) Exact duplicate uploaded documents (identical normalized text hash + title)
        doc_groups = {}
        for r in rows:
            if r["id"] in remove_ids:
                continue
            if str(r["platform"] or "").lower() not in {"generic", "document_upload"}:
                continue
            msg_rows = db.execute(
                "SELECT content FROM tenant_messages WHERE workspace_id=? AND conversation_id=? ORDER BY ordinal ASC",
                (workspace_id, r["id"]),
            ).fetchall()
            joined = "\n".join(str(m["content"] or "").strip() for m in msg_rows).strip()
            content_hash = hashlib.sha256(" ".join(joined.split()).encode("utf-8")).hexdigest()
            key = (str(r["title"] or "").strip().lower(), content_hash)
            doc_groups.setdefault(key, []).append(r)

        for key, group in doc_groups.items():
            if len(group) <= 1:
                continue
            # Keep the copy with the most structured chunks/messages (newest created_at tie-breaker)
            group.sort(key=lambda item: (int(item["message_count"] or 0), str(item["created_at"] or "")), reverse=True)
            keeper = group[0]
            for dup in group[1:]:
                remove_ids.append(dup["id"])
                details.append({
                    "id": dup["id"],
                    "title": dup["title"],
                    "platform": dup["platform"],
                    "reason": "exact_duplicate_document",
                    "kept_id": keeper["id"],
                })

        if not dry_run and remove_ids:
            for cid in remove_ids:
                db.execute("DELETE FROM tenant_messages WHERE workspace_id=? AND conversation_id=?", (workspace_id, cid))
                db.execute("DELETE FROM tenant_candidates WHERE workspace_id=? AND conversation_id=?", (workspace_id, cid))
                db.execute("DELETE FROM tenant_conversations WHERE id=? AND workspace_id=?", (cid, workspace_id))

    return {
        "dry_run": bool(dry_run),
        "duplicate_count": len(remove_ids),
        "removed_count": 0 if dry_run else len(remove_ids),
        "items": details[:200],
    }


def preserve_source(workspace_id, import_id, staged_path, filename, coverage):
    initialize(); source=Path(staged_path); digest_builder=hashlib.sha256(); byte_count=0
    with source.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest_builder.update(chunk); byte_count+=len(chunk)
    digest=digest_builder.hexdigest(); source_id=uuid.uuid4().hex
    destination_dir=DB_PATH.parent/"tenant_sources"/workspace_id
    destination_dir.mkdir(parents=True,exist_ok=True)
    destination=destination_dir/f"{source_id}{Path(filename).suffix.lower()}"
    with _connect() as db:
        prior=db.execute("SELECT * FROM tenant_source_files WHERE workspace_id=? AND sha256=?",(workspace_id,digest)).fetchone()
        if prior: return dict(prior)
        shutil.copyfile(source,destination)
        media_type=mimetypes.guess_type(filename)[0] or "application/octet-stream"
        db.execute("INSERT INTO tenant_source_files VALUES(?,?,?,?,?,?,?,?,?,?)",(source_id,workspace_id,import_id,Path(filename).name,media_type,digest,byte_count,str(destination),json.dumps(coverage,ensure_ascii=False),_now()))
    return {"id":source_id,"workspace_id":workspace_id,"import_id":import_id,"filename":Path(filename).name,
            "media_type":media_type,"sha256":digest,"byte_count":byte_count,"source_path":str(destination),"coverage_json":json.dumps(coverage),"created_at":_now()}


def list_sources(workspace_id):
    initialize()
    with _connect() as db: rows=db.execute("SELECT * FROM tenant_source_files WHERE workspace_id=? ORDER BY created_at DESC",(workspace_id,)).fetchall()
    result=[]
    for row in rows:
        item=dict(row); item["coverage"]=json.loads(item.pop("coverage_json")); item.pop("source_path",None); result.append(item)
    return result


def list_imports(workspace_id, limit=50):
    initialize()
    with _connect() as db:
        rows=db.execute("""SELECT i.*,s.id source_file_id,s.media_type,s.byte_count,s.coverage_json
          FROM tenant_imports i LEFT JOIN tenant_source_files s ON s.import_id=i.id AND s.workspace_id=i.workspace_id
          WHERE i.workspace_id=? ORDER BY i.created_at DESC LIMIT ?""",
          (workspace_id, max(1, min(int(limit), 200)))).fetchall()
    result=[]
    for row in rows:
        item=dict(row)
        item["coverage"]=json.loads(item.pop("coverage_json") or "null")
        result.append(item)
    return result


def get_source(workspace_id,source_id,include_path=False):
    initialize()
    with _connect() as db: row=db.execute("SELECT * FROM tenant_source_files WHERE id=? AND workspace_id=?",(source_id,workspace_id)).fetchone()
    if not row: return None
    item=dict(row); item["coverage"]=json.loads(item.pop("coverage_json"))
    if not include_path: item.pop("source_path",None)
    return item


_BACKUP_TABLES=("tenant_imports","tenant_conversations","tenant_messages","tenant_candidates",
                "tenant_import_jobs","tenant_analysis_jobs","tenant_candidate_links")


def export_backup(workspace_id):
    initialize(); payload={"format":"seed-reflections-tenant-backup","version":1,"origin_workspace_id":workspace_id,"created_at":_now(),
                           "workspace":load_workspace(workspace_id=workspace_id),"tables":{},"sources":[]}
    with _connect() as db:
        for table in _BACKUP_TABLES:
            payload["tables"][table]=[dict(row) for row in db.execute(f"SELECT * FROM {table} WHERE workspace_id=?",(workspace_id,))]
        rows=db.execute("SELECT * FROM tenant_source_files WHERE workspace_id=?",(workspace_id,)).fetchall()
    for row in rows:
        item=dict(row); source_path=Path(item.pop("source_path")); item["content_base64"]=base64.b64encode(source_path.read_bytes()).decode() if source_path.is_file() else ""
        payload["sources"].append(item)
    canonical=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    return {"payload":payload,"sha256":hashlib.sha256(canonical).hexdigest()}


def export_backup_archive(workspace_id):
    """Create a disk-backed ZIP backup without base64-expanding source files in memory."""
    initialize(); payload={"format":"seed-reflections-tenant-backup","version":2,"origin_workspace_id":workspace_id,
        "created_at":_now(),"workspace":load_workspace(workspace_id=workspace_id),"tables":{},"sources":[]}
    with _connect() as db:
        for table in _BACKUP_TABLES:
            payload["tables"][table]=[dict(row) for row in db.execute(f"SELECT * FROM {table} WHERE workspace_id=?",(workspace_id,))]
        rows=db.execute("SELECT * FROM tenant_source_files WHERE workspace_id=?",(workspace_id,)).fetchall()
    handle,path=tempfile.mkstemp(prefix="seed-reflections-backup-",suffix=".zip",dir=DB_PATH.parent); __import__('os').close(handle)
    try:
        with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_DEFLATED,allowZip64=True) as archive:
            for row in rows:
                item=dict(row); source_path=Path(item.pop("source_path")); archive_name=f"sources/{item['id']}{source_path.suffix.lower()}"
                item["archive_path"]=archive_name; payload["sources"].append(item)
                if source_path.is_file(): archive.write(source_path,archive_name)
            canonical=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
            manifest={"payload":payload,"sha256":hashlib.sha256(canonical).hexdigest()}
            archive.writestr("manifest.json",json.dumps(manifest,ensure_ascii=False,separators=(",",":")))
        return Path(path)
    except Exception:
        Path(path).unlink(missing_ok=True); raise


def _apply_verified_restore(workspace_id,payload,staged):
    tables=payload["tables"]; workspace=payload["workspace"]; sources=payload["sources"]
    replaced=[]; destination_dir=DB_PATH.parent/"tenant_sources"/workspace_id; destination_dir.mkdir(parents=True,exist_ok=True)
    rollback_dir=destination_dir/(".restore-rollback-"+uuid.uuid4().hex); rollback_dir.mkdir()
    try:
        for temporary,destination,_ in staged:
            prior=rollback_dir/destination.name
            if destination.exists(): destination.replace(prior)
            temporary.replace(destination); replaced.append((destination,prior))
        with _connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for table in reversed(_BACKUP_TABLES): db.execute(f"DELETE FROM {table} WHERE workspace_id=?",(workspace_id,))
            db.execute("DELETE FROM tenant_source_files WHERE workspace_id=?",(workspace_id,))
            for table in _BACKUP_TABLES:
                columns=[row[1] for row in db.execute(f"PRAGMA table_info({table})")]
                for item in tables.get(table,[]):
                    row=dict(item); row["workspace_id"]=workspace_id
                    db.execute(f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",[row.get(column) for column in columns])
            columns=[row[1] for row in db.execute("PRAGMA table_info(tenant_source_files)")]
            for _,destination,item in staged:
                row={key:value for key,value in item.items() if key not in {"content_base64","archive_path"}}
                row["workspace_id"]=workspace_id; row["source_path"]=str(destination)
                db.execute(f"INSERT INTO tenant_source_files({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",[row.get(column) for column in columns])
            save_workspace_in_transaction(db,workspace,workspace_id,"verified_backup_restore")
        shutil.rmtree(rollback_dir)
    except Exception:
        for temporary,_,_ in staged: temporary.unlink(missing_ok=True)
        for destination,prior in reversed(replaced):
            destination.unlink(missing_ok=True)
            if prior.exists(): prior.replace(destination)
        shutil.rmtree(rollback_dir,ignore_errors=True); raise
    return {"status":"restored","imports":len(tables.get("tenant_imports",[])),"sources":len(sources)}


def restore_backup(workspace_id, package):
    if not isinstance(package,dict) or not isinstance(package.get("payload"),dict) or not package.get("sha256"):
        raise ValueError("Backup package is invalid")
    payload=package["payload"]
    canonical=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    if not hmac.compare_digest(hashlib.sha256(canonical).hexdigest(),str(package["sha256"])):
        raise ValueError("Backup checksum verification failed")
    if payload.get("format")!="seed-reflections-tenant-backup" or payload.get("version")!=1:
        raise ValueError("Backup format is unsupported")
    if payload.get("origin_workspace_id")!=workspace_id:
        raise ValueError("Backup belongs to a different workspace")
    tables=payload.get("tables"); workspace=payload.get("workspace"); sources=payload.get("sources")
    if not isinstance(tables,dict) or not isinstance(workspace,dict) or not isinstance(sources,list):
        raise ValueError("Backup payload is incomplete")
    staged=[]; destination_dir=DB_PATH.parent/"tenant_sources"/workspace_id; destination_dir.mkdir(parents=True,exist_ok=True)
    try:
        for source in sources:
            content=base64.b64decode(source.get("content_base64") or "",validate=True)
            if hashlib.sha256(content).hexdigest()!=source.get("sha256") or len(content)!=source.get("byte_count"):
                raise ValueError("Preserved source integrity verification failed")
            destination=destination_dir/f"{source['id']}{Path(source['filename']).suffix.lower()}"
            temporary=destination_dir/("."+destination.name+"."+uuid.uuid4().hex+".restore")
            temporary.write_bytes(content); staged.append((temporary,destination,source))
        return _apply_verified_restore(workspace_id,payload,staged)
    except Exception:
        for temporary,_,_ in staged: temporary.unlink(missing_ok=True)
        raise


def restore_backup_archive(workspace_id,archive_path):
    """Verify and restore a version-2 ZIP backup using bounded file streams."""
    destination_dir=DB_PATH.parent/"tenant_sources"/workspace_id; destination_dir.mkdir(parents=True,exist_ok=True); staged=[]
    try:
        with zipfile.ZipFile(archive_path,"r") as archive:
            package=json.loads(archive.read("manifest.json"))
            payload=package.get("payload") if isinstance(package,dict) else None
            if not isinstance(payload,dict) or not package.get("sha256"): raise ValueError("Backup manifest is invalid")
            canonical=json.dumps(payload,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
            if not hmac.compare_digest(hashlib.sha256(canonical).hexdigest(),str(package["sha256"])): raise ValueError("Backup checksum verification failed")
            if payload.get("format")!="seed-reflections-tenant-backup" or payload.get("version")!=2: raise ValueError("Backup format is unsupported")
            if payload.get("origin_workspace_id")!=workspace_id: raise ValueError("Backup belongs to a different workspace")
            if not isinstance(payload.get("tables"),dict) or not isinstance(payload.get("workspace"),dict) or not isinstance(payload.get("sources"),list): raise ValueError("Backup payload is incomplete")
            for source in payload["sources"]:
                member=str(source.get("archive_path") or "")
                if not member.startswith("sources/"): raise ValueError("Backup source path is invalid")
                destination=destination_dir/f"{source['id']}{Path(source['filename']).suffix.lower()}"
                temporary=destination_dir/("."+destination.name+"."+uuid.uuid4().hex+".restore")
                digest=hashlib.sha256(); count=0
                with archive.open(member) as incoming,temporary.open("wb") as outgoing:
                    for chunk in iter(lambda:incoming.read(1024*1024),b""): digest.update(chunk); count+=len(chunk); outgoing.write(chunk)
                if digest.hexdigest()!=source.get("sha256") or count!=source.get("byte_count"): raise ValueError("Preserved source integrity verification failed")
                staged.append((temporary,destination,source))
        return _apply_verified_restore(workspace_id,payload,staged)
    except Exception:
        for temporary,_,_ in staged: temporary.unlink(missing_ok=True)
        raise


def import_json_path(workspace_id, path, filename="export.json", skip_work_package_index=False):
    """Incrementally normalize a top-level or wrapped conversation array."""
    initialize(); source=Path(path); digest_builder=hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""): digest_builder.update(chunk)
    digest=digest_builder.hexdigest()
    with _connect() as db:
        prior=db.execute("SELECT * FROM tenant_imports WHERE workspace_id=? AND sha256=?",(workspace_id,digest)).fetchone()
        if prior:
            return {"import_id":prior["id"],"platform":prior["platform"],"conversations":prior["conversation_count"],"messages":prior["message_count"],"duplicate":True}
    iterator=iter_json_array(source)
    try: first=next(iterator)
    except StopIteration: raise ValueError("The JSON archive contains no conversations")
    platform=_platform([first],filename); import_id=uuid.uuid4().hex; normalized=[]; message_total=0; pending_wp=[]
    with _connect() as db:
        db.execute("INSERT INTO tenant_imports VALUES(?,?,?,?,?,?,?,?)",(import_id,workspace_id,Path(filename).name,platform,digest,0,0,_now()))
        for index,raw in enumerate(itertools.chain([first],iterator)):
            if not isinstance(raw,dict): continue
            source_id=_source_id(raw, index)
            raw_title=str(raw.get("title") or raw.get("name") or raw.get("subject") or "")
            item_platform=_platform([raw],filename) if (raw.get("source_platform") or raw.get("platform") or raw.get("provider")) else platform
            messages=_messages(raw,source_id)
            fuller_canon=_existing_fuller_canonical_for_clip(db,workspace_id,item_platform,source_id,len(messages))
            if fuller_canon is not None:
                message_total+=int(fuller_canon["message_count"] or 0)
                normalized.append({"id":fuller_canon["id"],"source_id":fuller_canon["source_id"],"title":fuller_canon["title"],"snippet":fuller_canon["snippet"],"depth":int(fuller_canon["message_count"] or 0),"platform":fuller_canon["platform"],"import_id":fuller_canon["import_id"]})
                continue
            existing=db.execute(
                "SELECT id FROM tenant_conversations WHERE workspace_id=? AND platform=? AND source_id=?",(workspace_id,item_platform,source_id)).fetchone()
            conversation_id=existing["id"] if existing else uuid.uuid4().hex
            snippet=" ".join(next((m["content"] for m in messages if m["role"].lower() in {"user","human","customer"}),"").split())[:240]
            title=clean_conversation_title(raw_title, messages=messages, snippet=snippet, platform=item_platform, fallback_index=index + 1)
            created=_timestamp(raw.get("create_time") or raw.get("created_at")); updated=_timestamp(raw.get("update_time") or raw.get("updated_at")); raw_json=json.dumps(raw,ensure_ascii=False,sort_keys=True)
            if existing:
                db.execute("DELETE FROM tenant_messages WHERE workspace_id=? AND conversation_id=?",(workspace_id,conversation_id))
                db.execute("DELETE FROM tenant_candidates WHERE workspace_id=? AND conversation_id=?",(workspace_id,conversation_id))
                db.execute("UPDATE tenant_conversations SET import_id=?,title=?,snippet=?,created_at=?,updated_at=?,message_count=?,raw_json=?,analysis_status='not_analyzed' WHERE id=? AND workspace_id=?",
                           (import_id,title,snippet,created,updated,len(messages),raw_json,conversation_id,workspace_id))
            else:
                db.execute("INSERT INTO tenant_conversations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (conversation_id,workspace_id,import_id,source_id,item_platform,title,snippet,created,updated,len(messages),raw_json,"not_analyzed"))
            for message in messages:
                db.execute("INSERT INTO tenant_messages VALUES(?,?,?,?,?,?,?,?,?)",(uuid.uuid4().hex,workspace_id,conversation_id,message["source_id"],message["parent_source_id"],message["ordinal"],message["role"],message["content"],message["created_at"]))
            _cleanup_superseded_clipper_stub(db,workspace_id,item_platform,source_id,len(messages))
            thread_paths.record(db, workspace_id, conversation_id, raw, messages)
            message_total += len(messages)
            if not skip_work_package_index:
                pending_wp.append((conversation_id, raw, messages))
            normalized.append({"id":conversation_id,"source_id":source_id,"title":title,"snippet":snippet,"depth":len(messages),"platform":item_platform,"import_id":import_id})
        db.execute("UPDATE tenant_imports SET conversation_count=?,message_count=? WHERE id=? AND workspace_id=?",(len(normalized),message_total,import_id,workspace_id))
    if pending_wp and not skip_work_package_index:
        try:
            import work_package_store
            work_package_store.initialize()
            with work_package_store._connect() as wp_db:
                for wp_cid, wp_raw, wp_msgs in pending_wp:
                    work_package_store.index_conversation_attachments(workspace_id, wp_cid, wp_raw, wp_msgs, source_origin="export_json", db=wp_db)
        except Exception:
            pass
    return {"import_id":import_id,"platform":platform,"conversations":len(normalized),"messages":message_total,"items":normalized,"duplicate":False,"streamed":True}


def create_analysis_job(workspace_id):
    initialize(); job_id=uuid.uuid4().hex; now=_now()
    with _connect() as db:
        total=db.execute("SELECT COUNT(*) FROM tenant_conversations WHERE workspace_id=?",(workspace_id,)).fetchone()[0]
        db.execute("INSERT INTO tenant_analysis_jobs VALUES(?,?,?,?,?,?,?,?,?)",(job_id,workspace_id,"queued",total,0,0,None,now,now))
    return {"id":job_id,"status":"queued","total":total,"processed":0,"candidates_created":0}


def get_analysis_job(workspace_id, job_id):
    initialize()
    with _connect() as db: row=db.execute("SELECT * FROM tenant_analysis_jobs WHERE id=? AND workspace_id=?",(job_id,workspace_id)).fetchone()
    return dict(row) if row else None


def run_analysis_job(workspace_id, job_id):
    try:
        with _connect() as db:
            ids=[row[0] for row in db.execute("SELECT id FROM tenant_conversations WHERE workspace_id=? ORDER BY created_at",(workspace_id,))]
            db.execute("UPDATE tenant_analysis_jobs SET status='running',total=?,updated_at=? WHERE id=? AND workspace_id=?",(len(ids),_now(),job_id,workspace_id))
        created=0
        for index,conversation_id in enumerate(ids,1):
            created += analyze(workspace_id,conversation_id)["candidates_created"]
            with _connect() as db:
                db.execute("UPDATE tenant_analysis_jobs SET processed=?,candidates_created=?,updated_at=? WHERE id=? AND workspace_id=?",(index,created,_now(),job_id,workspace_id))
        generate_links(workspace_id)
        with _connect() as db: db.execute("UPDATE tenant_analysis_jobs SET status='complete',updated_at=? WHERE id=? AND workspace_id=?",(_now(),job_id,workspace_id))
    except Exception as exc:
        with _connect() as db: db.execute("UPDATE tenant_analysis_jobs SET status='failed',error=?,updated_at=? WHERE id=? AND workspace_id=?",(str(exc),_now(),job_id,workspace_id))
    return get_analysis_job(workspace_id,job_id)


_NOISY_LINK_MARKERS = (
    "ask you about something else",
    "be found that accepts argument",
    "pick up where we last left off",
    "traceback",
    "cmdlet",
    "errorlevel",
    "command exited with code",
    "powershell",
)


def _is_noisy_link_title(text):
    low = re.sub(r"\s+", " ", str(text or "").strip().lower())
    if len(low) < 6:
        return True
    return any(marker in low for marker in _NOISY_LINK_MARKERS)


def generate_links(workspace_id, min_score=.18, min_shared=2):
    """Propose lexical overlap across conversations (pending + accepted candidates) with bounded work."""
    from archive_store import _link_term_map, bounded_term_pairs
    initialize(); created=0
    with _connect() as db:
        rows=db.execute("""SELECT c.*,v.title conversation_title, COALESCE(m.content, c.interpretation) source_excerpt
          FROM tenant_candidates c
          JOIN tenant_conversations v ON v.id=c.conversation_id AND v.workspace_id=c.workspace_id
          LEFT JOIN tenant_messages m ON m.id=c.message_id AND m.workspace_id=c.workspace_id
          WHERE c.workspace_id=? AND c.status!='rejected' ORDER BY c.created_at,c.id""",(workspace_id,)).fetchall()
        prepared=[]
        for row in rows:
            if _is_noisy_link_title(row["title"]) or _is_noisy_link_title(row["source_excerpt"][:240] if row["source_excerpt"] else ""):
                continue
            tmap=_link_term_map(f"{row['conversation_title'] or ''} {row['title'] or ''} {row['interpretation'] or ''} {str(row['source_excerpt'] or '')[:700]}")
            prepared.append((row, set(tmap.keys()), tmap))
        term_sets=[terms for _,terms,_ in prepared]
        conversation_ids=[row["conversation_id"] for row,_,_ in prepared]
        existing={(row[0],row[1]) for row in db.execute("SELECT left_candidate_id,right_candidate_id FROM tenant_candidate_links WHERE workspace_id=?",(workspace_id,))}
        for left_index,right_index,shared_set in bounded_term_pairs(term_sets,conversation_ids,min_shared):
            left,left_terms,left_map=prepared[left_index]; right,right_terms,right_map=prepared[right_index]
            jaccard=len(shared_set)/len(left_terms | right_terms)
            overlap_coeff=len(shared_set)/max(1, min(len(left_terms), len(right_terms)))
            score=min(0.98, max(jaccard, 0.75 * overlap_coeff))
            threshold = min_score if len(shared_set) >= 3 else max(min_score, 0.22)
            if score < threshold:
                continue
            pair=tuple(sorted([left["id"],right["id"]]))
            if pair in existing: continue
            shared=sorted({
                (left_map.get(s) if len(left_map.get(s, s)) <= len(right_map.get(s, s)) else right_map.get(s, s))
                for s in shared_set
            })
            db.execute("INSERT INTO tenant_candidate_links VALUES(?,?,?,?,?,?,?,?,?)",(uuid.uuid4().hex,workspace_id,pair[0],pair[1],json.dumps(shared),round(score,3),"pending",_now(),None)); created+=1; existing.add(pair)
    return {"links_created":created}


def count_links(workspace_id,status="pending"):
    initialize()
    with _connect() as db:
        return db.execute("SELECT COUNT(*) FROM tenant_candidate_links WHERE workspace_id=? AND status=?",(workspace_id,status)).fetchone()[0]


def list_links(workspace_id,status="pending",limit=250,offset=0):
    """Relationship suggestions with titles, source platforms, and quoted excerpts for human review."""
    initialize()
    with _connect() as db:
        rows=db.execute("""SELECT l.*,a.title left_title,a.interpretation left_interpretation,
          COALESCE(am.content, a.interpretation) left_excerpt,av.title left_conversation,av.platform left_platform,
          b.title right_title,b.interpretation right_interpretation,
          COALESCE(bm.content, b.interpretation) right_excerpt,bv.title right_conversation,bv.platform right_platform
          FROM tenant_candidate_links l
          JOIN tenant_candidates a ON a.id=l.left_candidate_id AND a.workspace_id=l.workspace_id
          JOIN tenant_conversations av ON av.id=a.conversation_id AND av.workspace_id=l.workspace_id
          LEFT JOIN tenant_messages am ON am.id=a.message_id AND am.workspace_id=l.workspace_id
          JOIN tenant_candidates b ON b.id=l.right_candidate_id AND b.workspace_id=l.workspace_id
          JOIN tenant_conversations bv ON bv.id=b.conversation_id AND bv.workspace_id=l.workspace_id
          LEFT JOIN tenant_messages bm ON bm.id=b.message_id AND bm.workspace_id=l.workspace_id
          WHERE l.workspace_id=? AND l.status=?
          ORDER BY (LOWER(COALESCE(av.platform,'')) != LOWER(COALESCE(bv.platform,''))) DESC,
          l.score DESC,l.created_at DESC,l.id LIMIT ? OFFSET ?""",
          (workspace_id,status,max(1,min(int(limit),1000)),max(0,int(offset)))).fetchall()
    items=[]
    for row in rows:
        item=dict(row); item["shared_terms"]=json.loads(item.pop("shared_terms_json"))
        item["left_excerpt"]=str(item.get("left_excerpt") or "")[:700]
        item["right_excerpt"]=str(item.get("right_excerpt") or "")[:700]
        lp=str(item.get("left_platform") or "").strip(); rp=str(item.get("right_platform") or "").strip()
        item["cross_platform"]=bool(lp and rp and lp.lower()!=rp.lower())
        item["evidence_origin"]="rule_based" if "lexical" in str(item.get("method") or "lexical").lower() else "model_assisted"
        item.setdefault("relation_type","possible_overlap")
        item.setdefault("rationale","These candidates share specific source-language terms across different conversations. Lexical overlap does not prove they are the same idea — review both passages before confirming.")
        items.append(item)
    return items


def review_link(workspace_id,link_id,action):
    mapped={"accept":"accepted","reject":"rejected","defer":"deferred"}
    if action not in mapped: raise ValueError("Action must be accept, reject, or defer")
    with _connect() as db:
        row=db.execute("SELECT * FROM tenant_candidate_links WHERE id=? AND workspace_id=? AND status='pending'",(link_id,workspace_id)).fetchone()
        if not row: raise KeyError("Pending relationship proposal not found")
        db.execute("UPDATE tenant_candidate_links SET status=?,reviewed_at=? WHERE id=? AND workspace_id=?",(mapped[action],_now(),link_id,workspace_id))
    return {"id":link_id,"status":mapped[action]}


def bulk_review_links(workspace_id, action, scope="all_pending", max_score=1.0):
    """Bulk-dismiss or defer pending relationship suggestions so lexical noise clears in one click."""
    initialize()
    mapped = {"reject": "rejected", "defer": "deferred"}
    if action not in mapped:
        raise ValueError("Bulk relationship action must be reject or defer")
    if scope not in {"all_pending", "low_confidence"}:
        raise ValueError("Bulk relationship scope must be all_pending or low_confidence")
    clauses = ["workspace_id=?", "status='pending'"]
    params = [mapped[action], _now(), workspace_id]
    if scope == "low_confidence":
        clauses.append("score <= ?")
        params.append(float(max_score))
    with _connect() as db:
        cur = db.execute(f"UPDATE tenant_candidate_links SET status=?,reviewed_at=? WHERE {' AND '.join(clauses)}", params)
    return {"updated": int(cur.rowcount or 0), "action": action, "scope": scope}
