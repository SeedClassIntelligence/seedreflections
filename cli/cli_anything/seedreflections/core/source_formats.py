"""Read-only, provider-aware normalization of local AI conversation files.

This module deliberately has no server or credential dependency. Both the
installed SeedBridge companion and the in-app local connector use it.
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import ijson

CONVERSATION_SUFFIXES = {".json", ".jsonl"}
PROVIDER_SUFFIXES = {"aider": {".md"}}


def provider_catalog() -> dict[str, dict[str, Any]]:
    home = Path.home()
    appdata = Path(os.environ["APPDATA"]) if os.environ.get("APPDATA") else None
    localappdata = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else None
    codex_home = Path(os.environ.get("CODEX_HOME", str(home / ".codex")))
    claude_home = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(home / ".claude")))
    cowork = [p for p in (
        appdata / "Claude" if appdata else None,
        localappdata / "AnthropicClaude" if localappdata else None,
        home / "Library" / "Application Support" / "Claude" if sys.platform == "darwin" else None,
    ) if p]
    cursor = [p for p in (
        appdata / "Cursor" / "User" / "workspaceStorage" if appdata else None,
        home / "Library" / "Application Support" / "Cursor" / "User" / "workspaceStorage" if sys.platform == "darwin" else None,
    ) if p]
    return {
        "codex": {"name": "Codex", "paths": [codex_home / "sessions"]},
        "claude_code": {"name": "Claude Code", "paths": [claude_home / "projects"]},
        "claude_cowork": {"name": "Claude Cowork", "paths": cowork},
        "cursor": {"name": "Cursor", "paths": cursor},
        "gemini_cli": {"name": "Gemini CLI", "paths": [home / ".gemini" / "tmp"]},
        "jan": {"name": "Jan", "paths": [p for p in (
            appdata / "Jan" / "data" / "threads" if appdata else None,
            home / "Library" / "Application Support" / "Jan" / "data" / "threads" if sys.platform == "darwin" else None,
            home / ".local" / "share" / "Jan" / "data" / "threads" if os.name != "nt" else None,
        ) if p]},
        "aider": {"name": "Aider", "paths": []},
        "open_webui": {"name": "Open WebUI export", "paths": []},
        "librechat": {"name": "LibreChat export", "paths": []},
        "anythingllm": {"name": "AnythingLLM export", "paths": []},
        "folder": {"name": "AI or work folder", "paths": []},
    }


def eligible_file(path: Path, provider: str) -> bool:
    if provider == "aider":
        return path.name == ".aider.chat.history.md" or path.suffix.lower() in CONVERSATION_SUFFIXES
    return path.suffix.lower() in CONVERSATION_SUFFIXES


def conversation_message_count(conversation: dict[str, Any]) -> int | None:
    messages = conversation.get("messages") or conversation.get("chat_messages") or conversation.get("turns")
    if isinstance(messages, list):
        return len(messages)
    mapping = conversation.get("mapping")
    if isinstance(mapping, dict):
        return sum(1 for node in mapping.values() if isinstance(node, dict) and isinstance(node.get("message"), dict)
                   and _text(node["message"].get("content")).strip())
    return None


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, (_text(part) for part in value)))
    if isinstance(value, dict):
        for key in ("text", "value", "content", "parts"):
            if key in value:
                found = _text(value[key])
                if found:
                    return found
    return ""


def _record_message(record: dict[str, Any]) -> tuple[dict[str, Any], str]:
    payload = record.get("payload") if isinstance(record.get("payload"), dict) else None
    message = record.get("message") if isinstance(record.get("message"), dict) else None
    if message is None and payload and payload.get("type") == "message":
        message = payload
    if message is None and record.get("type") == "response_item" and payload:
        message = payload
    message = message or record
    role = str(message.get("role") or record.get("role") or "unknown").lower()
    if role in {"human", "model"}:
        role = "user" if role == "human" else "assistant"
    return message, role


def parse_jsonl_conversation(path: Path, root: Path, provider: str) -> dict[str, Any] | None:
    if provider == "gemini_cli":
        return _parse_gemini_jsonl(path, root)
    messages: list[dict[str, Any]] = []
    session_id = None
    title = None
    cwd = None
    with path.open("r", encoding="utf-8-sig") as stream:
        for line_number, raw_line in enumerate(stream, 1):
            if not raw_line.strip():
                continue
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at line {line_number}") from exc
            if not isinstance(record, dict):
                continue
            payload = record.get("payload") if isinstance(record.get("payload"), dict) else None
            session_id = session_id or record.get("sessionId") or record.get("session_id")
            cwd = cwd or record.get("cwd")
            if payload and record.get("type") == "session_meta":
                session_id = session_id or payload.get("id")
                cwd = cwd or payload.get("cwd")
            message, role = _record_message(record)
            if role not in {"user", "assistant", "system", "tool"}:
                continue
            content = _text(message.get("content") or message.get("text") or record.get("content"))
            if not content.strip():
                continue
            messages.append({
                "id": str(record.get("uuid") or record.get("id") or message.get("id") or f"line-{line_number}"),
                "parent_source_id": record.get("parentUuid") or record.get("parent_id") or message.get("parentId"),
                "role": role,
                "content": content,
                "created_at": record.get("timestamp") or record.get("created_at") or message.get("created_at"),
            })
            if not title and role == "user":
                title = " ".join(content.split())[:100]
    if not messages:
        return None
    relative = path.relative_to(root).as_posix()
    return {
        "id": str(session_id or f"{provider}:{relative}"),
        "title": title or path.stem,
        "source_platform": provider,
        "source_path": relative,
        "project_path": cwd,
        "messages": messages,
        "updated_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    }


def _parse_gemini_jsonl(path: Path, root: Path) -> dict[str, Any] | None:
    """Replay Gemini CLI's append, patch, checkpoint, and rewind records."""
    metadata: dict[str, Any] = {}
    messages: dict[str, dict[str, Any]] = {}

    def add_message(value: Any) -> None:
        if isinstance(value, dict) and value.get("type") in {"user", "gemini"} and value.get("id") is not None:
            messages[str(value["id"])] = dict(value)

    def apply_patch(value: Any) -> None:
        if not isinstance(value, dict) or value.get("id") is None:
            return
        message = messages.get(str(value["id"]))
        if message is not None and "content" in value:
            message["content"] = value["content"]

    with path.open("r", encoding="utf-8-sig") as stream:
        for line_number, raw_line in enumerate(stream, 1):
            if not raw_line.strip():
                continue
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid Gemini CLI JSONL at line {line_number}") from exc
            if not isinstance(record, dict):
                continue
            if "$set" in record:
                update = record["$set"]
                if not isinstance(update, dict):
                    raise ValueError(f"Invalid Gemini CLI metadata at line {line_number}")
                if isinstance(update.get("messages"), list):
                    messages.clear()
                    for item in update["messages"]:
                        add_message(item)
                metadata.update({key: value for key, value in update.items() if key != "messages"})
            elif "$rewindTo" in record:
                rewind_id = str(record["$rewindTo"])
                ordered = list(messages)
                if rewind_id in messages:
                    for message_id in ordered[ordered.index(rewind_id):]:
                        del messages[message_id]
                else:
                    messages.clear()
            elif "$patch" in record:
                change = record["$patch"]
                if not isinstance(change, dict):
                    raise ValueError(f"Invalid Gemini CLI patch at line {line_number}")
                apply_patch(change)
                for update in change.get("updates") or []:
                    apply_patch(update)
                for message_id in change.get("removeIds") or []:
                    messages.pop(str(message_id), None)
                order = [str(item) for item in change.get("orderIds") or []]
                if order:
                    ordered = {key: value for key, value in messages.items() if key not in order}
                    ordered.update({key: messages[key] for key in order if key in messages})
                    messages = ordered
            elif record.get("type") in {"user", "gemini"}:
                add_message(record)
            elif isinstance(record.get("sessionId"), str):
                metadata.update({key: value for key, value in record.items() if key != "messages"})
                for item in record.get("messages") or []:
                    add_message(item)

    normalized = []
    for item in messages.values():
        content = _text(item.get("content"))
        if not content.strip():
            continue
        normalized.append({
            "id": str(item["id"]),
            "role": "user" if item["type"] == "user" else "assistant",
            "content": content,
            "created_at": item.get("timestamp"),
        })
    if not normalized:
        return None
    relative = path.relative_to(root).as_posix()
    first_user = next((message["content"] for message in normalized if message["role"] == "user"), None)
    return {
        "id": str(metadata.get("sessionId") or f"gemini_cli:{relative}"),
        "title": " ".join(first_user.split())[:100] if first_user else path.stem,
        "source_platform": "gemini_cli",
        "source_path": relative,
        "messages": normalized,
        "updated_at": metadata.get("lastUpdated") or datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    }


