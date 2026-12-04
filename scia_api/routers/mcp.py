"""Unified MCP over HTTP endpoint (/mcp) backed by scia_store + per-job companion enforcement."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

import agent_tokens
import companion_jobs
import mcp_endpoint
from scia_api.deps import AppRuntime, get_runtime

router = APIRouter(tags=["mcp"])
MCP_MAX_BODY_BYTES = 64 * 1024


class _UnifiedMcpStores:
    """Adapter exposing UnifiedArchiveRepository to mcp_endpoint.py / workspace_agent.py."""

    def __init__(self, repo, workspace_id: str):
        self._repo = repo
        self._ws = workspace_id

    def list_conversations(self, query: str = "", limit: int = 8) -> list[dict[str, Any]]:
        return self._repo.list_conversations(self._ws, query=query, limit=limit)

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        return self._repo.get_conversation(self._ws, conversation_id)

    def list_candidates(self, status: str = "pending", limit: int = 10) -> list[dict[str, Any]]:
        return self._repo.list_candidates(self._ws, status=status, limit=limit)

    def accepted_ideas(self, limit: int = 10) -> list[dict[str, Any]]:
        return self._repo.list_candidates(self._ws, status="accepted", limit=limit)


def _resource_origin(request: Request, runtime: AppRuntime) -> str:
    if runtime.public_origin:
        return runtime.public_origin.rstrip("/")
    scheme = request.url.scheme or "http"
    host = request.headers.get("host") or "127.0.0.1:8476"
    return f"{scheme}://{host}"


def _protected_resource_metadata(request: Request, runtime: AppRuntime) -> dict[str, Any]:
    origin = _resource_origin(request, runtime)
    return {
        "resource": f"{origin}/mcp",
        "authorization_servers": [origin],
        "scopes_supported": ["archive:read", "artifact:draft"],
        "bearer_methods_supported": ["header"],
        "resource_documentation": f"{origin}/comparison.html",
    }


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def oauth_protected_resource_metadata(request: Request, runtime: AppRuntime = Depends(get_runtime)):
    """RFC 9728 OAuth 2.1 Protected Resource Metadata discovery for remote MCP clients."""
    return JSONResponse(status_code=200, content=_protected_resource_metadata(request, runtime))


@router.get("/mcp")
def mcp_get_not_allowed():
    return JSONResponse(status_code=405, content={"error": "Use POST for MCP JSON-RPC requests"})


@router.post("/mcp")
async def mcp_post(request: Request, runtime: AppRuntime = Depends(get_runtime)):
    host = (request.headers.get("host") or "").lower()
    origin = (request.headers.get("origin") or "").lower().rstrip("/")
    if origin and origin not in (f"http://{host}", f"https://{host}"):
        return JSONResponse(status_code=403, content={"error": "Cross-origin requests are not accepted on /mcp"})

    auth = request.headers.get("authorization", "")
    grant = agent_tokens.verify(auth[7:].strip()) if auth.lower().startswith("bearer ") else None
    if not grant:
        meta_url = f"{_resource_origin(request, runtime)}/.well-known/oauth-protected-resource/mcp"
        return JSONResponse(
            status_code=401,
            content={"error": "A valid agent token is required"},
            headers={"WWW-Authenticate": f'Bearer realm="seedreflections", resource_metadata="{meta_url}"'},
        )

    raw_body = await request.body()
    if not raw_body or len(raw_body) > MCP_MAX_BODY_BYTES:
        return JSONResponse(
            status_code=413 if len(raw_body) > MCP_MAX_BODY_BYTES else 400,
            content={"error": "Request body is empty or too large"},
        )
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
        )

    ws_id = grant["workspace_id"]
    companion_job = companion_jobs.by_grant(ws_id, grant["id"]) if grant.get("purpose") == "companion" else None

    if grant.get("purpose") == "companion":
        if not runtime.companion_enabled:
            return JSONResponse(status_code=403, content={"error": "Companion access is disabled"})
        if not companion_job or companion_job["id"] != grant.get("companion_job_id"):
            return JSONResponse(status_code=403, content={"error": "Companion source grant has no active job"})
        if companion_job["state"] != "running" or not isinstance(payload, dict):
            return JSONResponse(status_code=403, content={"error": "Companion job is not running"})
        method = payload.get("method")
        if method not in {
            "initialize",
            "notifications/initialized",
            "notifications/cancelled",
            "ping",
            "tools/list",
            "tools/call",
        }:
            return JSONResponse(status_code=403, content={"error": "Companion source grant permits read only"})
        if method == "tools/call":
            params = payload.get("params")
            args = params.get("arguments") if isinstance(params, dict) else None
            if (
                not isinstance(params, dict)
                or params.get("name") != "read_conversation"
                or not isinstance(args, dict)
                or args.get("conversation_id") != companion_job["conversation_id"]
            ):
                return JSONResponse(status_code=403, content={"error": "Source is outside this companion job"})
            latest = companion_jobs.latest_event(ws_id, companion_job["id"])
            if not latest or latest["kind"] != "permission_decision" or latest["payload"].get("behavior") != "allow":
                return JSONResponse(status_code=403, content={"error": "Approve this source read in the Workspace first"})

    reply = mcp_endpoint.handle(payload, _UnifiedMcpStores(runtime.repo, ws_id))
    if reply is None:
        return Response(status_code=202)

    # Restrict tools/list for companion grants to read_conversation only, and record verified reads.
    if companion_job and isinstance(payload, dict):
        if payload.get("method") == "tools/list" and isinstance(reply.get("result"), dict):
            reply["result"]["tools"] = [
                t for t in reply["result"].get("tools", []) if t.get("name") == "read_conversation"
            ]
        elif payload.get("method") == "tools/call" and isinstance(reply.get("result"), dict) and not reply["result"].get("isError"):
            content_blocks = reply["result"].get("content") or []
            if content_blocks:
                try:
                    parsed = json.loads(content_blocks[0].get("text") or "{}")
                    ordinals = [int(m["message"]) for m in parsed.get("messages") or [] if isinstance(m.get("message"), int)]
                    if ordinals:
                        companion_jobs.record_read(ws_id, grant["id"], companion_job["conversation_id"], ordinals)
                except (ValueError, KeyError, TypeError):
                    pass

    return JSONResponse(status_code=200, content=reply)
