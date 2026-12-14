"""Unified workspace_id-scoped repository for SeedReflections.

Eliminates the historical split between local archive_store.py and hosted
tenant_archive_store.py: local mode is simply workspace_id='local' executing
the exact same queries, FTS5 search, span-verified evidence records, immutable
review ledger, bounded relationship generation, and artifact versioning as
multi-tenant hosted workspaces.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import archive_store as _legacy_parsers
from scia_store.blobs import BlobStore, LocalBlobStore
from scia_store.migrations import SQLiteDatabase
from scia_store.title_clean import clean_conversation_title, is_noisy_title

VALID_REVIEW_ACTIONS = {"accept": "accepted", "defer": "deferred", "reject": "dismissed", "dismiss": "dismissed", "reopen": "pending"}
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_TERM_RE = re.compile(r"[a-z0-9]{4,}")
_STOPWORDS = frozenset({
    "that", "this", "with", "from", "have", "will", "would", "could", "should",
    "about", "into", "their", "there", "these", "those", "which", "when", "where",
    "what", "your", "they", "them", "been", "were", "also", "more", "some", "very",
})


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _require_workspace(workspace_id: str) -> str:
    ws = str(workspace_id or "").strip()
    if not ws or len(ws) > 200:
        raise ValueError("A valid workspace_id is required")
    return ws


def _search_clause(workspace_id: str, query: str) -> tuple[str, tuple[Any, ...]]:
    """Build punctuation-safe SQLite FTS5 + title fallback scoped strictly to workspace_id."""
    text = str(query or "").strip()
    if not text:
        return "c.workspace_id = ?", (workspace_id,)
    tokens = _TOKEN_RE.findall(text)
    like = f"%{text}%"
    if not tokens:
        return "c.workspace_id = ? AND c.title LIKE ?", (workspace_id, like)
    fts = " ".join(f'"{token}"' for token in tokens)
    return (
        "c.workspace_id = ? AND ("
        "c.id IN (SELECT conversation_id FROM messages_fts WHERE workspace_id = ? AND messages_fts MATCH ?) "
        "OR c.title LIKE ?)",
        (workspace_id, workspace_id, fts, like),
    )


def _terms(text: str) -> set[str]:
    return {t for t in _TERM_RE.findall(str(text or "").lower()) if t not in _STOPWORDS}


class UnifiedArchiveRepository:
    """Single workspace_id-scoped repository shared by local and hosted modes."""

    def __init__(self, db: SQLiteDatabase, blobs: BlobStore | None = None):
        self.db = db
        self.blobs = blobs or LocalBlobStore(db.db_path.parent / "blobs")
        self.db.ensure_migrated()

    # ---- Workspace lifecycle -------------------------------------------------

    def ensure_workspace(self, workspace_id: str, name: str | None = None, mode: str = "local", plan_tier: str | None = None) -> dict[str, Any]:
        ws = _require_workspace(workspace_id)
        now = _now()
        tier = plan_tier or ("local" if ws == "local" or mode == "local" else "free")
        with self.db.connect() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO workspaces(id, name, mode, plan_tier, created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?)""",
                (ws, name or ("Local Workspace" if ws == "local" else f"Workspace {ws}"), mode, tier, now, now),
            )
            row = conn.execute("SELECT * FROM workspaces WHERE id = ?", (ws,)).fetchone()
        return dict(row)

    # ---- Ingestion & Source Preservation -------------------------------------

    def import_conversations(
        self,
        workspace_id: str,
        conversations: list[dict[str, Any]],
        *,
        filename: str = "export.json",
        platform: str = "generic",
        media_type: str = "application/json",
        raw_bytes: bytes | None = None,
        coverage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert normalized conversations + messages + FTS index entries atomically."""
        ws = _require_workspace(workspace_id)
        self.ensure_workspace(ws)
        now = _now()
        import_id = uuid.uuid4().hex
        payload_bytes = raw_bytes if raw_bytes is not None else json.dumps(conversations, ensure_ascii=False).encode("utf-8")
        stored_blob = self.blobs.put_bytes(ws, payload_bytes, suffix=Path(filename).suffix or ".json")

        detected = len(conversations)
        processed = 0
        unreadable: list[str] = []
        total_messages = 0
        created_ids: list[str] = []

        with self.db.connect() as conn:
            source_file_id = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO imports(id, workspace_id, filename, platform, sha256, conversation_count, message_count, coverage_json, created_at)
                   VALUES(?, ?, ?, ?, ?, 0, 0, '{}', ?)""",
                (import_id, ws, Path(filename).name, platform, stored_blob.sha256, now),
            )
            conn.execute(
                """INSERT INTO source_files(id, workspace_id, import_id, filename, media_type, sha256, byte_count, blob_uri, parse_status, coverage_json, created_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'complete', '{}', ?)""",
                (source_file_id, ws, import_id, Path(filename).name, media_type, stored_blob.sha256, stored_blob.byte_count, stored_blob.uri, now),
            )

            for idx, conv in enumerate(conversations):
                msgs = conv.get("messages") or []
                valid_msgs = [m for m in msgs if isinstance(m, dict) and str(m.get("content") or "").strip()]
                conv_platform = str(conv.get("platform") or platform or "generic")
                first_user = next(
                    (str(m.get("content") or "") for m in valid_msgs if str(m.get("role") or "").lower() in {"user", "human"}),
                    str(valid_msgs[0].get("content") or "") if valid_msgs else "",
                )
                snippet = " ".join(first_user.split())[:240]
                raw_title = str(conv.get("title") or "").strip()
                title = clean_conversation_title(
                    raw_title,
                    messages=valid_msgs,
                    snippet=snippet,
                    platform=conv_platform,
                    fallback_index=idx + 1,
                )
                cov_status = "complete" if valid_msgs else "unreadable"
                if valid_msgs:
                    processed += 1
                else:
                    unreadable.append(f"{title}: no readable messages")

                conv_id = uuid.uuid4().hex
                created_ids.append(conv_id)
                created_at = str(conv.get("created_at") or now)
                updated_at = str(conv.get("updated_at") or created_at)

                conn.execute(
                    """INSERT INTO conversations(
                           id, workspace_id, import_id, source_file_id, source_id, platform,
                           title, snippet, created_at, updated_at, message_count, coverage_status, raw_json
                       ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        conv_id, ws, import_id, source_file_id,
                        conv.get("source_id") or conv.get("id"),
                        conv_platform, title, snippet, created_at, updated_at,
                        len(valid_msgs), cov_status, json.dumps(conv, ensure_ascii=False),
                    ),
                )

                if valid_msgs:
                    for ordinal, msg in enumerate(valid_msgs):
                        msg_id = uuid.uuid4().hex
                        content = str(msg.get("content") or "")
                        conn.execute(
                            """INSERT INTO messages(
                                   id, workspace_id, conversation_id, source_id, parent_source_id,
                                   ordinal, role, content, media_refs_json, timestamp_start_ms, timestamp_end_ms, created_at
                               ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                msg_id, ws, conv_id, msg.get("id"), msg.get("parent_id"),
                                ordinal, str(msg.get("role") or "user"), content,
                                json.dumps(msg.get("media_refs") or [], ensure_ascii=False),
                                msg.get("timestamp_start_ms"), msg.get("timestamp_end_ms"),
                                msg.get("created_at") or created_at,
                            ),
                        )
                        conn.execute(
                            "INSERT INTO messages_fts(workspace_id, conversation_id, title, content) VALUES(?, ?, ?, ?)",
                            (ws, conv_id, title, content),
                        )
                        total_messages += 1
                else:
                    # Index message-less conversations by title so gaps stay searchable.
                    conn.execute(
                        "INSERT INTO messages_fts(workspace_id, conversation_id, title, content) VALUES(?, ?, ?, '')",
                        (ws, conv_id, title),
                    )

            computed_coverage = coverage or {
                "status": "complete" if not unreadable else ("partial" if processed else "unreadable"),
                "detected": detected,
                "processed": processed,
                "unreadable_count": len(unreadable),
                "unreadable": unreadable,
            }
            cov_json = json.dumps(computed_coverage, ensure_ascii=False)
            conn.execute(
                "UPDATE imports SET conversation_count = ?, message_count = ?, coverage_json = ? WHERE id = ?",
                (detected, total_messages, cov_json, import_id),
            )
            conn.execute(
                "UPDATE source_files SET parse_status = ?, coverage_json = ? WHERE id = ?",
                (computed_coverage["status"], cov_json, source_file_id),
            )

        return {
            "import_id": import_id,
            "source_file_id": source_file_id,
            "sha256": stored_blob.sha256,
            "conversation_ids": created_ids,
            "message_count": total_messages,
            "coverage": computed_coverage,
        }

    def get_source_bytes(self, workspace_id: str, source_file_id: str) -> bytes | None:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT blob_uri, sha256 FROM source_files WHERE workspace_id = ? AND id = ?",
                (ws, source_file_id),
            ).fetchone()
        if not row:
            return None
        return self.blobs.get_bytes(row["blob_uri"], expected_sha256=row["sha256"])

    # ---- Archive Search & Retrieval (FTS5 in Both Local and Hosted) ----------

    def list_conversations(
        self,
        workspace_id: str,
        query: str = "",
        limit: int = 500,
        offset: int = 0,
        sort: str = "newest",
        platform: str = "",
    ) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        limit = max(1, min(int(limit), 2000))
        offset = max(0, int(offset))
        where, params = _search_clause(ws, query)
        plat = str(platform or "").strip().lower()
        if plat:
            where = f"({where}) AND LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown')) = ?"
            params = (*params, plat)
        order_map = {
            "newest": "COALESCE(c.updated_at, c.created_at) DESC, LOWER(c.title) ASC",
            "oldest": "COALESCE(c.updated_at, c.created_at) ASC, LOWER(c.title) ASC",
            "title_asc": "LOWER(c.title) ASC, COALESCE(c.updated_at, c.created_at) DESC",
            "title_desc": "LOWER(c.title) DESC, COALESCE(c.updated_at, c.created_at) DESC",
            "platform": "LOWER(c.platform) ASC, LOWER(c.title) ASC",
        }
        order_sql = order_map.get((sort or "newest").lower(), order_map["newest"])
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""SELECT c.* FROM conversations c
                    WHERE {where}
                    ORDER BY {order_sql}
                    LIMIT ? OFFSET ?""",
                (*params, limit, offset),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "workspace_id": row["workspace_id"],
                "source_id": row["source_id"],
                "title": row["title"],
                "snippet": row["snippet"],
                "created_at": row["created_at"] or "—",
                "depth": row["message_count"],
                "platform": row["platform"],
                "import_id": row["import_id"],
                "coverage_status": row["coverage_status"],
            }
            for row in rows
        ]

    def clean_noisy_titles(self, workspace_id: str) -> dict[str, int]:
        """Retroactively normalize boilerplate/clipped conversation titles in this workspace."""
        ws = _require_workspace(workspace_id)
        scanned = 0
        updated = 0
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, title, snippet, platform FROM conversations WHERE workspace_id = ?",
                (ws,),
            ).fetchall()
            for idx, row in enumerate(rows, 1):
                scanned += 1
                old_title = str(row["title"] or "")
                if not is_noisy_title(old_title):
                    continue
                msg_rows = conn.execute(
                    "SELECT role, content FROM messages WHERE workspace_id = ? AND conversation_id = ? ORDER BY ordinal ASC LIMIT 6",
                    (ws, row["id"]),
                ).fetchall()
                msgs = [{"role": m["role"], "content": m["content"]} for m in msg_rows]
                new_title = clean_conversation_title(
                    old_title,
                    messages=msgs,
                    snippet=str(row["snippet"] or ""),
                    platform=str(row["platform"] or ""),
                    fallback_index=idx,
                )
                if new_title and new_title != old_title:
                    conn.execute(
                        "UPDATE conversations SET title = ? WHERE workspace_id = ? AND id = ?",
                        (new_title, ws, row["id"]),
                    )
                    updated += 1
        return {"scanned": scanned, "updated": updated}

    def count_conversations(self, workspace_id: str, query: str = "", platform: str = "") -> int:
        ws = _require_workspace(workspace_id)
        where, params = _search_clause(ws, query)
        plat = str(platform or "").strip().lower()
        if plat:
            where = f"({where}) AND LOWER(COALESCE(NULLIF(TRIM(c.platform),''),'unknown')) = ?"
            params = (*params, plat)
        with self.db.connect() as conn:
            return int(conn.execute(f"SELECT COUNT(*) FROM conversations c WHERE {where}", params).fetchone()[0])

    def get_conversation_messages_page(
        self,
        workspace_id: str,
        conversation_id: str,
        *,
        offset: int = 0,
        limit: int = 60,
        around_message_id: str | None = None,
    ) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        lim = max(1, min(int(limit or 60), 250))
        with self.db.connect() as conn:
            conv = conn.execute(
                "SELECT * FROM conversations WHERE workspace_id = ? AND id = ?",
                (ws, conversation_id),
            ).fetchone()
            if not conv:
                return None
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE workspace_id = ? AND conversation_id = ?",
                    (ws, conversation_id),
                ).fetchone()[0]
            )
            off = max(0, int(offset or 0))
            if around_message_id:
                hit = conn.execute(
                    "SELECT ordinal FROM messages WHERE workspace_id = ? AND conversation_id = ? AND id = ?",
                    (ws, conversation_id, str(around_message_id)),
                ).fetchone()
                if hit is not None:
                    off = max(0, int(hit["ordinal"]) - lim // 2)
            rows = conn.execute(
                """SELECT id, source_id, ordinal, role, content, media_refs_json,
                          timestamp_start_ms, timestamp_end_ms, created_at
                   FROM messages
                   WHERE workspace_id = ? AND conversation_id = ?
                   ORDER BY ordinal ASC LIMIT ? OFFSET ?""",
                (ws, conversation_id, lim, off),
            ).fetchall()
        msgs = [dict(m) for m in rows]
        return {
            "conversation": dict(conv),
            "messages": msgs,
            "total_messages": total,
            "offset": off,
            "limit": lim,
            "has_prev": off > 0,
            "has_next": (off + len(msgs)) < total,
        }

    def get_conversation(self, workspace_id: str, conversation_id: str) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            conv = conn.execute(
                "SELECT * FROM conversations WHERE workspace_id = ? AND id = ?",
                (ws, conversation_id),
            ).fetchone()
            if not conv:
                return None
            msgs = conn.execute(
                """SELECT id, source_id, ordinal, role, content, media_refs_json,
                          timestamp_start_ms, timestamp_end_ms, created_at
                   FROM messages
                   WHERE workspace_id = ? AND conversation_id = ?
                   ORDER BY ordinal ASC""",
                (ws, conversation_id),
            ).fetchall()
        return {"conversation": dict(conv), "messages": [dict(m) for m in msgs]}

    # ---- Deterministic + Span-Verified Extraction & Human Review Ledger ------

    def analyze_conversation(self, workspace_id: str, conversation_id: str) -> dict[str, Any]:
        """Run shared transparent rule detection while preserving existing reviewed items."""
        ws = _require_workspace(workspace_id)
        found = self.get_conversation(ws, conversation_id)
        if not found:
            raise KeyError("Conversation not found in workspace")
        now = _now()
        created = 0
        seen: set[tuple[str, str]] = set()
        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT kind, excerpt FROM candidates WHERE workspace_id = ? AND conversation_id = ?",
                (ws, conversation_id),
            ).fetchall()
            for row in existing:
                seen.add((row["kind"], str(row["excerpt"]).strip().lower()))

            for msg in found["messages"]:
                detected = _legacy_parsers.detect_candidates(msg["role"], msg["content"], seen=set())
                for item in detected:
                    excerpt = str(item["excerpt"]).strip()
                    dedup_key = (item["kind"], excerpt.lower())
                    if dedup_key in seen:
                        continue
                    seen.add(dedup_key)
                    cand_id = uuid.uuid4().hex
                    start_offset = msg["content"].find(excerpt)
                    end_offset = start_offset + len(excerpt) if start_offset >= 0 else None
                    verified = 1 if start_offset >= 0 else 0
                    conn.execute(
                        """INSERT INTO candidates(
                               id, workspace_id, conversation_id, message_id, kind, title,
                               interpretation, excerpt, confidence, rationale, extraction_method,
                               status, created_at
                           ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                        (
                            cand_id, ws, conversation_id, msg["id"],
                            item["kind"], item["title"], item["interpretation"],
                            excerpt, float(item.get("confidence") or 0.5),
                            item.get("rationale") or "", "evidence_rules_v1", now,
                        ),
                    )
                    conn.execute(
                        """INSERT INTO evidence_spans(
                               id, workspace_id, target_type, target_id, source_file_id,
                               conversation_id, message_ordinal, start_offset, end_offset,
                               timestamp_ms, exact_quote, verified_by_server, created_at
                           ) VALUES(?, ?, 'candidate', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            uuid.uuid4().hex, ws, cand_id, found["conversation"].get("source_file_id"),
                            conversation_id, msg["ordinal"], start_offset if start_offset >= 0 else None,
                            end_offset, msg.get("timestamp_start_ms"), excerpt, verified, now,
                        ),
                    )
                    created += 1

            total_for_conv = int(
                conn.execute(
                    "SELECT COUNT(*) FROM candidates WHERE workspace_id = ? AND conversation_id = ?",
                    (ws, conversation_id),
                ).fetchone()[0]
            )
            conn.execute(
                """INSERT INTO conversation_analysis(workspace_id, conversation_id, method, status, candidate_count, analyzed_at)
                   VALUES(?, ?, 'evidence_rules_v1', 'analyzed', ?, ?)
                   ON CONFLICT(workspace_id, conversation_id) DO UPDATE SET
                     method = excluded.method,
                     status = excluded.status,
                     candidate_count = excluded.candidate_count,
                     analyzed_at = excluded.analyzed_at""",
                (ws, conversation_id, total_for_conv, now),
            )
        return {"conversation_id": conversation_id, "created": created, "total_candidates": total_for_conv}

    def add_verified_candidate(
        self,
        workspace_id: str,
        conversation_id: str,
        message_ordinal: int,
        *,
        kind: str,
        title: str,
        interpretation: str,
        exact_quote: str,
        extraction_method: str = "llm_span_verified",
        rationale: str = "",
        confidence: float = 0.0,
    ) -> dict[str, Any]:
        """Store a model-proposed candidate ONLY if exact_quote matches the stored message verbatim."""
        ws = _require_workspace(workspace_id)
        quote = str(exact_quote or "").strip()
        if len(quote) < 8:
            raise ValueError("exact_quote must be at least 8 characters")
        found = self.get_conversation(ws, conversation_id)
        if not found:
            raise KeyError("Conversation not found in workspace")
        msg = next((m for m in found["messages"] if m["ordinal"] == message_ordinal), None)
        if not msg:
            raise ValueError("Referenced message ordinal does not exist")
        offset = str(msg["content"]).find(quote)
        if offset < 0:
            raise ValueError("exact_quote does not match the stored message verbatim")

        now = _now()
        cand_id = uuid.uuid4().hex
        span_id = uuid.uuid4().hex
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO candidates(
                       id, workspace_id, conversation_id, message_id, kind, title,
                       interpretation, excerpt, confidence, rationale, extraction_method,
                       status, created_at
                   ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                (
                    cand_id, ws, conversation_id, msg["id"], kind, title.strip(),
                    interpretation.strip(), quote, float(confidence), rationale.strip(),
                    extraction_method, now,
                ),
            )
            conn.execute(
                """INSERT INTO evidence_spans(
                       id, workspace_id, target_type, target_id, source_file_id,
                       conversation_id, message_ordinal, start_offset, end_offset,
                       timestamp_ms, exact_quote, verified_by_server, created_at
                   ) VALUES(?, ?, 'candidate', ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (
                    span_id, ws, cand_id, found["conversation"].get("source_file_id"),
                    conversation_id, message_ordinal, offset, offset + len(quote),
                    msg.get("timestamp_start_ms"), quote, now,
                ),
            )
        return {"id": cand_id, "span_id": span_id, "verified_by_server": True, "status": "pending"}

    def review_candidate(self, workspace_id: str, candidate_id: str, action: str, *, actor_id: str = "owner", note: str = "") -> dict[str, Any] | None:
        """Apply human disposition and append an immutable audit event."""
        ws = _require_workspace(workspace_id)
        new_status = VALID_REVIEW_ACTIONS.get(str(action or "").strip().lower())
        if not new_status:
            raise ValueError(f"Unsupported review action: {action}")
        now = _now()
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidates WHERE workspace_id = ? AND id = ?",
                (ws, candidate_id),
            ).fetchone()
            if not row:
                return None
            prev = row["status"]
            if prev == "accepted" and new_status == "pending":
                raise ValueError("Accepted candidates cannot be silently reverted to pending")
            conn.execute(
                "UPDATE candidates SET status = ?, reviewed_at = ? WHERE workspace_id = ? AND id = ?",
                (new_status, now, ws, candidate_id),
            )
            conn.execute(
                """INSERT INTO review_events(
                       id, workspace_id, target_type, target_id, actor_id, action,
                       previous_status, new_status, note, created_at
                   ) VALUES(?, ?, 'candidate', ?, ?, ?, ?, ?, ?, ?)""",
                (uuid.uuid4().hex, ws, candidate_id, actor_id, action.lower(), prev, new_status, note, now),
            )
            updated = conn.execute(
                "SELECT * FROM candidates WHERE workspace_id = ? AND id = ?",
                (ws, candidate_id),
            ).fetchone()
        return dict(updated)

    def review_history(self, workspace_id: str, target_id: str) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM review_events
                   WHERE workspace_id = ? AND target_id = ?
                   ORDER BY created_at ASC, rowid ASC""",
                (ws, target_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_candidates(self, workspace_id: str, status: str = "pending", limit: int = 250, offset: int = 0) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT ca.*, c.title AS conversation_title, c.platform AS platform, m.ordinal AS message_ordinal
                   FROM candidates ca
                   JOIN conversations c ON c.id = ca.conversation_id
                   JOIN messages m ON m.id = ca.message_id
                   WHERE ca.workspace_id = ? AND ca.status = ?
                   ORDER BY ca.created_at DESC
                   LIMIT ? OFFSET ?""",
                (ws, status, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows]

    def count_candidates(self, workspace_id: str, status: str = "pending") -> int:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM candidates WHERE workspace_id = ? AND status = ?",
                    (ws, status),
                ).fetchone()[0]
            )

    # ---- Bounded Cross-Conversation Relationships ----------------------------

    def generate_relationships(self, workspace_id: str, min_shared: int = 2) -> int:
        """Linear-time bounded cross-conversation link generation scoped to workspace_id."""
        ws = _require_workspace(workspace_id)
        now = _now()
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, conversation_id, title, excerpt FROM candidates WHERE workspace_id = ? ORDER BY created_at ASC",
                (ws,),
            ).fetchall()
            term_sets = [_terms(f"{r['title']} {r['excerpt']}") for r in rows]
            conv_ids = [r["conversation_id"] for r in rows]
            pairs = list(_legacy_parsers.bounded_term_pairs(term_sets, conv_ids, min_shared=min_shared))
            created = 0
            for i, j, shared in pairs:
                left_id, right_id = sorted((rows[i]["id"], rows[j]["id"]))
                union_size = len(term_sets[i] | term_sets[j]) or 1
                score = round(len(shared) / union_size, 4)
                cur = conn.execute(
                    """INSERT OR IGNORE INTO candidate_relationships(
                           id, workspace_id, left_candidate_id, right_candidate_id,
                           relation_type, shared_terms_json, score, rationale, method, status, created_at
                       ) VALUES(?, ?, ?, ?, 'related', ?, ?, ?, 'bounded_inverted_index_v1', 'pending', ?)""",
                    (
                        uuid.uuid4().hex, ws, left_id, right_id,
                        json.dumps(sorted(shared)), score,
                        f"Shares {len(shared)} recurring terms across separate conversations", now,
                    ),
                )
                created += cur.rowcount
        return created

    # ---- Honest Overview & Source Coverage -----------------------------------

    def source_coverage(self, workspace_id: str) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT
                       c.platform AS platform,
                       COUNT(*) AS conversations,
                       COALESCE(SUM(c.message_count), 0) AS messages,
                       SUM(CASE WHEN c.coverage_status != 'complete' THEN 1 ELSE 0 END) AS unreadable,
                       COUNT(ca.conversation_id) AS analyzed
                   FROM conversations c
                   LEFT JOIN conversation_analysis ca
                     ON ca.workspace_id = c.workspace_id AND ca.conversation_id = c.id
                   WHERE c.workspace_id = ?
                   GROUP BY c.platform
                   ORDER BY conversations DESC, platform ASC""",
                (ws,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- Versioned Artifacts & Seed Signature Drift Detection ----------------

    def save_artifact(
        self,
        workspace_id: str,
        *,
        kind: str,
        title: str,
        content_md: str,
        created_by: str = "user",
        project_id: str | None = None,
        seed_id: str | None = None,
        evidence_manifest: list[dict[str, Any]] | None = None,
        artifact_id: str | None = None,
    ) -> dict[str, Any]:
        ws = _require_workspace(workspace_id)
        now = _now()
        digest = hashlib.sha256(content_md.encode("utf-8")).hexdigest()
        manifest_json = json.dumps(evidence_manifest or [], ensure_ascii=False)
        with self.db.connect() as conn:
            if artifact_id:
                existing = conn.execute(
                    "SELECT * FROM artifacts WHERE workspace_id = ? AND id = ?",
                    (ws, artifact_id),
                ).fetchone()
                if not existing:
                    raise KeyError("Artifact not found in workspace")
                next_version = int(existing["current_version"]) + 1
                prev_ver = conn.execute(
                    "SELECT signature_id, certificate_url, signed_sha256 FROM artifact_versions WHERE artifact_id = ? ORDER BY version DESC LIMIT 1",
                    (artifact_id,),
                ).fetchone()
                conn.execute(
                    "UPDATE artifacts SET title = ?, current_version = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                    (title.strip(), next_version, now, artifact_id, ws),
                )
                conn.execute(
                    """INSERT INTO artifact_versions(
                           id, workspace_id, artifact_id, version, content_md, content_sha256,
                           evidence_manifest_json, signature_id, certificate_url, signed_sha256, created_at
                       ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        uuid.uuid4().hex, ws, artifact_id, next_version, content_md, digest, manifest_json,
                        prev_ver["signature_id"] if prev_ver else None,
                        prev_ver["certificate_url"] if prev_ver else None,
                        prev_ver["signed_sha256"] if prev_ver else None,
                        now,
                    ),
                )
                aid = artifact_id
            else:
                aid = uuid.uuid4().hex
                next_version = 1
                pid = str(project_id).strip() if project_id else None
                if pid:
                    conn.execute(
                        """INSERT OR IGNORE INTO projects(id, workspace_id, name, status, goal_summary, created_at, updated_at)
                           VALUES(?, ?, ?, 'active', '', ?, ?)""",
                        (pid, ws, pid, now, now),
                    )
                conn.execute(
                    """INSERT INTO artifacts(id, workspace_id, project_id, seed_id, kind, title, state, current_version, created_by, created_at, updated_at)
                       VALUES(?, ?, ?, ?, ?, ?, 'draft', 1, ?, ?, ?)""",
                    (aid, ws, pid, seed_id, kind, title.strip(), created_by, now, now),
                )
                conn.execute(
                    """INSERT INTO artifact_versions(
                           id, workspace_id, artifact_id, version, content_md, content_sha256,
                           evidence_manifest_json, created_at
                       ) VALUES(?, ?, ?, 1, ?, ?, ?, ?)""",
                    (uuid.uuid4().hex, ws, aid, content_md, digest, manifest_json, now),
                )
        return self.get_artifact(ws, aid)

    def assign_artifact_project(
        self,
        workspace_id: str,
        artifact_id: str,
        project_id: str | None,
        *,
        project_name: str | None = None,
    ) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        now = _now()
        pid = str(project_id).strip() if project_id else None
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM artifacts WHERE workspace_id = ? AND id = ?",
                (ws, artifact_id),
            ).fetchone()
            if not row:
                return None
            if pid:
                conn.execute(
                    """INSERT OR IGNORE INTO projects(id, workspace_id, name, status, goal_summary, created_at, updated_at)
                       VALUES(?, ?, ?, 'active', '', ?, ?)""",
                    (pid, ws, str(project_name or pid), now, now),
                )
            conn.execute(
                "UPDATE artifacts SET project_id = ?, updated_at = ? WHERE workspace_id = ? AND id = ?",
                (pid, now, ws, artifact_id),
            )
        return self.get_artifact(ws, artifact_id)

    def record_artifact_signature(self, workspace_id: str, artifact_id: str, signature_id: str, certificate_url: str) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            art = conn.execute("SELECT current_version FROM artifacts WHERE workspace_id = ? AND id = ?", (ws, artifact_id)).fetchone()
            if not art:
                return None
            conn.execute(
                """UPDATE artifact_versions
                   SET signature_id = ?, certificate_url = ?, signed_sha256 = content_sha256
                   WHERE workspace_id = ? AND artifact_id = ? AND version = ?""",
                (signature_id, certificate_url, ws, artifact_id, art["current_version"]),
            )
        return self.get_artifact(ws, artifact_id)

    def get_artifact(self, workspace_id: str, artifact_id: str) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            art = conn.execute(
                "SELECT * FROM artifacts WHERE workspace_id = ? AND id = ?",
                (ws, artifact_id),
            ).fetchone()
            if not art:
                return None
            ver = conn.execute(
                "SELECT * FROM artifact_versions WHERE workspace_id = ? AND artifact_id = ? ORDER BY version DESC LIMIT 1",
                (ws, artifact_id),
            ).fetchone()
        if not ver:
            return None
        if not ver["signature_id"]:
            sig_state = "unsigned"
        elif ver["signed_sha256"] == ver["content_sha256"]:
            sig_state = "signed_valid"
        else:
            sig_state = "signed_then_edited"
        return {
            **dict(art),
            "artifact_id": art["id"],
            "content_md": ver["content_md"],
            "content_sha256": ver["content_sha256"],
            "evidence_manifest": json.loads(ver["evidence_manifest_json"]),
            "signature_id": ver["signature_id"],
            "certificate_url": ver["certificate_url"],
            "signed_sha256": ver["signed_sha256"],
            "signature_state": sig_state,
        }

    def list_artifacts(self, workspace_id: str, limit: int = 200) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM artifacts WHERE workspace_id = ? ORDER BY updated_at DESC LIMIT ?",
                (ws, max(1, min(int(limit), 500))),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = self.get_artifact(ws, row["id"])
            if item:
                out.append(item)
        return out
