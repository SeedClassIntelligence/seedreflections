"""Persistent per-workspace Working Memory for SeedReflections Workspace AI.

Automatically injects a compact, bounded brief of the user's active projects, confirmed
ideas/decisions, archive totals, and explicit remembered notes into every Workspace turn so
sessions feel continuous without requiring manual @-citations on every message.
"""
from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_MEMORY_NOTES_PER_WORKSPACE = 30
MAX_NOTE_CONTENT_CHARS = 500
MAX_MEMORY_BLOCK_CHARS = 2600


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class WorkingMemoryStore:
    """Tenant-scoped persistent memory notes stored in SQLite."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS workspace_memory_notes(
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    note_key TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'agent',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(workspace_id, note_key)
                )"""
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ws_mem_notes_ws ON workspace_memory_notes(workspace_id, updated_at DESC)"
            )

    def upsert_note(
        self,
        workspace_id: str,
        key: str,
        content: str,
        *,
        category: str = "general",
        source: str = "agent",
    ) -> dict[str, Any]:
        ws = str(workspace_id or "").strip()
        k = str(key or "").strip()[:80]
        text = str(content or "").strip()[:MAX_NOTE_CONTENT_CHARS]
        cat = str(category or "general").strip().lower()[:40] or "general"
        if not ws or not k or not text:
            raise ValueError("Memory note key and content are required.")

        now = _now()
        with closing(self._connect()) as conn, conn:
            existing = conn.execute(
                "SELECT id FROM workspace_memory_notes WHERE workspace_id = ? AND note_key = ?",
                (ws, k),
            ).fetchone()
            if existing:
                nid = str(existing["id"])
                conn.execute(
                    "UPDATE workspace_memory_notes SET category = ?, content = ?, source = ?, updated_at = ? WHERE id = ?",
                    (cat, text, source, now, nid),
                )
            else:
                count_row = conn.execute(
                    "SELECT COUNT(*) AS n FROM workspace_memory_notes WHERE workspace_id = ?",
                    (ws,),
                ).fetchone()
                if count_row and int(count_row["n"]) >= MAX_MEMORY_NOTES_PER_WORKSPACE:
                    # Evict oldest note to stay cleanly bounded.
                    oldest = conn.execute(
                        "SELECT id FROM workspace_memory_notes WHERE workspace_id = ? ORDER BY updated_at ASC LIMIT 1",
                        (ws,),
                    ).fetchone()
                    if oldest:
                        conn.execute("DELETE FROM workspace_memory_notes WHERE id = ?", (oldest["id"],))
                nid = uuid.uuid4().hex
                conn.execute(
                    """INSERT INTO workspace_memory_notes(id, workspace_id, note_key, category, content, source, created_at, updated_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                    (nid, ws, k, cat, text, source, now, now),
                )
            row = conn.execute("SELECT * FROM workspace_memory_notes WHERE id = ?", (nid,)).fetchone()
        return dict(row) if row else {"id": nid, "workspace_id": ws, "note_key": k, "category": cat, "content": text}

    def list_notes(self, workspace_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        ws = str(workspace_id or "").strip()
        if not ws:
            return []
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM workspace_memory_notes WHERE workspace_id = ? ORDER BY updated_at DESC LIMIT ?",
                (ws, max(1, min(int(limit), MAX_MEMORY_NOTES_PER_WORKSPACE))),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_note(self, workspace_id: str, note_id: str) -> bool:
        ws = str(workspace_id or "").strip()
        nid = str(note_id or "").strip()
        if not ws or not nid:
            return False
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM workspace_memory_notes WHERE workspace_id = ? AND (id = ? OR note_key = ?)",
                (ws, nid, nid),
            )
        return cur.rowcount > 0


def build_working_memory_block(
    runtime: Any,
    workspace_id: str,
    memory_store: WorkingMemoryStore | None = None,
    *,
    project_id: str | None = None,
    project_meta: dict[str, Any] | None = None,
    project_instructions: str = "",
    allowed_conv_ids: set[str] | None = None,
) -> tuple[str, dict[str, int]]:
    """Assemble a concise, strictly bounded Workspace Memory brief (isolated when `project_id` is active)."""
    from scia_api import archive_bridge

    lines: list[str] = []
    stats = {"notes": 0, "projects": 0, "seeds": 0, "decisions": 0, "conversations": 0}
    pid = str(project_id or "").strip()

    if pid:
        pname = str((project_meta or {}).get("name") or pid).strip()
        pdesc = str((project_meta or {}).get("description") or "").strip()
        lines.append(f"ACTIVE ISOLATED PROJECT: {pname}" + (f" — {pdesc}" if pdesc else ""))
        stats["projects"] = 1
        if project_instructions.strip():
            lines.append("Project Custom Instructions (follow strictly for this project):")
            lines.append(project_instructions.strip()[:1400])

    try:
        all_notes = memory_store.list_notes(workspace_id, limit=30) if memory_store else []
        if pid:
            proj_cat = f"project:{pid}"
            notes = [n for n in all_notes if str(n.get("category") or "").strip() == proj_cat][:12]
        else:
            notes = [n for n in all_notes if not str(n.get("category") or "").startswith("project:")][:12]
        stats["notes"] = len(notes)
        if notes:
            header = "Project Memory Notes:" if pid else "Standing Workspace Memory (user preferences, goals, & pinned facts):"
            lines.append(header)
            for n in notes:
                lines.append(f"- [{n.get('category', 'general')}] {n.get('note_key')}: {n.get('content')}")
    except Exception:
        pass

    try:
        ws_data = archive_bridge.get_workspace_snapshot(runtime, workspace_id) if hasattr(archive_bridge, "get_workspace_snapshot") else {}
        if not ws_data:
            import workspace_store
            ws_data = workspace_store.load_workspace(workspace_id) or {}
        if pid:
            seeds = [s for s in (ws_data.get("seeds") or []) if str(s.get("project_id") or "") == pid][:8]
            decisions = [d for d in (ws_data.get("decisions") or []) if str(d.get("project_id") or "") == pid][:6]
            projects = []
        else:
            projects = (ws_data.get("projects") or [])[:6]
            seeds = (ws_data.get("seeds") or [])[:8]
            decisions = (ws_data.get("decisions") or [])[:6]
            stats["projects"] = len(projects)
        stats["seeds"] = len(seeds)
        stats["decisions"] = len(decisions)
        if projects:
            lines.append("Active Projects:")
            for p in projects:
                name = str(p.get("name") or "").strip()
                purpose = str(p.get("purpose") or p.get("description") or "").strip()[:120]
                if name:
                    lines.append(f"- {name}" + (f": {purpose}" if purpose else ""))
        if decisions:
            lines.append("Confirmed Project Decisions:" if pid else "Confirmed Decisions:")
            for d in decisions:
                stmt = str(d.get("decision_statement") or d.get("statement") or d.get("title") or "").strip()[:160]
                if stmt:
                    lines.append(f"- {stmt}")
        if seeds:
            lines.append("Confirmed Project Ideas / Seeds:" if pid else "Confirmed Ideas / Seeds:")
            for s in seeds:
                title = str(s.get("title") or "").strip()[:120]
                if title:
                    lines.append(f"- {title}")
    except Exception:
        pass

    try:
        if pid and allowed_conv_ids is not None:
            stats["conversations"] = len(allowed_conv_ids)
            lines.append(
                f"Isolated Project Archive: {stats['conversations']} source conversation(s)/doc(s) assigned to this project. "
                "Archive search and analytics are strictly scoped to this project only."
            )
        else:
            _rows, total_convs = archive_bridge.list_conversations(runtime, workspace_id, query="", limit=1, offset=0)
            stats["conversations"] = int(total_convs or 0)
            if stats["conversations"] > 0:
                lines.append(
                    f"Archive Inventory: {stats['conversations']} imported conversation(s) available via search_archive / read_conversation."
                )
    except Exception:
        pass

    if not lines:
        return "", stats

    block = (
        "\n\n<workspace_working_memory>\n"
        + "\n".join(lines)[:MAX_MEMORY_BLOCK_CHARS]
        + "\n</workspace_working_memory>"
    )
    return block, stats
