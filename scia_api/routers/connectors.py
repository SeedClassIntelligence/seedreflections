"""Provider-neutral OAuth connector lifecycle routes + SeedBridge local connector discovery."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import connector_store
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_api.legacy_bridge import proxy_to_legacy

router = APIRouter(prefix="/api/v2/connectors", tags=["connectors"])


class AuthorizeBody(BaseModel):
    redirect_uri: str = Field(..., min_length=8, max_length=500)


class CallbackBody(BaseModel):
    state: str = Field(..., min_length=10, max_length=200)
    code: str = Field(..., min_length=1, max_length=500)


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
