"""Provider-neutral OAuth connector lifecycle routes + SeedBridge local connector discovery."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import connector_store
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_api.legacy_bridge import proxy_to_legacy
from scia_connectors import live_tools
from scia_connectors.providers import GitHubConnector

router = APIRouter(prefix="/api/v2/connectors", tags=["connectors"])


class AuthorizeBody(BaseModel):
    redirect_uri: str = Field(..., min_length=8, max_length=500)


class CallbackBody(BaseModel):
    state: str = Field(..., min_length=10, max_length=200)
    code: str = Field(..., min_length=1, max_length=500)


class GitHubTokenBody(BaseModel):
    token: str = Field(..., min_length=10, max_length=300)


def _get_connector(runtime: AppRuntime, provider_id: str):
    conn = runtime.connectors.get(provider_id)
    if not conn:
        raise HTTPException(status_code=404, detail=f"Unknown connector provider: {provider_id}")
    return conn


@router.get("")
def list_connectors(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Return live-probed OAuth connectors AND SeedBridge local AI source connectors."""
    oauth_list = [
        conn.probe(runtime.oauth_state_store, session.workspace_id).to_dict()
        for conn in runtime.connectors.values()
    ]
    payload: dict = {"connectors": oauth_list, "oauth_connectors": oauth_list}
    if runtime.legacy_platform_enabled:
        if session.workspace_id != "local":
            payload.update(
                {
                    "seedbridge_connectors": [],
                    "discovered": [],
                    "adapters": connector_store.adapter_catalog(),
                    "desktop_bridge_required": True,
                    "message": "Local AI application sync requires the SeedReflections desktop connector on the user's computer.",
                }
            )
        else:
            payload.update(
                {
                    "seedbridge_connectors": connector_store.list_connectors("local"),
                    "discovered": connector_store.discover(),
                    "adapters": connector_store.adapter_catalog(),
                    "desktop_bridge_required": False,
                }
            )
    return payload


@router.post("/{provider_id}/authorize")
def authorize_connector(
    provider_id: str,
    body: AuthorizeBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    conn = _get_connector(runtime, provider_id)
    try:
        return conn.start_authorization(
            runtime.oauth_state_store,
            session.workspace_id,
            session.user_id or "owner",
            body.redirect_uri,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.post("/{provider_id}/callback")
def finish_connector_callback(
    provider_id: str,
    body: CallbackBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    conn = _get_connector(runtime, provider_id)
    try:
        capability = conn.finish_authorization(
            runtime.oauth_state_store,
            session.workspace_id,
            session.user_id or "owner",
            state=body.state,
            code=body.code,
            deployment_mode=runtime.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"connector": capability.to_dict()}


@router.post("/github/token")
def connect_github_personal_token(
    body: GitHubTokenBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    conn = _get_connector(runtime, "github")
    if not isinstance(conn, GitHubConnector):
        raise HTTPException(status_code=501, detail="GitHub Personal Access Token login is unavailable.")
    try:
        capability = conn.connect_personal_token(
            runtime.oauth_state_store,
            session.workspace_id,
            body.token,
            deployment_mode=runtime.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return {"connector": capability.to_dict()}


@router.get("/github/repos")
def get_github_repos(
    query: str = "",
    limit: int = 20,
    session: SessionContext = Depends(require_authenticated),
):
    result = live_tools.github_list_repos(session.workspace_id, query=query, limit=limit)
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/github/file")
def get_github_file(
    repo: str,
    path: str = "",
    ref: str = "",
    session: SessionContext = Depends(require_authenticated),
):
    result = live_tools.github_read_file(session.workspace_id, repo=repo, path=path, ref=ref)
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/github/issues")
def get_github_issues(
    repo: str,
    state: str = "open",
    limit: int = 20,
    session: SessionContext = Depends(require_authenticated),
):
    result = live_tools.github_list_issues(session.workspace_id, repo=repo, state=state, limit=limit)
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/google_calendar/events")
def get_google_calendar_events(
    days_back: int = 7,
    days_ahead: int = 14,
    query: str = "",
    limit: int = 25,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    result = live_tools.calendar_list_events(
        session.workspace_id,
        days_back=days_back,
        days_ahead=days_ahead,
        query=query,
        limit=limit,
        deployment_mode=runtime.mode,
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/google_drive/files")
def get_google_drive_files(
    query: str = "",
    limit: int = 20,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    result = live_tools.drive_search_files(
        session.workspace_id,
        query=query,
        limit=limit,
        deployment_mode=runtime.mode,
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.post("/{provider_id}/disconnect")
async def disconnect_connector(
    provider_id: str,
    request: Request,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    if provider_id in runtime.connectors:
        conn = runtime.connectors[provider_id]
        removed = conn.disconnect(runtime.oauth_state_store, session.workspace_id)
        return {
            "disconnected": removed,
            "connector": conn.probe(runtime.oauth_state_store, session.workspace_id).to_dict(),
        }
    if runtime.legacy_platform_enabled:
        return await proxy_to_legacy(
            request,
            mode=runtime.mode,
            public_origin=runtime.public_origin,
            companion_enabled=runtime.companion_enabled,
        )
    raise HTTPException(status_code=404, detail=f"Unknown connector provider: {provider_id}")
