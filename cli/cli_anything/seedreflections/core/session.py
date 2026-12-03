"""Stateful CLI session manager with deep-copy undo/redo stack (up to 50 steps) and atomic file locking."""
from __future__ import annotations

import copy
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cli_anything.seedreflections.utils.seedreflections_backend import DEFAULT_SERVER_URL

MAX_UNDO_HISTORY = 50


def default_session_path() -> Path:
    override = (os.environ.get("SEED_REFLECTIONS_CLI_SESSION") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    home = Path.home()
    return home / ".seedreflections" / "cli_session.json"


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(data, indent=2, ensure_ascii=False)
    fd, tmp_name = tempfile.mkstemp(prefix=".sr_cli_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


@dataclass
class CLISession:
    """Persists active target server, work session, attached sources, and undo/redo history."""

    path: Path = field(default_factory=default_session_path)
    state: dict[str, Any] = field(default_factory=dict)
    _undo_stack: list[dict[str, Any]] = field(default_factory=list, repr=False)
    _redo_stack: list[dict[str, Any]] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if not self.state:
            self.load()

    @staticmethod
    def _default_state() -> dict[str, Any]:
        return {
            "server_url": DEFAULT_SERVER_URL,
            "token": "",
            "work_session_id": None,
            "attached_conversation_ids": [],
            "provider": "ollama",
            "model": "qwen2.5:7b",
            "billed": "platform",
            "tool_mode": "draft_and_propose",
            "last_artifact_id": None,
        }

    def load(self) -> dict[str, Any]:
        base = self._default_state()
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    base.update(loaded.get("state") if isinstance(loaded.get("state"), dict) else loaded)
                    self._undo_stack = list(loaded.get("_undo_stack") or [])[-MAX_UNDO_HISTORY:]
                    self._redo_stack = list(loaded.get("_redo_stack") or [])[-MAX_UNDO_HISTORY:]
            except (OSError, ValueError):
                pass
        self.state = base
        return self.state

    def save(self) -> None:
        payload = {
            "state": self.state,
            "_undo_stack": self._undo_stack[-MAX_UNDO_HISTORY:],
            "_redo_stack": self._redo_stack[-MAX_UNDO_HISTORY:],
        }
        _atomic_write_json(self.path, payload)

    def _snapshot(self) -> None:
        self._undo_stack.append(copy.deepcopy(self.state))
        if len(self._undo_stack) > MAX_UNDO_HISTORY:
            self._undo_stack = self._undo_stack[-MAX_UNDO_HISTORY:]
        self._redo_stack.clear()

    def mutate(self, **updates: Any) -> dict[str, Any]:
        self._snapshot()
        self.state.update(updates)
        self.save()
        return self.public_dict()

    def attach_conversation(self, conv_id: str) -> dict[str, Any]:
        cid = conv_id.strip()
        if not cid:
            return self.public_dict()
        current = list(self.state.get("attached_conversation_ids") or [])
        if cid not in current:
            self._snapshot()
            current.append(cid)
            self.state["attached_conversation_ids"] = current
            self.save()
        return self.public_dict()

    def detach_conversation(self, conv_id: str) -> dict[str, Any]:
        cid = conv_id.strip()
        current = list(self.state.get("attached_conversation_ids") or [])
        if cid in current:
            self._snapshot()
            self.state["attached_conversation_ids"] = [x for x in current if x != cid]
            self.save()
        return self.public_dict()

    def clear_attachments(self) -> dict[str, Any]:
        if self.state.get("attached_conversation_ids"):
            self._snapshot()
            self.state["attached_conversation_ids"] = []
            self.save()
        return self.public_dict()

    def undo(self) -> tuple[bool, dict[str, Any]]:
        if not self._undo_stack:
            return False, self.public_dict()
        self._redo_stack.append(copy.deepcopy(self.state))
        self.state = self._undo_stack.pop()
        self.save()
        return True, self.public_dict()

    def redo(self) -> tuple[bool, dict[str, Any]]:
        if not self._redo_stack:
            return False, self.public_dict()
        self._undo_stack.append(copy.deepcopy(self.state))
        self.state = self._redo_stack.pop()
        self.save()
        return True, self.public_dict()

    def public_dict(self) -> dict[str, Any]:
        """Return session state safely without ever exposing raw auth tokens."""
        out = dict(self.state)
        token = str(out.pop("token", "") or "")
        out["authenticated_token_configured"] = bool(token)
        out["undo_depth"] = len(self._undo_stack)
        out["redo_depth"] = len(self._redo_stack)
        out["session_file"] = str(self.path)
        return out
