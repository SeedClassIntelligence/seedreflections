"""Provider-neutral OAuth connector lifecycle routes (/api/v2/connectors/*)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor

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
    """Return live-probed capability status for every registered provider."""
    return {
        "connectors": [
            conn.probe(runtime.oauth_state_store, session.workspace_id).to_dict()
            for conn in runtime.connectors.values()
        ]
    }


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
def disconnect_connector(
    provider_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    conn = _get_connector(runtime, provider_id)
    removed = conn.disconnect(runtime.oauth_state_store, session.workspace_id)
    return {
        "disconnected": removed,
        "connector": conn.probe(runtime.oauth_state_store, session.workspace_id).to_dict(),
    }
