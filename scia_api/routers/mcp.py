"""Unified MCP over HTTP endpoint (/mcp) backed by scia_store + per-job companion enforcement."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

import agent_tokens
import companion_jobs
import mcp_endpoint
from scia_api.archive_bridge import normalize_source_platform
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_runtime import mcp_client

router = APIRouter(tags=["mcp"])
MCP_MAX_BODY_BYTES = 512 * 1024


class _UnifiedMcpReadOnlyStores:
    """Read-only adapter used for companion grants (strictly zero write capability)."""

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


class _UnifiedMcpStores(_UnifiedMcpReadOnlyStores):
    """Connector MCP adapter: read tools + narrowly scoped append-only `import_conversation`."""

    def import_conversation(
        self,
        *,
        title: str,
        source_platform: str,
        messages: list[dict[str, str]],
        original_model: str | None = None,
        source_url: str | None = None,
    ) -> dict[str, Any]:
        clean_platform = normalize_source_platform(source_platform)
        digest_input = json.dumps(
            {"title": title, "platform": clean_platform, "messages": messages},
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
        source_id = "mcp:" + hashlib.sha256(digest_input).hexdigest()[:24]

        with self._repo.db.connect() as conn:
            existing = conn.execute(
                "SELECT id, title, platform, message_count FROM conversations WHERE workspace_id = ? AND source_id = ? LIMIT 1",
                (self._ws, source_id),
            ).fetchone()
        if existing:
            return {
                "saved": False,
                "duplicate": True,
                "conversation_id": existing["id"],
                "title": existing["title"],
                "source_platform": normalize_source_platform(existing["platform"]),
                "original_model": original_model,
                "message_count": int(existing["message_count"]),
                "note": "Exact same thread was already imported into this workspace.",
            }

        conv_payload: dict[str, Any] = {
            "source_id": source_id,
            "title": title,
            "platform": clean_platform,
            "source_platform": clean_platform,
            "messages": messages,
        }
        if original_model:
            conv_payload["original_model"] = original_model
        if source_url:
            conv_payload["source_url"] = source_url

        res = self._repo.import_conversations(
            self._ws,
            [conv_payload],
            filename=f"mcp-{source_id[4:12]}.json",
            platform=clean_platform,
            coverage={
                "status": "complete",
                "detected": 1,
                "processed": 1,
                "unreadable_count": 0,
                "unreadable": [],
                "via": "mcp:add_to_seedreflections",
                "source_platform": clean_platform,
                "original_model": original_model,
            },
        )
        created_ids = res.get("conversation_ids") or []
        cid = created_ids[0] if created_ids else ""
        return {
            "saved": True,
            "duplicate": False,
            "conversation_id": cid,
            "title": title,
            "source_platform": clean_platform,
            "original_model": original_model,
            "message_count": len(messages),
        }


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
        "scopes_supported": ["archive:read", "archive:append", "artifact:draft"],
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

    allow_append = (not companion_job) and ("archive:append" in (grant.get("scopes") or ()))
    stores = _UnifiedMcpStores(runtime.repo, ws_id) if allow_append else _UnifiedMcpReadOnlyStores(runtime.repo, ws_id)
    reply = mcp_endpoint.handle(payload, stores)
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


class AddMcpServerBody(BaseModel):
    name: str = Field(default="", max_length=80)
    url: str = Field(default="", max_length=500)
    token: str = Field(default="", max_length=4000)
    preset_id: str = Field(default="", max_length=60)
    category: str = Field(default="", max_length=40)
    description: str = Field(default="", max_length=240)
    test_connection: bool = Field(default=True)


class UpdateMcpServerBody(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    enabled: bool | None = None
    token: str | None = Field(default=None, max_length=4000)
    clear_token: bool = False


@router.get("/api/v2/mcp/servers")
def list_mcp_servers(
    request: Request,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """List workspace-connected remote MCP tool servers plus the curated MCP Tool Catalog."""
    origin = _resource_origin(request, runtime)
    return {
        "servers": mcp_client.list_servers(session.workspace_id),
        "catalog": mcp_client.list_catalog(),
        "mcp_endpoint_url": f"{origin}/mcp",
    }


@router.post("/api/v2/mcp/servers", status_code=201)
def create_mcp_server(
    body: AddMcpServerBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Connect a remote HTTPS MCP tool server to the authenticated workspace and discover its tools."""
    try:
        created = mcp_client.add_server(
            session.workspace_id,
            name=body.name,
            url=body.url,
            token=body.token,
            preset_id=body.preset_id,
            category=body.category,
            description=body.description,
            mode=runtime.mode,
            test_connection=body.test_connection,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"server": created}


@router.post("/api/v2/mcp/servers/{server_id}/discover")
def discover_mcp_server_tools(
    server_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Re-probe a connected MCP server live and refresh its discovered tools."""
    try:
        updated = mcp_client.refresh_server(session.workspace_id, server_id, mode=runtime.mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not updated:
        raise HTTPException(status_code=404, detail="MCP tool server not found")
    return {"server": updated}


@router.patch("/api/v2/mcp/servers/{server_id}")
def patch_mcp_server(
    server_id: str,
    body: UpdateMcpServerBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Rename, enable/pause, or rotate the encrypted Bearer token for a connected MCP server."""
    try:
        updated = mcp_client.update_server(
            session.workspace_id,
            server_id,
            name=body.name,
            enabled=body.enabled,
            token=body.token,
            clear_token=body.clear_token,
            mode=runtime.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if not updated:
        raise HTTPException(status_code=404, detail="MCP tool server not found")
    return {"server": updated}


@router.delete("/api/v2/mcp/servers/{server_id}")
def remove_mcp_server(
    server_id: str,
    session: SessionContext = Depends(require_editor),
):
    """Disconnect a remote MCP tool server and erase its encrypted workspace token."""
    deleted = mcp_client.delete_server(session.workspace_id, server_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="MCP tool server not found")
    return {"deleted": True, "id": server_id}
