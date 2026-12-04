"""System health, capabilities, session bootstrap, and runner catalog endpoints."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from scia_api.deps import AppRuntime, SessionContext, get_runtime, resolve_session
from scia_runtime.profiles import list_profiles
from scia_store import list_runners

router = APIRouter(prefix="/api/v2", tags=["system"])


@router.get("/health")
def health(runtime: AppRuntime = Depends(get_runtime)):
    return {
        "status": "healthy",
        "mode": runtime.mode,
        "runtime": "fastapi_unified",
        "time": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }


@router.get("/capabilities")
def capabilities(runtime: AppRuntime = Depends(get_runtime)):
    return {
        "product_version": 2,
        "runtime": "fastapi_unified",
        "mode": runtime.mode,
        "local_first": True,
        "hosted_archive_ingestion": True,
        "billing": runtime.billing_enabled,
        "teams": runtime.teams_enabled,
        "external_ai": runtime.external_ai_enabled,
        "companion": runtime.companion_enabled,
        "local_companion": runtime.companion_enabled,
        "seedbridge": runtime.mode == "local",
        "agent_workspace": True,
        "streaming_sse": True,
    }


@router.get("/session")
def session_bootstrap(
    session: SessionContext = Depends(resolve_session),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Single unauthenticated-safe bootstrap call replacing parallel 401 bursts."""
    return {
        "session": session.to_public_dict(),
        "capabilities": capabilities(runtime),
    }


@router.get("/runners")
def runners():
    """List registered execution runtimes (with honest binary installation checks) and SeedReflections agent profiles."""
    return {"runners": list_runners(), "profiles": list_profiles()}