_AIDER_START = re.compile(r"^# aider chat started at (.+)$")


def parse_aider_history(path: Path, root: Path) -> list[dict[str, Any]]:
    """Parse Aider's documented Markdown history, retaining its session breaks."""
    relative = path.relative_to(root).as_posix()
    conversations: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    current_role: str | None = None
    current_lines: list[str] = []
    start = None
    title = None

    def flush_message() -> None:
        nonlocal current_lines, title
        content = "\n".join(current_lines).strip()
        if current_role and content:
            messages.append({"id": f"m{len(messages) + 1}", "role": current_role, "content": content})
            if current_role == "user" and title is None:
                title = " ".join(content.split())[:100]
        current_lines = []

    def flush_session() -> None:
        nonlocal messages, start, title
        flush_message()
        if messages:
            index = len(conversations) + 1
            conversations.append({
                "id": f"aider:{relative}:{index}",
                "title": title or f"Aider session {index}",
                "source_platform": "aider",
                "source_path": relative,
                "created_at": start,
                "messages": messages,
            })
        messages = []
        title = None

    for line in path.read_text(encoding="utf-8-sig").splitlines():
        marker = _AIDER_START.match(line)
        if marker:
            flush_session()
            start = marker.group(1)
            current_role = None
            continue
        if line.startswith("#### "):
            if current_role != "user":
                flush_message()
                current_lines = []
            current_role = "user"
            current_lines.append(line[5:])
        elif line.startswith("> "):
            if current_role != "tool":
                flush_message()
            current_role = "tool"
            current_lines.append(line[2:])
        elif line.startswith("# "):
            continue
        elif current_role == "user":
            if line.strip():
                flush_message()
                current_role = "assistant"
                current_lines = [line]
        elif current_role == "tool" and line.strip():
            flush_message()
            current_role = "assistant"
            current_lines = [line]
        elif current_role in {"assistant", "tool"}:
            current_lines.append(line)
    flush_session()
    return conversations


