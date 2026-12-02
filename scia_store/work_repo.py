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
    ) -> dict[str, Any]:
        ws = _require_workspace(workspace_id)
        now = _now()
        with self.db.connect() as conn:
            if session_id:
                existing = conn.execute(
                    "SELECT * FROM work_sessions WHERE workspace_id = ? AND id = ?",
                    (ws, session_id),
                ).fetchone()
                if existing:
                    return dict(existing)
                raise KeyError("Work session not found in workspace")
            sid = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO work_sessions(id, workspace_id, project_id, seed_id, runtime_kind, model_id, created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                (sid, ws, project_id, seed_id, runtime_kind, model_id, now, now),
            )
            row = conn.execute("SELECT * FROM work_sessions WHERE id = ?", (sid,)).fetchone()
        return dict(row)

    def list_sessions(self, workspace_id: str, limit: int = 50) -> list[dict[str, Any]]:
        ws = _require_workspace(workspace_id)
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM work_sessions WHERE workspace_id = ? ORDER BY updated_at DESC LIMIT ?",
                (ws, max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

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
            sess = conn.execute(
                "SELECT id FROM work_sessions WHERE workspace_id = ? AND id = ?",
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
        return {
            "session": dict(sess),
            "turns": [self._decode_turn(t) for t in turns],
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
