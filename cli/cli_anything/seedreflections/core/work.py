"""Streaming Work Studio turns, persistent sessions, diff proposals, decisions, and model catalog."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from cli_anything.seedreflections.utils.seedreflections_backend import SeedReflectionsBackend


def model_options(backend: SeedReflectionsBackend) -> dict[str, Any]:
    return backend.get("/api/v2/work/model-options")


def list_sessions(backend: SeedReflectionsBackend, limit: int = 30) -> dict[str, Any]:
    return backend.get("/api/v2/work/sessions", params={"limit": limit})


def get_session(backend: SeedReflectionsBackend, session_id: str) -> dict[str, Any]:
    return backend.get(f"/api/v2/work/sessions/{session_id}")


def delete_session(backend: SeedReflectionsBackend, session_id: str) -> dict[str, Any]:
    return backend.delete(f"/api/v2/work/sessions/{session_id}")


def list_decisions(backend: SeedReflectionsBackend, limit: int = 100) -> dict[str, Any]:
    return backend.get("/api/v2/decisions", params={"limit": limit})


def resolve_proposal(backend: SeedReflectionsBackend, proposal_id: str, action: str) -> dict[str, Any]:
    return backend.post(
        f"/api/v2/work/proposals/{proposal_id}/resolve",
        json_body={"action": action},
    )


def extract_attachment(backend: SeedReflectionsBackend, file_path: str | Path) -> dict[str, Any]:
    return backend.upload_file("/api/v2/work/extract-attachment", file_path)


def ask_streaming(
    backend: SeedReflectionsBackend,
    *,
    prompt: str,
    session_id: str | None = None,
    provider: str = "ollama",
    model: str = "qwen2.5:7b",
    billed: str = "platform",
    tool_mode: str = "draft_and_propose",
    attached_conversation_ids: list[str] | None = None,
    attached_file_paths: list[str | Path] | None = None,
    on_delta: Callable[[str], None] | None = None,
    on_tool: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute a streaming Work Studio turn, returning a clean structured summary."""
    attached_files: list[dict[str, Any]] = []
    for fpath in attached_file_paths or []:
        extracted = extract_attachment(backend, fpath)
        item: dict[str, Any] = {
            "filename": extracted.get("filename"),
            "kind": extracted.get("kind", "file"),
            "text": extracted.get("text", ""),
            "preview": extracted.get("preview", ""),
        }
        if extracted.get("mime_type"):
            item["mime_type"] = extracted["mime_type"]
        if extracted.get("data_b64"):
            item["data_b64"] = extracted["data_b64"]
        attached_files.append(item)

    body: dict[str, Any] = {
        "prompt": prompt,
        "provider": provider,
        "model": model,
        "billed": billed,
        "tool_mode": tool_mode,
        "attached_conversation_ids": list(attached_conversation_ids or []),
        "attached_files": attached_files,
    }
    if session_id:
        body["session_id"] = session_id

    result: dict[str, Any] = {
        "session_id": session_id,
        "answer": "",
        "steps": [],
        "tools": [],
        "drafts": [],
        "proposals": [],
        "sources": [],
        "usage": {},
        "error": None,
    }
    answer_chunks: list[str] = []

    def handle_event(evt: str, payload: dict[str, Any]) -> None:
        if evt == "session" and payload.get("session_id"):
            result["session_id"] = payload["session_id"]
        elif evt == "step":
            result["steps"].append(payload)
        elif evt == "delta":
            text = str(payload.get("text") or "")
            answer_chunks.append(text)
            if on_delta and text:
                on_delta(text)
        elif evt == "tool_call":
            result["tools"].append({"tool": payload.get("tool"), "args": payload.get("args") or {}})
            if on_tool:
                on_tool("call", payload)
        elif evt == "tool_result":
            if result["tools"]:
                result["tools"][-1]["ok"] = payload.get("ok")
            if on_tool:
                on_tool("result", payload)
        elif evt == "draft_created" and payload.get("artifact"):
            result["drafts"].append(payload["artifact"])
        elif evt == "proposal_created" and payload.get("proposal"):
            result["proposals"].append(payload["proposal"])
        elif evt == "done":
            if payload.get("session_id"):
                result["session_id"] = payload["session_id"]
            result["sources"] = payload.get("sources") or []
            result["usage"] = payload.get("usage") or {}
        elif evt == "error":
            result["error"] = payload.get("detail") or "Model error"

    backend.stream_sse("/api/v2/work/stream", body, on_event=handle_event)
    result["answer"] = "".join(answer_chunks).strip()
    return result