def _open_webui_conversation(item: dict[str, Any], index: int) -> dict[str, Any] | None:
    chat = item.get("chat") if isinstance(item.get("chat"), dict) else item
    history = chat.get("history") if isinstance(chat.get("history"), dict) else {}
    nodes = history.get("messages")
    if not isinstance(nodes, dict):
        return None
    messages = []
    for key, node in nodes.items():
        if not isinstance(node, dict):
            continue
        role = str(node.get("role") or "unknown")
        content = _text(node.get("content"))
        if content.strip():
            messages.append({
                "id": str(node.get("id") or key), "parent_source_id": node.get("parentId"),
                "role": role, "content": content,
                "created_at": node.get("timestamp"),
            })
    if not messages:
        return None
    def order(message: dict[str, Any]) -> tuple[float, str]:
        value = message.get("created_at")
        try:
            when = float(value)
        except (TypeError, ValueError):
            try:
                when = datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                when = 0.0
        return when, message["id"]

    messages.sort(key=order)
    return {
        "id": str(item.get("id") or chat.get("id") or f"open-webui-{index}"),
        "title": chat.get("title") or item.get("title") or f"Conversation {index}",
        "source_platform": "open_webui", "messages": messages,
        "models": chat.get("models") or [],
    }


def _normalize_json_item(item: Any, provider: str, index: int, relative: str) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    if provider == "open_webui" or isinstance(item.get("chat"), dict) and isinstance(item["chat"].get("history"), dict):
        item = _open_webui_conversation(item, index)
    elif not (isinstance(item.get("messages"), list) or isinstance(item.get("chat_messages"), list) or isinstance(item.get("mapping"), dict) or isinstance(item.get("turns"), list) or "chunkedPrompt" in item or "safeHtmlItem" in item):
        return None
    if item is None:
        return None
    if provider == "gemini_cli" and isinstance(item.get("messages"), list):
        item = {**item, "id": item.get("sessionId") or item.get("id"),
                "messages": [{**message, "role": "assistant" if message.get("type") == "gemini" else message.get("type"),
                              "content": _text(message.get("content"))} for message in item["messages"] if isinstance(message, dict) and message.get("type") in {"user", "gemini"}]}
    if provider == "folder":
        if isinstance(item.get("mapping"), dict):
            platform = "chatgpt"
        elif isinstance(item.get("chat_messages"), list):
            platform = "claude"
        elif "chunkedPrompt" in item or "safeHtmlItem" in item:
            platform = "gemini"
        else:
            platform = "generic"
    else:
        platform = provider
    original_id = item.get("id") or item.get("uuid") or item.get("conversation_id")
    if original_id is None:
        digest = hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]
        original_id = f"conversation-{digest}"
    return {**item, "id": original_id, "source_platform": item.get("source_platform") or platform,
            "source_path": relative}


def iter_conversations_from_file(path: Path, root: Path, provider: str):
    """Yield one conversation at a time from large JSON arrays and known logs."""
    relative = path.relative_to(root).as_posix()
    if provider == "aider" and path.name == ".aider.chat.history.md":
        yield from parse_aider_history(path, root)
        return
    if path.suffix.lower() == ".jsonl":
        conv = parse_jsonl_conversation(path, root, provider)
        if conv:
            yield conv
        return
    if path.suffix.lower() != ".json":
        return
    with path.open("rb") as stream:
        lead = stream.read(64).lstrip(b"\xef\xbb\xbf \t\r\n")
        first = lead[:1]
    if first == b"[":
        prefixes = ["item"]
    elif first == b"{":
        prefixes = ["conversations.item", "data.item"]
    else:
        raise ValueError("JSON must start with an array or object")
    found = False
    for prefix in prefixes:
        with path.open("rb") as stream:
            for index, item in enumerate(ijson.items(stream, prefix, use_float=True), 1):
                found = True
                normalized = _normalize_json_item(item, provider, index, relative)
                if normalized:
                    yield normalized
        if found:
            return
    if first == b"{":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        raw = data.get("conversation") if isinstance(data, dict) and isinstance(data.get("conversation"), dict) else data
        normalized = _normalize_json_item(raw, provider, 1, relative)
        if normalized:
            yield normalized


def conversations_from_file(path: Path, root: Path, provider: str) -> list[dict[str, Any]]:
    return list(iter_conversations_from_file(path, root, provider))
