"""FastAPI application state, session resolution, RBAC, and S1 loopback guards."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, Request

import auth_store
from scia_api.event_bus import WorkspaceEventBus
from scia_store import UnifiedArchiveRepository

ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}


@dataclass(frozen=True)
class SessionContext:
    authenticated: bool
    user_id: str | None
    workspace_id: str | None
    role: str | None
    mode: str
    plan_tier: str
    email: str | None = None
    name: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "authenticated": self.authenticated,
            "user_id": self.user_id,
            "workspace_id": self.workspace_id,
            "role": self.role,
            "mode": self.mode,
            "plan_tier": self.plan_tier,
            "email": self.email,
            "name": self.name,
        }


class AppRuntime:
    """Shared dependency container attached to app.state.runtime."""

    def __init__(
        self,
        *,
        mode: str,
        public_origin: str,
        repo: UnifiedArchiveRepository,
        event_bus: WorkspaceEventBus,
        worker: Any,
        gateway: Any,
        connectors: dict[str, Any] | None = None,
        oauth_state_store: Any = None,
        memory_store: Any = None,
        generated_files: Any = None,
        deep_jobs: Any = None,
        srt1: Any = None,
        module_system: Any = None,
        companion_enabled: bool = False,
        billing_enabled: bool = False,
        teams_enabled: bool = False,
        external_ai_enabled: bool = False,
        legacy_platform_enabled: bool = True,
        legacy_data_bridge: bool = False,
    ):
        self.mode = mode
        self.public_origin = public_origin.rstrip("/")
        self.repo = repo
        self.event_bus = event_bus
        self.worker = worker
        self.gateway = gateway
        self.connectors = connectors or {}
        self.oauth_state_store = oauth_state_store
        self.memory_store = memory_store
        self.generated_files = generated_files
        self.deep_jobs = deep_jobs
        self.srt1 = srt1
        self.module_system = module_system
        self.companion_enabled = companion_enabled
        self.billing_enabled = billing_enabled
        self.teams_enabled = teams_enabled
        self.external_ai_enabled = external_ai_enabled
        self.legacy_platform_enabled = legacy_platform_enabled
        self.legacy_data_bridge = legacy_data_bridge


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _extract_bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


def is_local_request_allowed(request: Request, mode: str) -> bool:
    """Enforce S1 in local mode: loopback Host and matching same-origin (or authorized extension)."""
    if mode != "local":
        return True
    host = (request.headers.get("host") or "").strip().lower()
    # Allow FastAPI TestClient's synthetic 'testserver' host only when explicitly running under ASGI test transport.
    if host == "testserver" and request.client and request.client.host == "testclient":
        return True
    host_only = host.split(":")[0] if not host.startswith("[") else host.split("]")[0] + "]"
    if host_only not in {"127.0.0.1", "localhost", "[::1]"}:
        return False
    origin = (request.headers.get("origin") or "").strip().lower().rstrip("/")
    if not origin:
        return True
    if origin == f"http://{host}":
        return True
    if origin.startswith(("chrome-extension://", "moz-extension://")) and request.url.path in {
        "/api/v2/integrations/import",
        "/api/v2/integrations/ping",
    } and bool(_extract_bearer(request)):
        return True
    if origin.startswith(("chrome-extension://", "moz-extension://")) and request.url.path in {
        "/api/v2/integrations/clipper-pair/start",
        "/api/v2/integrations/clipper-pair/poll",
    }:
        return True
    return False


def resolve_session(request: Request, runtime: AppRuntime = Depends(get_runtime)) -> SessionContext:
    """Resolve current session cleanly without throwing (powers GET /api/v2/session bootstrap)."""
    if runtime.mode == "local":
        ws = runtime.repo.ensure_workspace("local", mode="local", plan_tier="local")
        return SessionContext(
            authenticated=True,
            user_id="local-owner",
            workspace_id="local",
            role="owner",
            mode="local",
            plan_tier=ws.get("plan_tier", "local"),
            email="local@seedreflections.local",
            name="Local Owner",
        )
    token = _extract_bearer(request) or (request.cookies.get("seedreflections_session") or "").strip()
    if not token:
        return SessionContext(
            authenticated=False,
            user_id=None,
            workspace_id=None,
            role=None,
            mode=runtime.mode,
            plan_tier="free",
        )
    user = auth_store.authenticate(token)
    if not user:
        return SessionContext(
            authenticated=False,
            user_id=None,
            workspace_id=None,
            role=None,
            mode=runtime.mode,
            plan_tier="free",
        )
    ws_id = user["workspace_id"]
    ws = runtime.repo.ensure_workspace(ws_id, mode=runtime.mode, plan_tier=user.get("plan", "free"))
    return SessionContext(
        authenticated=True,
        user_id=user["id"],
        workspace_id=ws_id,
        role=str(user.get("role") or "owner").lower(),
        mode=runtime.mode,
        plan_tier=ws.get("plan_tier", user.get("plan", "free")),
        email=user.get("email"),
        name=user.get("name"),
    )


def require_authenticated(session: SessionContext = Depends(resolve_session)) -> SessionContext:
    if not session.authenticated or not session.workspace_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return session


def require_role(minimum_role: str):
    min_rank = ROLE_RANK[minimum_role]

    def _guard(session: SessionContext = Depends(require_authenticated)) -> SessionContext:
        actual_rank = ROLE_RANK.get(session.role or "", 0)
        if actual_rank < min_rank:
            raise HTTPException(status_code=403, detail=f"Requires {minimum_role} role or higher")
        return session

    return _guard


require_editor = require_role("editor")
require_owner = require_role("owner")
