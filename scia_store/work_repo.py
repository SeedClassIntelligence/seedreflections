"""Persistent Work Studio sessions, turns, diff-backed proposals, and decisions.

Backed by the unified workspace_id-scoped tables in scia_store so conversations,
tool traces, cited sources, artifact revision proposals (with optimistic 409
conflict checks and unified diffs), and human-confirmed decisions survive reloads
and stay strictly tenant-isolated.
"""
from __future__ import annotations

import difflib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from scia_store.archive_repo import UnifiedArchiveRepository, _require_workspace


class ProposalConflictError(ValueError):
    """Raised when an artifact was edited after a revision proposal was created (HTTP 409)."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _derive_thread_title(raw_text: str, max_len: int = 68) -> str:
    """Turn a raw user prompt into a crisp, human-readable active-work thread title."""
    text = str(raw_text or "").strip()
    if "User request:\n" in text:
        text = text.split("User request:\n", 1)[-1].strip()
    # Use first non-empty line, collapsing whitespace and stripping leading markdown markers
    first_line = ""
    for line in text.splitlines():
        cleaned = " ".join(line.strip().lstrip("#>-*• ").split())
        if cleaned:
            first_line = cleaned
            break
    if not first_line:
        return "Untitled work thread"
    if len(first_line) <= max_len:
        return first_line.rstrip(".,;: ") or first_line
    cut = first_line[: max_len - 1]
    if " " in cut[20:]:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(".,;: ") + "…"


def _clean_preview(raw_text: str, max_len: int = 160) -> str:
    text = str(raw_text or "").strip()
    if "User request:\n" in text:
        text = text.split("User request:\n", 1)[-1].strip()
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 1].rstrip() + "…"


def _ensure_session_columns(conn) -> None:
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(work_sessions)").fetchall()}
    if "title" not in cols:
        conn.execute("ALTER TABLE work_sessions ADD COLUMN title TEXT NOT NULL DEFAULT ''")
    if "pinned" not in cols:
        conn.execute("ALTER TABLE work_sessions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")


def compute_unified_diff(old_text: str, new_text: str, title: str = "artifact") -> str:
    old_lines = str(old_text or "").splitlines(keepends=True)
    new_lines = str(new_text or "").splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"{title} (current)",
            tofile=f"{title} (proposed)",
            lineterm="\n",
        )
    )


class WorkSessionRepository:
    """Workspace-scoped repository for persistent Work Studio state."""

    def __init__(self, archive_repo: UnifiedArchiveRepository):
        self.archive = archive_repo
        self.db = archive_repo.db

    def create_or_get_session(
        self,
        workspace_id: str,
        *,
        session_id: str | None = None,
        project_id: str | None = None,
        seed_id: str | None = None,
        runtime_kind: str = "builtin",
        model_id: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        ws = _require_workspace(workspace_id)
        now = _now()
        clean_title = " ".join(str(title or "").split())[:100]
        with self.db.connect() as conn:
            _ensure_session_columns(conn)
            if session_id:
                existing = conn.execute(
                    "SELECT * FROM work_sessions WHERE workspace_id = ? AND id = ?",
                    (ws, session_id),
                ).fetchone()
                if existing:
                    out = dict(existing)
                    out["pinned"] = bool(out.get("pinned", 0))
                    return out
                raise KeyError("Work session not found in workspace")
            if project_id:
                conn.execute(
                    """INSERT OR IGNORE INTO projects(id, workspace_id, name, status, goal_summary, created_at, updated_at)
                       VALUES(?, ?, ?, 'active', '', ?, ?)""",
                    (str(project_id), ws, str(project_id), now, now),
                )
            sid = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO work_sessions(id, workspace_id, project_id, seed_id, runtime_kind, model_id, title, pinned, created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (sid, ws, project_id, seed_id, runtime_kind, model_id, clean_title, now, now),
            )
            row = conn.execute("SELECT * FROM work_sessions WHERE id = ?", (sid,)).fetchone()
        out = dict(row)
        out["pinned"] = bool(out.get("pinned", 0))
        return out

    def list_sessions(self, workspace_id: str, limit: int = 50, *, project_id: str | None = None) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        lim = max(1, min(int(limit), 100))
        pid = str(project_id or "").strip()
        with self.db.connect() as conn:
            _ensure_session_columns(conn)
            where = "WHERE s.workspace_id = ? AND s.project_id = ?" if pid else "WHERE s.workspace_id = ?"
            params = (ws, pid, lim) if pid else (ws, lim)
            rows = conn.execute(
                f"""SELECT s.*,
                          (SELECT COUNT(*) FROM work_turns t WHERE t.session_id = s.id AND t.workspace_id = s.workspace_id) AS turn_count,
                          (SELECT t.content FROM work_turns t WHERE t.session_id = s.id AND t.workspace_id = s.workspace_id AND t.role = 'user' ORDER BY t.ordinal ASC LIMIT 1) AS first_user_msg,
                          (SELECT t.content FROM work_turns t WHERE t.session_id = s.id AND t.workspace_id = s.workspace_id ORDER BY t.ordinal DESC LIMIT 1) AS last_msg,
                          (SELECT t.role FROM work_turns t WHERE t.session_id = s.id AND t.workspace_id = s.workspace_id ORDER BY t.ordinal DESC LIMIT 1) AS last_role,
                          (SELECT COUNT(*) FROM work_proposals p WHERE p.session_id = s.id AND p.workspace_id = s.workspace_id AND p.status = 'pending') AS pending_proposals
                   FROM work_sessions s
                   {where}
                   ORDER BY s.pinned DESC, s.updated_at DESC
                   LIMIT ?""",
                params,
            ).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            first_user = d.pop("first_user_msg", None) or ""
            last_msg = d.pop("last_msg", None) or ""
            last_role = d.pop("last_role", None) or ""
            raw_title = (d.get("title") or "").strip()
            d["title"] = raw_title or (_derive_thread_title(first_user) if first_user else "Untitled work thread")
            d["pinned"] = bool(d.get("pinned", 0))
            d["turn_count"] = int(d.get("turn_count") or 0)
            d["pending_proposals"] = int(d.get("pending_proposals") or 0)
            d["preview"] = _clean_preview(last_msg or first_user)
            d["last_role"] = last_role
            results.append(d)
        return results

    def update_session(
        self,
        workspace_id: str,
        session_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
    ) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            _ensure_session_columns(conn)
            existing = conn.execute(
                "SELECT * FROM work_sessions WHERE workspace_id = ? AND id = ?",
                (ws, session_id),
            ).fetchone()
            if not existing:
                return None
            new_title = existing["title"]
            if title is not None:
                cleaned = " ".join(str(title).split())[:100]
                if not cleaned:
                    raise ValueError("Thread title cannot be empty")
                new_title = cleaned
            new_pinned = int(existing["pinned"] or 0) if pinned is None else (1 if pinned else 0)
            conn.execute(
                "UPDATE work_sessions SET title = ?, pinned = ?, updated_at = ? WHERE workspace_id = ? AND id = ?",
                (new_title, new_pinned, _now(), ws, session_id),
            )
            row = conn.execute(
                "SELECT * FROM work_sessions WHERE workspace_id = ? AND id = ?",
                (ws, session_id),
            ).fetchone()
        out = dict(row)
        out["pinned"] = bool(out.get("pinned", 0))
        return out

    def append_turn(
        self,
        workspace_id: str,
        session_id: str,
        role: str,
        content: str,
        *,
        tool_trace: list[dict[str, Any]] | None = None,
        cited_sources: list[dict[str, Any]] | None = None,
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ws = _require_workspace(workspace_id)
        now = _now()
        with self.db.connect() as conn:
            _ensure_session_columns(conn)
            sess = conn.execute(
                "SELECT id, title FROM work_sessions WHERE workspace_id = ? AND id = ?",
                (ws, session_id),
            ).fetchone()
            if not sess:
                raise KeyError("Work session not found in workspace")
            max_ord = conn.execute(
                "SELECT COALESCE(MAX(ordinal), -1) FROM work_turns WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            turn_id = uuid.uuid4().hex
            ordinal = int(max_ord) + 1
            conn.execute(
                """INSERT INTO work_turns(
                       id, workspace_id, session_id, ordinal, role, content,
                       tool_trace_json, cited_sources_json, usage_json, created_at
                   ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    turn_id, ws, session_id, ordinal, role, content,
                    json.dumps(tool_trace or [], ensure_ascii=False),
                    json.dumps(cited_sources or [], ensure_ascii=False),
                    json.dumps(usage or {}, ensure_ascii=False),
                    now,
                ),
            )
            current_title = (sess["title"] or "").strip()
            if role == "user" and not current_title:
                auto_title = _derive_thread_title(content)
                conn.execute(
                    "UPDATE work_sessions SET title = ?, updated_at = ? WHERE id = ?",
                    (auto_title, now, session_id),
                )
            else:
                conn.execute("UPDATE work_sessions SET updated_at = ? WHERE id = ?", (now, session_id))
            row = conn.execute("SELECT * FROM work_turns WHERE id = ?", (turn_id,)).fetchone()
        return self._decode_turn(row)

    @staticmethod
    def _decode_turn(row) -> dict[str, Any]:
        d = dict(row)
        d["tool_trace"] = json.loads(d.pop("tool_trace_json") or "[]")
        d["cited_sources"] = json.loads(d.pop("cited_sources_json") or "[]")
        d["usage"] = json.loads(d.pop("usage_json") or "{}")
        return d

    @staticmethod
    def _decode_proposal(row) -> dict[str, Any]:
        d = dict(row)
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
        d["evidence_refs"] = json.loads(d.pop("evidence_refs_json") or "[]")
        return d

    def get_session(self, workspace_id: str, session_id: str) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            _ensure_session_columns(conn)
            sess = conn.execute(
                "SELECT * FROM work_sessions WHERE workspace_id = ? AND id = ?",
                (ws, session_id),
            ).fetchone()
            if not sess:
                return None
            turns = conn.execute(
                "SELECT * FROM work_turns WHERE workspace_id = ? AND session_id = ? ORDER BY ordinal ASC",
                (ws, session_id),
            ).fetchall()
            proposals = conn.execute(
                "SELECT * FROM work_proposals WHERE workspace_id = ? AND session_id = ? ORDER BY created_at ASC, rowid ASC",
                (ws, session_id),
            ).fetchall()
        decoded_turns = [self._decode_turn(t) for t in turns]
        sess_dict = dict(sess)
        first_user = next((t["content"] for t in decoded_turns if t.get("role") == "user"), "")
        sess_dict["title"] = (sess_dict.get("title") or "").strip() or (
            _derive_thread_title(first_user) if first_user else "Untitled work thread"
        )
        sess_dict["pinned"] = bool(sess_dict.get("pinned", 0))
        sess_dict["turn_count"] = len(decoded_turns)
        return {
            "session": sess_dict,
            "turns": decoded_turns,
            "proposals": [self._decode_proposal(p) for p in proposals],
        }

    def create_revision_proposal(
        self,
        workspace_id: str,
        session_id: str,
        artifact_id: str,
        proposed_content_md: str,
        summary: str = "",
        evidence_refs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ws = _require_workspace(workspace_id)
        artifact = self.archive.get_artifact(ws, artifact_id)
        if not artifact:
            raise KeyError("Artifact not found in workspace")
        content = str(proposed_content_md or "").strip()
        if not content:
            raise ValueError("Proposed revised content is required")
        diff_text = compute_unified_diff(artifact["content_md"], content, title=artifact["title"])
        payload = {
            "artifact_id": artifact_id,
            "title": artifact["title"],
            "summary": " ".join(str(summary or "").split())[:300],
            "proposed_content_md": content[:200000],
            "unified_diff": diff_text,
        }
        return self._insert_proposal(
            ws, session_id, "artifact_revision", payload, evidence_refs=evidence_refs,
            base_version=int(artifact["current_version"]),
        )

    def create_decision_proposal(
        self,
        workspace_id: str,
        session_id: str,
        statement: str,
        rationale: str = "",
        *,
        project_id: str | None = None,
        seed_id: str | None = None,
        evidence_refs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ws = _require_workspace(workspace_id)
        stmt = " ".join(str(statement or "").split())[:400]
        if not stmt:
            raise ValueError("Decision statement is required")
        payload = {
            "statement": stmt,
            "rationale": " ".join(str(rationale or "").split())[:1000],
            "project_id": project_id,
            "seed_id": seed_id,
        }
        return self._insert_proposal(ws, session_id, "decision", payload, evidence_refs=evidence_refs)

    def _insert_proposal(
        self,
        workspace_id: str,
        session_id: str,
        kind: str,
        payload: dict[str, Any],
        *,
        evidence_refs: list[dict[str, Any]] | None = None,
        base_version: int | None = None,
    ) -> dict[str, Any]:
        now = _now()
        pid = uuid.uuid4().hex
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO work_proposals(
                       id, workspace_id, session_id, kind, base_version,
                       payload_json, evidence_refs_json, status, created_at
                   ) VALUES(?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                (
                    pid, workspace_id, session_id, kind, base_version,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(evidence_refs or [], ensure_ascii=False),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM work_proposals WHERE id = ?", (pid,)).fetchone()
        return self._decode_proposal(row)

    def resolve_proposal(
        self,
        workspace_id: str,
        proposal_id: str,
        action: str,
        *,
        actor_id: str = "owner",
    ) -> dict[str, Any] | None:
        ws = _require_workspace(workspace_id)
        act = str(action or "").strip().lower()
        if act not in {"accept", "dismiss"}:
            raise ValueError("Proposal resolution action must be 'accept' or 'dismiss'")

        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM work_proposals WHERE workspace_id = ? AND id = ?",
                (ws, proposal_id),
            ).fetchone()
            if not row:
                return None
            if row["status"] != "pending":
                raise ProposalConflictError(f"Proposal is already {row['status']}")
            proposal = self._decode_proposal(row)

        if act == "dismiss":
            now = _now()
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE work_proposals SET status = 'dismissed', resolved_by = ?, resolved_at = ? WHERE workspace_id = ? AND id = ?",
                    (actor_id, now, ws, proposal_id),
                )
                updated = conn.execute("SELECT * FROM work_proposals WHERE id = ?", (proposal_id,)).fetchone()
            return {"proposal": self._decode_proposal(updated), "artifact": None, "decision": None}

        # Action == "accept"
        now = _now()
        created_artifact = None
        created_decision = None

        if proposal["kind"] == "artifact_revision":
            art_id = proposal["payload"]["artifact_id"]
            current = self.archive.get_artifact(ws, art_id)
            if not current:
                raise KeyError("Target artifact no longer exists")
            if proposal["base_version"] is not None and int(current["current_version"]) != int(proposal["base_version"]):
                raise ProposalConflictError(
                    f"Artifact was edited since this revision was proposed (expected v{proposal['base_version']}, current v{current['current_version']})"
                )
            created_artifact = self.archive.save_artifact(
                ws,
                kind=current["kind"],
                title=current["title"],
                content_md=proposal["payload"]["proposed_content_md"],
                evidence_manifest=proposal["evidence_refs"] or current["evidence_manifest"],
                artifact_id=art_id,
            )
        elif proposal["kind"] == "decision":
            dec_id = uuid.uuid4().hex
            with self.db.connect() as conn:
                conn.execute(
                    """INSERT INTO decisions(
                           id, workspace_id, project_id, seed_id, statement, rationale,
                           status, origin, accepted_by, accepted_at
                       ) VALUES(?, ?, ?, ?, ?, ?, 'active', 'assistant_proposed', ?, ?)""",
                    (
                        dec_id, ws, proposal["payload"].get("project_id"),
                        proposal["payload"].get("seed_id"),
                        proposal["payload"]["statement"],
                        proposal["payload"].get("rationale", ""),
                        actor_id, now,
                    ),
                )
                created_decision = dict(conn.execute("SELECT * FROM decisions WHERE id = ?", (dec_id,)).fetchone())
        else:
            raise ValueError(f"Unsupported proposal kind: {proposal['kind']}")

        with self.db.connect() as conn:
            conn.execute(
                "UPDATE work_proposals SET status = 'accepted', resolved_by = ?, resolved_at = ? WHERE workspace_id = ? AND id = ?",
                (actor_id, now, ws, proposal_id),
            )
            updated = conn.execute("SELECT * FROM work_proposals WHERE id = ?", (proposal_id,)).fetchone()
        return {
            "proposal": self._decode_proposal(updated),
            "artifact": created_artifact,
            "decision": created_decision,
        }

    def list_decisions(self, workspace_id: str, limit: int = 100) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE workspace_id = ? ORDER BY accepted_at DESC, rowid DESC LIMIT ?",
                (ws, max(1, min(int(limit), 250))),
            ).fetchall()
        return [dict(r) for r in rows]
