"""Multi-tenant SeedReflections <-> SRT1 Canonical V1.0 Continuity Bridge.

Wraps the standalone `srt1` package (`SeedClassIntelligence/SRT1`) with:
  - Per-workspace SQLite database isolation (`<data_dir>/srt1/<workspace_id>.db`)
  - Deterministic scope binding (`project:<id>` shared across all chats in an
    isolated project, or `session:<id>` per standalone workspace chat)
  - Model-backed free-prose reflection (`LLMProposer`) wired cleanly to
    SeedReflections' fast Qwen 4 / ModelGatewayV2 route, with automatic
    deterministic `RuleProposer` fallback (zero-cost, offline-safe, failure-isolated)
  - Bounded 7-op SRT1 contract (`observe`, `get_state`, `get_context`, `reclaim`,
    `checkpoint`, `verify`, `close_session`) + conservative `check_push` and
    Section 15 Context-Economy metrics.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable

from srt1 import LLMProposer, RuleProposer, SRT1, SourceEvent, render
from srt1.integration import TOOLS as SRT1_TOOLS, dispatch as srt1_dispatch
from srt1.push import render_push

logger = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_.-]+")

# Marker prefixes understood natively by RuleProposer (fast-path without needing an LLM call)
_EXPLICIT_MARKER_RE = re.compile(
    r"^\s*(?:INTENT|ORIGIN|EXPAND|NARROW|PIVOT|COMPLETE|DECISION|CONSTRAINT|DISCOVERY|"
    r"CONTENT|CONCEPT|DISTINCTION|QUESTION|UNRESOLVED|ASSUMPTION|SEED|REASONING|BRANCH|BRANCH_CLOSE|"
    r"CORRECTION|SUPERSEDE|RESOLVE|DEFER|ABANDON|RECLAIM|CONFIRM|FOCUS|POSITION|DIRECTION|"
    r"UNDERSTANDING|CONTINUATION)\b",
    re.IGNORECASE,
)


def _close_srt(srt: Any) -> None:
    try:
        close_fn = getattr(srt, "close", None)
        if callable(close_fn):
            close_fn()
            return
        store = getattr(srt, "store", None)
        db = getattr(store, "db", None)
        if db is not None:
            db.close()
    except Exception:
        pass


def _safe_ws_filename(workspace_id: str) -> str:
    cleaned = _SAFE_ID_RE.sub("_", (workspace_id or "local").strip())[:80]
    return cleaned or "local"


def srt1_tools_for_workspace() -> list[dict[str, Any]]:
    """Expose SRT1's bounded Pull tools using SeedReflections' `inputSchema` tool contract."""
    out: list[dict[str, Any]] = []
    for spec in SRT1_TOOLS:
        out.append(
            {
                "name": spec["name"],
                "description": spec["description"],
                "inputSchema": spec["input_schema"],
            }
        )
    return out


class SRT1Manager:
    """Thread-safe, multi-tenant manager for per-workspace SRT1 SQLite databases."""

    def __init__(self, base_dir: Path | str):
        self.root = Path(base_dir) / "srt1"
        self.root.mkdir(parents=True, exist_ok=True)
        self._locks_guard = threading.Lock()
        self._ws_locks: dict[str, threading.RLock] = {}

    def _lock_for(self, workspace_id: str) -> threading.RLock:
        key = _safe_ws_filename(workspace_id)
        with self._locks_guard:
            lock = self._ws_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._ws_locks[key] = lock
            return lock

    def db_path(self, workspace_id: str) -> Path:
        return self.root / f"{_safe_ws_filename(workspace_id)}.db"

    def _ensure_bindings_table(self, db_path: Path) -> None:
        con = sqlite3.connect(str(db_path), timeout=15.0)
        try:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS sr_stream_bindings (
                    scope_key TEXT PRIMARY KEY,
                    stream_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            con.commit()
        finally:
            con.close()

    def open_engine(
        self,
        workspace_id: str,
        *,
        completer: Callable[[str, str], str] | None = None,
    ) -> SRT1:
        path = self.db_path(workspace_id)
        proposer = (
            LLMProposer(completer, repair_attempts=0, capture_reasoning=True)
            if completer is not None
            else RuleProposer()
        )
        return SRT1(str(path), proposer=proposer)

    @staticmethod
    def scope_key(*, project_id: str | None = None, session_id: str | None = None) -> tuple[str, str]:
        pid = (project_id or "").strip()
        if pid:
            return f"project:{pid}", f"Project {pid[:8]}"
        sid = (session_id or "").strip()
        if sid:
            return f"session:{sid}", f"Workspace Thread {sid[:8]}"
        return "workspace:default", "Workspace Continuity"

    def ensure_stream(
        self,
        workspace_id: str,
        *,
        project_id: str | None = None,
        session_id: str | None = None,
        title: str | None = None,
    ) -> str:
        """Resolve or create the single ContinuityStream bound to this project or session."""
        key, default_title = self.scope_key(project_id=project_id, session_id=session_id)
        stream_title = (title or "").strip()[:140] or default_title
        lock = self._lock_for(workspace_id)
        with lock:
            path = self.db_path(workspace_id)
            srt = SRT1(str(path))
            try:
                self._ensure_bindings_table(path)
                con = sqlite3.connect(str(path), timeout=15.0)
                try:
                    row = con.execute(
                        "SELECT stream_id FROM sr_stream_bindings WHERE scope_key = ?",
                        (key,),
                    ).fetchone()
                    if row and row[0]:
                        existing_sid = str(row[0])
                        try:
                            srt.get_state(existing_sid)
                            return existing_sid
                        except Exception:
                            pass
                    new_sid = srt.create_stream(stream_title)
                    con.execute(
                        "INSERT OR REPLACE INTO sr_stream_bindings (scope_key, stream_id, title) VALUES (?, ?, ?)",
                        (key, new_sid, stream_title),
                    )
                    con.commit()
                    return new_sid
                finally:
                    con.close()
            finally:
                _close_srt(srt)

    def build_gateway_completer(
        self,
        gateway: Any,
        route: Any,
        *,
        workspace_id: str,
    ) -> Callable[[str, str], str] | None:
        """Build a low-cost reflection completer backed by SeedReflections' ModelGatewayV2 (Qwen 4 preferred)."""
        if gateway is None or route is None:
            return None
        # Choose cheapest reliable OpenRouter fast model (Qwen 4) when on platform OpenRouter so reflection costs ~$0.0001
        reflect_route = route
        try:
            from scia_api.model_gateway_v2 import ModelRoute

            if getattr(route, "provider", "") == "openrouter" and getattr(route, "billed", "") == "platform":
                reflect_model = (os.environ.get("SEED_SRT1_REFLECT_MODEL") or "qwen/qwen4-35b-a3b").strip()
                reflect_route = ModelRoute(
                    provider=route.provider,
                    model=reflect_model,
                    api_url=getattr(route, "api_url", ""),
                    api_key=getattr(route, "api_key", ""),
                    billed=getattr(route, "billed", "platform"),
                    max_tokens=900,
                    timeout=25.0,
                    fallback_models=("z-ai/glm-5.3-flash",),
                    zdr=bool(getattr(route, "zdr", True)),
                )
        except Exception:
            reflect_route = route

        def _complete(system_prompt: str, user_prompt: str) -> str:
            parts: list[str] = []
            msgs = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt[:9000]},
            ]
            for evt in gateway.stream_chat(reflect_route, msgs, [], caller="srt1_reflection"):
                if getattr(evt, "kind", "") == "delta" and getattr(evt, "text", ""):
                    parts.append(evt.text)
            return "".join(parts).strip()

        return _complete

    def observe(
        self,
        workspace_id: str,
        *,
        stream_id: str,
        content: str,
        source_type: str = "USER_INPUT",
        external_source_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        completer: Callable[[str, str], str] | None = None,
    ) -> dict[str, Any]:
        """Observe a source event into SRT1 with strict failure isolation (Sec. 14.1)."""
        text = (content or "").strip()
        if not text:
            return {"status": "SKIPPED", "reason": "empty"}
        # Fast-path explicit canonical markers straight through deterministic RuleProposer (0 tokens, 0 latency)
        use_completer = None if _EXPLICIT_MARKER_RE.match(text) else completer
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id, completer=use_completer)
            try:
                ev = SourceEvent(
                    content=text,
                    source_type=source_type,
                    external_source_id=external_source_id,
                    source_metadata=metadata or {},
                )
                try:
                    res = srt.observe(ev, stream_id)
                except Exception as exc:
                    # Sec 14.1: If LLM reflection fails, source is already preserved; retry with deterministic RuleProposer or return clean notice
                    logger.debug("SRT1 model reflection skipped/failed (%s); preserving source cleanly.", exc)
                    return {
                        "status": "PRESERVED_ONLY",
                        "error": str(exc)[:240],
                    }
                return {
                    "status": res.status,
                    "source_event_id": res.source_event_id,
                    "state_version": res.state_version,
                    "event_id": res.event_id,
                    "snapshot_id": res.snapshot_id,
                    "clarification_id": res.clarification_id,
                    "reasons": list(res.reasons or ()),
                }
            finally:
                _close_srt(srt)

    def get_context_package(
        self,
        workspace_id: str,
        *,
        stream_id: str,
        task: str,
        budget: int | None = 1800,
        exact_wording: bool = False,
    ) -> dict[str, Any]:
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                pkg = srt.get_context(stream_id, task, budget=budget, exact_wording=exact_wording)
                rendered = render(pkg)
                state = srt.get_state(stream_id)
                econ = srt.metrics(stream_id)
                return {
                    "stream_id": stream_id,
                    "package": pkg,
                    "rendered": rendered,
                    "state_version": int(state.get("state_version") or 0),
                    "summary": self._state_summary(stream_id, state, econ),
                }
            finally:
                _close_srt(srt)

    def check_push_draft(
        self,
        workspace_id: str,
        *,
        stream_id: str,
        draft_text: str,
    ) -> dict[str, Any] | None:
        if not (draft_text or "").strip():
            return None
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                packet = srt.check_push(stream_id, draft_text)
                if not packet:
                    return None
                return {
                    "packet": packet,
                    "rendered": render_push(packet),
                }
            finally:
                _close_srt(srt)

    def dispatch_tool(
        self,
        workspace_id: str,
        *,
        stream_id: str,
        tool_name: str,
        args: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                return srt1_dispatch(srt, stream_id, tool_name, args or {})
            finally:
                _close_srt(srt)

    def get_full_inspection(
        self,
        workspace_id: str,
        *,
        stream_id: str,
    ) -> dict[str, Any]:
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                state = srt.get_state(stream_id)
                econ = srt.metrics(stream_id)
                pending = srt.pending_clarifications(stream_id)
                return {
                    "stream_id": stream_id,
                    "state": state,
                    "metrics": econ,
                    "pending_clarifications": pending,
                    "summary": self._state_summary(stream_id, state, econ),
                }
            finally:
                _close_srt(srt)

    def reclaim_target(self, workspace_id: str, *, stream_id: str, target: str) -> dict[str, Any]:
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                return srt.reclaim(stream_id, target)
            finally:
                _close_srt(srt)

    def checkpoint(self, workspace_id: str, *, stream_id: str, reason: str = "manual_checkpoint") -> dict[str, Any]:
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                snap_id = srt.checkpoint(stream_id, reason)
                state = srt.get_state(stream_id)
                return {"snapshot_id": snap_id, "state_version": int(state.get("state_version") or 0)}
            finally:
                _close_srt(srt)

    def verify(self, workspace_id: str, *, stream_id: str, item_id: str | None = None) -> dict[str, Any]:
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                return srt.verify(stream_id, item_id)
            finally:
                _close_srt(srt)

    def answer_clarification(
        self,
        workspace_id: str,
        *,
        clarification_id: str,
        accept: bool,
        note: str = "",
    ) -> dict[str, Any]:
        lock = self._lock_for(workspace_id)
        with lock:
            srt = self.open_engine(workspace_id)
            try:
                res = srt.answer_clarification(clarification_id, accept=accept, note=note or None)
                return {
                    "status": res.status,
                    "state_version": res.state_version,
                    "event_id": res.event_id,
                    "reasons": list(res.reasons or ()),
                }
            finally:
                _close_srt(srt)

    @staticmethod
    def _state_summary(stream_id: str, state: dict[str, Any], econ: dict[str, Any]) -> dict[str, Any]:
        raw_intent = state.get("active_intent")
        intent_text = (
            raw_intent.get("text")
            if isinstance(raw_intent, dict)
            else (str(raw_intent) if raw_intent else None)
        )
        raw_cp = state.get("continuation_point")
        cp_text = (
            raw_cp.get("text") or raw_cp.get("summary")
            if isinstance(raw_cp, dict)
            else (str(raw_cp) if raw_cp else None)
        )
        return {
            "stream_id": stream_id,
            "state_version": int(state.get("state_version") or 0),
            "active_intent": intent_text,
            "current_focus": state.get("current_focus"),
            "continuation_point": cp_text,
            "decisions_count": len(state.get("governing_decisions") or []),
            "corrections_count": len(state.get("applicable_corrections") or []),
            "constraints_count": len(state.get("active_constraints") or []),
            "unresolved_count": len(state.get("unresolved_items") or []),
            "seeds_count": len(state.get("seeds") or []),
            "reasoning_traces_count": len(state.get("reasoning_traces") or []),
            "branches_count": len(state.get("branches") or []),
            "tokens_avoided": int(econ.get("context_tokens_avoided") or 0),
            "full_history_reads_avoided": int(econ.get("full_history_reads_avoided") or 0),
            "avg_package_size": int(econ.get("average_package_size") or 0),
            "state_only_pct": float(econ.get("pct_answered_from_current_state_only") or 0.0),
        }
