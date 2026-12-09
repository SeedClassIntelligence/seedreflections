"""Full companion device pairing, pluggable job lifecycle, permission cards, SeedCoder LLM proxy, and installer ZIP."""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

import agent_tokens
import companion_jobs
import companion_pairing
import companion_result
from model_invoke import ModelCallError
from scia_api import archive_bridge
from scia_api.abuse_gate import evaluate_hosted_prompt
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_api.model_gateway_v2 import ModelRoute
from scia_api.model_router import DEFAULT_OPENROUTER_LANES, openrouter_base_url, openrouter_zdr_enabled

router = APIRouter(prefix="/api/v2/companion", tags=["companion"])

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PAIR_CODE_RE = re.compile(r"^srpair_[A-Za-z0-9_-]{8,100}$")


class CancelPairBody(BaseModel):
    id: str = Field(..., min_length=1, max_length=120)


class ClaimPairBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=80)


class RevokeDeviceBody(BaseModel):
    id: str = Field(..., min_length=1, max_length=120)


class CreateCompanionJobBody(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=200)
    conversation_id: str | None = Field(default=None, max_length=200)
    source_conversation_id: str | None = Field(default=None, max_length=200)
    prompt: str = Field(..., min_length=1, max_length=20000)
    seed_id: str | None = Field(default=None, max_length=200)
    runner: str | None = Field(default=None, max_length=60)
    runner_id: str | None = Field(default=None, max_length=60)
    capability_scope: str | None = Field(default=None, max_length=60)
    profile_id: str | None = Field(default=None, max_length=60)
    project_id: str | None = Field(default=None, max_length=200)
    workspace_path: str | None = Field(default=None, max_length=500)


class PermissionRequestBody(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=120)
    tool: str = Field(..., min_length=1, max_length=120)
    target: str = Field(default="", max_length=300)
    summary: str = Field(..., min_length=1, max_length=600)
    expected_generation: int | None = None


class PermissionDecisionBody(BaseModel):
    request_id: str | None = Field(default=None, max_length=120)
    permission_id: str | None = Field(default=None, max_length=120)
    behavior: str | None = Field(default=None, pattern="^(allow|deny)$")
    decision: str | None = Field(default=None, pattern="^(allow|deny)$")
    expected_generation: int | None = None
    generation: int | None = None


class ProgressEventBody(BaseModel):
    step: str = Field(default="", max_length=200)
    tool: str = Field(default="", max_length=100)
    target: str = Field(default="", max_length=300)
    status: str = Field(default="done", max_length=40)
    detail: str = Field(default="", max_length=500)


class DeviceLlmBody(BaseModel):
    messages: list[dict[str, Any]] = Field(..., min_length=1, max_length=60)
    tools: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    model: str = Field(default="auto", max_length=120)


class CompleteJobBody(BaseModel):
    draft_text: str | None = Field(default=None, max_length=20000)
    summary: str | None = Field(default=None, max_length=20000)
    source_message: int | None = Field(default=None, ge=0)
    quote: str | None = Field(default=None, max_length=1200)
    title: str = Field(default="", max_length=200)
    diff_text: str = Field(default="", max_length=120000)
    changed_files: list[str] = Field(default_factory=list, max_length=200)
    command_results: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


class FailJobBody(BaseModel):
    error: str = Field(..., min_length=1, max_length=200)


def _ensure_companion_enabled(runtime: AppRuntime) -> None:
    if not runtime.companion_enabled:
        raise HTTPException(status_code=404, detail="Companion API is disabled on this deployment")


def _require_device(request: Request) -> dict[str, Any]:
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    device = companion_pairing.verify(token)
    if not device:
        raise HTTPException(status_code=401, detail="Valid paired device token required")
    return device


def _revoke_job_grant(workspace_id: str, job: dict[str, Any] | None) -> None:
    if job and job.get("grant_id"):
        agent_tokens.revoke_token(workspace_id, job["grant_id"])


def _public_origin(request: Request, runtime: AppRuntime) -> str:
    configured = (os.environ.get("SEED_REFLECTIONS_PUBLIC_ORIGIN") or "").strip().rstrip("/")
    if configured:
        return configured
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if host:
        return f"{scheme}://{host}"
    return "http://127.0.0.1:8476"


def _serialize_job(ws_id: str, job: dict[str, Any]) -> dict[str, Any]:
    out = dict(job)
    out["status"] = job.get("state") or "queued"
    out["runner_id"] = job.get("runner") or "seed_coder"
    pending = None
    if job.get("state") == "needs_input":
        latest = companion_jobs.latest_event(ws_id, job["id"])
        if latest and latest.get("kind") == "permission_request":
            pl = latest.get("payload") or {}
            req_id = pl.get("request_id") or ""
            pending = {
                "id": req_id,
                "request_id": req_id,
                "tool": pl.get("tool") or "action",
                "target": pl.get("target") or "",
                "summary": pl.get("summary") or "",
                "scope": job.get("capability_scope") or "project_sandbox",
                "generation": job.get("generation"),
            }
    out["pending_permission"] = pending
    evts = companion_jobs.events(ws_id, job["id"], limit=60) or []
    out["recent_steps"] = [
        {
            "step": (e.get("payload") or {}).get("step") or "",
            "tool": (e.get("payload") or {}).get("tool") or "",
            "target": (e.get("payload") or {}).get("target") or "",
            "status": (e.get("payload") or {}).get("status") or "done",
            "detail": (e.get("payload") or {}).get("detail") or "",
            "created_at": e.get("created_at") or "",
        }
        for e in evts
        if e.get("kind") == "progress"
    ][-12:]
    return out


def _lookup_conversation(runtime: AppRuntime, ws_id: str, conv_id: str) -> dict[str, Any] | None:
    if not conv_id:
        return None
    conv = runtime.repo.get_conversation(ws_id, conv_id)
    if conv:
        return conv
    try:
        bridged = archive_bridge.get_conversation(runtime, ws_id, conv_id)
        if bridged:
            return {
                "conversation": {
                    "id": bridged.get("conversation_id") or bridged.get("id") or conv_id,
                    "title": bridged.get("title") or "Untitled",
                },
                "messages": bridged.get("messages") or [],
            }
    except Exception:
        pass
    return None


def _resolve_companion_llm_route(runtime: AppRuntime, ws_id: str, owner_id: str, requested_model: str) -> ModelRoute:
    gw = runtime.gateway
    req_m = (requested_model or "auto").strip()
    is_auto = not req_m or req_m.lower() == "auto"

    # 1. Workspace BYOK OpenRouter
    byok_or = gw.resolve_workspace_key(ws_id, "openrouter")
    if byok_or:
        spec = DEFAULT_OPENROUTER_LANES["coding"]
        primary = ((os.environ.get(spec["env_model"]) or "").strip() or spec["default_model"]) if is_auto else req_m
        fallback = (os.environ.get(spec["env_fallback"]) or "").strip() or spec["default_fallback"]
        return ModelRoute(
            provider="openrouter",
            model=primary,
            api_url=openrouter_base_url(),
            api_key=byok_or,
            billed="own_key",
            max_tokens=4096,
            fallback_models=(fallback,) if fallback and fallback != primary else (),
            zdr=openrouter_zdr_enabled(),
        )

    # 2. Platform managed OpenRouter (coding lane, ZDR + rate limiter + monthly budget)
    plat_or = gw.resolve_platform_key("openrouter")
    if plat_or:
        spec = DEFAULT_OPENROUTER_LANES["coding"]
        limiter = getattr(gw, "rate_limiter", None)
        primary = ((os.environ.get(spec["env_model"]) or "").strip() or spec["default_model"]) if is_auto else req_m
        fallback = (os.environ.get(spec["env_fallback"]) or "").strip() or spec["default_fallback"]
        fallback_tuple = (fallback,) if fallback and fallback != primary else ()
        zdr = openrouter_zdr_enabled()
        if limiter is not None:
            decision = limiter.check_and_decide_lane(
                workspace_id=ws_id,
                user_id=owner_id,
                plan_tier="pro",
                desired_lane="coding",
                desired_reason="Local repo coding companion",
                has_images=False,
            )
            if is_auto or decision.stepped_down:
                primary = decision.model
            fallback_tuple = decision.fallback_models
            zdr = decision.zdr_enabled
        return ModelRoute(
            provider="openrouter",
            model=primary,
            api_url=openrouter_base_url(),
            api_key=plat_or,
            billed="platform",
            max_tokens=4096,
            fallback_models=fallback_tuple,
            zdr=zdr,
        )

    # 3. Direct BYOK / platform fallbacks (OpenAI, Anthropic, Gemini)
    for prov, default_m in (("openai", "gpt-4.1"), ("anthropic", "claude-sonnet-4-5"), ("gemini", "gemini-2.5-pro")):
        key = gw.resolve_workspace_key(ws_id, prov)
        if key:
            return ModelRoute(provider=prov, model=default_m if is_auto else req_m, api_key=key, billed="own_key", max_tokens=4096)
        pkey = gw.resolve_platform_key(prov)
        if pkey:
            return ModelRoute(provider=prov, model=default_m if is_auto else req_m, api_key=pkey, billed="platform", max_tokens=4096)

    # 4. If a custom test transport is injected on gateway (e.g. unit tests), allow synthetic route
    if getattr(gw, "_transport_fn", None) is not None:
        return ModelRoute(provider="openrouter", model="test/seed-coder", api_key="test-key", billed="own_key", max_tokens=2048)

    raise HTTPException(
        status_code=503,
        detail="No cloud AI provider is configured on SeedReflections yet. Configure OpenRouter or run SeedCoder with --ollama-url.",
    )


# ---- Signed-in User Routes ---------------------------------------------------

@router.post("/pair/request", status_code=201)
def request_pairing(
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    try:
        return companion_pairing.create_request(session.workspace_id, session.user_id or "owner")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/pair/cancel")
def cancel_pairing(
    body: CancelPairBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ok = companion_pairing.cancel_request(session.workspace_id, session.user_id or "owner", body.id)
    if not ok:
        raise HTTPException(status_code=404, detail="Pairing request not found")
    return {"cancelled": True}


@router.get("/devices")
def list_devices(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    return {"devices": companion_pairing.list_devices(session.workspace_id, session.user_id or "owner")}


@router.post("/devices/revoke")
def revoke_device(
    body: RevokeDeviceBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    owner_id = session.user_id or "owner"
    if not companion_pairing.revoke(session.workspace_id, owner_id, body.id):
        raise HTTPException(status_code=404, detail="Device not found")
    for active in companion_jobs.active_for_device(session.workspace_id, owner_id, body.id):
        _revoke_job_grant(session.workspace_id, active)
        companion_jobs.transition(
            session.workspace_id, active["id"], active["state"], "cancelled",
            "device_revoked", {"device_id": body.id},
        )
    return {"revoked": True}


@router.get("/download")
@router.get("/installer")
def download_companion_installer(
    request: Request,
    code: str = Query(default="", max_length=120),
    workspace_path: str = Query(default="", max_length=500),
    device_name: str = Query(default="", max_length=80),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Package the standalone zero-dependency SeedCoder Local Repo Companion ZIP.

    When invoked with a short-lived `srpair_...` code from the Workspace UI, embeds
    `pair_bootstrap.json` which `seed_coder_worker.py` claims once and deletes immediately.
    """
    _ensure_companion_enabled(runtime)
    worker_src = _REPO_ROOT / "scia_runtime" / "seed_coder.py"
    if not worker_src.is_file():
        raise HTTPException(status_code=404, detail="SeedCoder worker script not found")

    origin = _public_origin(request, runtime)
    clean_code = code.strip() if _PAIR_CODE_RE.match(code.strip()) else ""
    clean_ws = workspace_path.strip()[:500]
    clean_name = device_name.strip()[:80]

    run_cmd = (
        "@echo off\r\n"
        "setlocal\r\n"
        "cd /d \"%~dp0\"\r\n"
        "echo Starting SeedCoder Local Repo Companion for SeedReflections...\r\n"
        "where python >nul 2>nul\r\n"
        "if %errorlevel%==0 (\r\n"
        "  set PYEXE=python\r\n"
        ") else (\r\n"
        "  set PYEXE=py -3\r\n"
        ")\r\n"
        f"%PYEXE% seed_coder_worker.py --server \"{origin}\" %*\r\n"
        "if %errorlevel% neq 0 (\r\n"
        "  echo.\r\n"
        "  echo SeedCoder stopped or could not start. Make sure Python 3.9+ is installed.\r\n"
        "  pause\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
    )
    run_sh = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "cd \"$(dirname \"$0\")\"\n"
        f"python3 seed_coder_worker.py --server \"{origin}\" \"$@\"\n"
    )
    readme = (
        "SeedCoder — Local Repo Coding Companion for SeedReflections\n"
        "===========================================================\n\n"
        "1. Unzip this folder anywhere on your computer.\n"
        "2. Double-click Run-Companion.cmd (Windows) or run ./run-companion.sh (macOS/Linux).\n"
        "3. On first launch it automatically claims your one-time pairing code (no API key needed)\n"
        "   and asks which local project folder you want SeedCoder to work inside.\n"
        "4. Return to SeedReflections Workspace, pick 'SeedCoder (Local Repo)' in the Runtime menu,\n"
        "   and send any coding or debugging task.\n"
        "5. Every file edit and shell command pauses for your explicit Allow / Deny Permission Card\n"
        "   inside SeedReflections Workspace before touching disk.\n\n"
        "Optional: To run 100% offline with local Ollama instead of SeedReflections OpenRouter ZDR:\n"
        "  python seed_coder_worker.py --ollama-url http://127.0.0.1:11434/v1 --model qwen4:35b\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SeedCoder/seed_coder_worker.py", worker_src.read_text(encoding="utf-8"))
        zf.writestr("SeedCoder/Run-Companion.cmd", run_cmd)
        info = zipfile.ZipInfo("SeedCoder/run-companion.sh")
        info.external_attr = 0o755 << 16
        zf.writestr(info, run_sh)
        zf.writestr("SeedCoder/README.txt", readme)
        if clean_code:
            zf.writestr(
                "SeedCoder/pair_bootstrap.json",
                json.dumps(
                    {
                        "server": origin,
                        "code": clean_code,
                        "workspace_path": clean_ws,
                        "device_name": clean_name,
                    },
                    indent=2,
                ),
            )

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="SeedReflections-SeedCoder.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/jobs", status_code=201)
def create_job(
    body: CreateCompanionJobBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    owner_id = session.user_id or "owner"
    if not companion_pairing.active_device(session.workspace_id, owner_id, body.device_id):
        raise HTTPException(status_code=404, detail="Paired device is unavailable or revoked")

    resolved_runner = (body.runner or body.runner_id or "opencode").strip().lower()
    resolved_scope = (
        body.capability_scope
        or ("project_sandbox" if resolved_runner == "seed_coder" else "archive_read_draft")
    ).strip().lower()
    resolved_profile = (
        body.profile_id
        or ("repo_engineer" if resolved_scope == "project_sandbox" else "archive_analyst")
    ).strip().lower()
    resolved_conv = (body.conversation_id or body.source_conversation_id or "").strip()

    if resolved_scope == "project_sandbox":
        if resolved_conv and not _lookup_conversation(runtime, session.workspace_id, resolved_conv):
            raise HTTPException(status_code=404, detail="Selected conversation not found in workspace")
    else:
        if not resolved_conv or not _lookup_conversation(runtime, session.workspace_id, resolved_conv):
            raise HTTPException(status_code=404, detail="Selected conversation not found in workspace")

    try:
        job = companion_jobs.create(
            session.workspace_id,
            owner_id,
            body.device_id,
            resolved_conv,
            body.prompt,
            seed_id=body.seed_id,
            runner=resolved_runner,
            capability_scope=resolved_scope,
            profile_id=resolved_profile,
            project_id=body.project_id,
            workspace_path=body.workspace_path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    runtime.event_bus.publish(
        session.workspace_id,
        "companion.job_queued",
        {
            "job_id": job["id"],
            "runner": job["runner"],
            "capability_scope": job["capability_scope"],
            "profile_id": job["profile_id"],
            "workspace_path": job.get("workspace_path") or "",
        },
    )
    return {"job": _serialize_job(session.workspace_id, job)}


@router.get("/jobs")
def list_jobs(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    jobs = companion_jobs.list_jobs(session.workspace_id, owner_id=session.user_id or "owner")
    return {"jobs": [_serialize_job(session.workspace_id, j) for j in jobs]}


@router.get("/jobs/{job_id}")
def get_job(
    job_id: str,
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    job = companion_jobs.get(session.workspace_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")
    return {
        "job": _serialize_job(session.workspace_id, job),
        "events": companion_jobs.events(session.workspace_id, job_id) or [],
    }


@router.post("/jobs/{job_id}/permission")
def decide_permission(
    job_id: str,
    body: PermissionDecisionBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ws_id = session.workspace_id
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")

    req_id = (body.request_id or body.permission_id or "").strip()
    behavior = (body.behavior or body.decision or "").strip().lower()
    if not req_id or behavior not in {"allow", "deny"}:
        raise HTTPException(status_code=422, detail="request_id and behavior ('allow' or 'deny') are required")

    latest = companion_jobs.latest_event(ws_id, job_id)
    if not latest or latest["kind"] != "permission_request" or latest["payload"].get("request_id") != req_id:
        raise HTTPException(status_code=409, detail="Permission card is stale or no longer pending")

    expected_gen = (
        body.expected_generation
        if body.expected_generation is not None
        else (body.generation if body.generation is not None else job["generation"])
    )
    next_state = "running" if behavior == "allow" else "cancelled"
    updated = companion_jobs.transition(
        ws_id, job_id, "needs_input", next_state,
        "permission_decision",
        {"request_id": req_id, "behavior": behavior},
        expected_generation=expected_gen,
    )
    if not updated:
        raise HTTPException(status_code=409, detail="Permission card generation mismatch")
    if behavior == "deny":
        _revoke_job_grant(ws_id, updated)
    runtime.event_bus.publish(
        ws_id,
        "companion.permission_decided",
        {"job_id": job_id, "request_id": req_id, "behavior": behavior, "state": updated["state"]},
    )
    return {"job": _serialize_job(ws_id, updated)}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    job_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ws_id = session.workspace_id
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")
    if job["state"] not in {"queued", "running", "needs_input"}:
        raise HTTPException(status_code=409, detail=f"Cannot cancel job in state '{job['state']}'")
    _revoke_job_grant(ws_id, job)
    updated = companion_jobs.transition(ws_id, job_id, job["state"], "cancelled", "cancelled", {})
    if not updated:
        raise HTTPException(status_code=409, detail="Job state changed concurrently")
    runtime.event_bus.publish(ws_id, "companion.job_cancelled", {"job_id": job_id})
    return {"job": _serialize_job(ws_id, updated)}


@router.post("/jobs/{job_id}/save-draft", status_code=201)
def save_job_draft(
    job_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    ws_id = session.workspace_id
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["owner_id"] != (session.user_id or "owner"):
        raise HTTPException(status_code=404, detail="Companion job not found")
    if job["state"] != "completed" or not job.get("draft_text"):
        raise HTTPException(status_code=409, detail="Job does not have a completed verified draft")
    if job.get("artifact_id"):
        existing = runtime.repo.get_artifact(ws_id, job["artifact_id"])
        if existing:
            return {"artifact": existing, "job": _serialize_job(ws_id, job)}

    if job.get("capability_scope") == "project_sandbox":
        title_label = job.get("workspace_path") or "Local Repo"
        parts = [job["draft_text"].strip()]
        changed = job.get("changed_files") or []
        if changed:
            parts.append("## Changed Files\n" + "\n".join(f"- `{p}`" for p in changed))
        if job.get("diff_text"):
            parts.append(f"## Unified Diff\n```diff\n{job['diff_text'][:30000]}\n```")
        artifact = runtime.repo.save_artifact(
            ws_id,
            kind="spec",
            title=f"SeedCoder Report — {Path(title_label).name or title_label}",
            content_md="\n\n".join(parts),
            created_by="assistant",
            seed_id=job.get("seed_id"),
            evidence_manifest=[{
                "mode": "project_sandbox",
                "workspace_path": job.get("workspace_path") or "",
                "changed_files": changed,
                "runner": job["runner"],
                "job_id": job["id"],
            }],
        )
    else:
        conv = _lookup_conversation(runtime, ws_id, job["conversation_id"])
        conv_title = (conv or {}).get("conversation", {}).get("title") or "Source conversation"
        artifact = runtime.repo.save_artifact(
            ws_id,
            kind="plan",
            title=f"Companion draft — {conv_title}",
            content_md=job["draft_text"],
            created_by="assistant",
            seed_id=job.get("seed_id"),
            evidence_manifest=[{
                "conversation_id": job["conversation_id"],
                "title": conv_title,
                "messages": [job["source_message"]] if job.get("source_message") is not None else [],
                "runner": job["runner"],
                "job_id": job["id"],
            }],
        )
    linked = companion_jobs.link_artifact(ws_id, job_id, artifact["id"])
    return {"artifact": artifact, "job": _serialize_job(ws_id, linked or job)}


# ---- Paired Companion Device Routes (srdevice_* Bearer Auth) -----------------

@router.post("/pair/claim", status_code=201)
def claim_pairing(
    body: ClaimPairBody,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    claimed = companion_pairing.claim(body.code, body.name)
    if not claimed:
        raise HTTPException(status_code=400, detail="Pairing code is invalid, expired, or already claimed")
    return claimed


@router.get("/device/next")
def device_next_job(
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    job = companion_jobs.next_queued(device["workspace_id"], device["owner_id"], device["id"])
    return {"job": job}


@router.get("/device/jobs/{job_id}")
def device_get_job(
    job_id: str,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    job = companion_jobs.get(device["workspace_id"], job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    return {"job": job, "events": companion_jobs.events(device["workspace_id"], job_id) or []}


@router.post("/device/jobs/{job_id}/claim")
def device_claim_job(
    job_id: str,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    if job["state"] != "queued":
        raise HTTPException(status_code=409, detail="Job is no longer queued")

    grant = agent_tokens.create_token(
        ws_id, f"companion:{job['runner']}:{job_id[:8]}", minutes=20, companion_job_id=job_id
    )
    try:
        updated = companion_jobs.transition(
            ws_id, job_id, "queued", "running", "claimed",
            {"device_id": device["id"], "runner": job["runner"]},
            grant_id=grant["id"], grant_expires_at=grant["expires_at"], expected_generation=0,
        )
    except Exception:
        agent_tokens.revoke_token(ws_id, grant["id"])
        raise
    if not updated:
        agent_tokens.revoke_token(ws_id, grant["id"])
        raise HTTPException(status_code=409, detail="Job was already claimed")
    runtime.event_bus.publish(ws_id, "companion.job_running", {"job_id": job_id, "runner": job["runner"]})
    return {"job": updated, "source_grant_token": grant["token"], "grant_expires_at": grant["expires_at"]}


@router.post("/device/jobs/{job_id}/progress")
def device_report_progress(
    job_id: str,
    body: ProgressEventBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    payload = {
        "step": body.step,
        "tool": body.tool,
        "target": body.target,
        "status": body.status,
        "detail": body.detail,
    }
    ev = companion_jobs.record_event(ws_id, job_id, "progress", payload)
    if not ev:
        raise HTTPException(status_code=409, detail="Job is not running")
    runtime.event_bus.publish(ws_id, "companion.job_progress", {"job_id": job_id, **payload})
    return {"event": ev}


@router.post("/device/jobs/{job_id}/llm")
def device_proxy_llm(
    job_id: str,
    body: DeviceLlmBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    """Managed LLM proxy for paired SeedCoder workers so local repos use workspace OpenRouter ZDR credits with zero local API keys."""
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    if job["state"] != "running":
        raise HTTPException(status_code=409, detail="Job is not running")
    if job.get("capability_scope") != "project_sandbox":
        raise HTTPException(status_code=403, detail="LLM proxy is only enabled for project_sandbox jobs")

    # Lightweight hard-red-line safety gate on user prompt text (hosted mode only)
    for m in body.messages:
        if m.get("role") == "user" and isinstance(m.get("content"), str):
            abuse = evaluate_hosted_prompt(m["content"], mode=runtime.mode)
            if not abuse.allowed:
                raise HTTPException(status_code=400, detail=abuse.message)

    try:
        route = _resolve_companion_llm_route(runtime, ws_id, device["owner_id"], body.model)
    except ModelCallError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None

    text_chunks: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    prompt_tokens = 0
    completion_tokens = 0
    cost_usd = 0.0
    used_model = route.model

    # Normalize tools from either OpenAI function-wrapper format or flat MCP format into ModelGatewayV2 flat format
    normalized_tools: list[dict[str, Any]] = []
    for t in body.tools:
        if not isinstance(t, dict):
            continue
        if isinstance(t.get("function"), dict):
            fn = t["function"]
            if fn.get("name"):
                normalized_tools.append({
                    "name": str(fn["name"]),
                    "description": str(fn.get("description") or ""),
                    "inputSchema": fn.get("parameters") or {"type": "object", "properties": {}},
                })
        elif t.get("name"):
            normalized_tools.append({
                "name": str(t["name"]),
                "description": str(t.get("description") or ""),
                "inputSchema": t.get("inputSchema") or t.get("parameters") or {"type": "object", "properties": {}},
            })

    try:
        for evt in runtime.gateway.stream_chat(route, body.messages, normalized_tools, caller="companion_coder"):
            if evt.kind == "delta" and evt.text:
                text_chunks.append(evt.text)
            elif evt.kind == "tool_call" and evt.tool_call is not None:
                tool_calls.append({
                    "id": evt.tool_call.id,
                    "name": evt.tool_call.name,
                    "arguments": evt.tool_call.arguments,
                })
            elif evt.kind == "done":
                prompt_tokens = evt.prompt_tokens
                completion_tokens = evt.completion_tokens
                cost_usd = evt.cost_usd
                if evt.model:
                    used_model = evt.model
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None

    return {
        "content": "".join(text_chunks),
        "tool_calls": tool_calls,
        "model": used_model,
        "provider": route.provider,
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cost_usd": cost_usd,
        },
    }


@router.post("/device/jobs/{job_id}/permission-request")
def device_request_permission(
    job_id: str,
    body: PermissionRequestBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    payload = {"request_id": body.request_id, "tool": body.tool, "target": body.target, "summary": body.summary}
    updated = companion_jobs.transition(
        ws_id, job_id, "running", "needs_input", "permission_request", payload,
        expected_generation=body.expected_generation,
    )
    if not updated:
        raise HTTPException(status_code=409, detail="Job is not in a claimable running state")
    runtime.event_bus.publish(
        ws_id,
        "companion.permission_requested",
        {"job_id": job_id, "generation": updated["generation"], **payload},
    )
    return {"job": updated}


@router.post("/device/jobs/{job_id}/complete")
def device_complete_job(
    job_id: str,
    body: CompleteJobBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    if job["state"] != "running":
        _revoke_job_grant(ws_id, job)
        raise HTTPException(status_code=409, detail="Job is not running")

    final_text = (body.draft_text or body.summary or "").strip()
    if not final_text:
        _revoke_job_grant(ws_id, job)
        raise HTTPException(status_code=400, detail="Completion summary or draft_text is required")

    if job.get("capability_scope") == "project_sandbox":
        verified = {
            "mode": "project_sandbox",
            "workspace_path": job.get("workspace_path") or "",
            "changed_files": body.changed_files[:100],
            "commands_run": len(body.command_results),
        }
        _revoke_job_grant(ws_id, job)
        updated = companion_jobs.transition(
            ws_id, job_id, "running", "completed", "completed",
            {"verified": verified},
            draft_text=final_text[:20000],
            diff_text=body.diff_text,
            changed_files=body.changed_files,
            command_results=body.command_results,
        )
        if not updated:
            raise HTTPException(status_code=409, detail="Job state changed concurrently")
        runtime.event_bus.publish(ws_id, "companion.job_completed", {"job_id": job_id, "verified": verified})
        return {"job": _serialize_job(ws_id, updated), "verified": verified}

    try:
        if body.source_message is None or not body.quote:
            raise ValueError("source_message and quote are required for archive_read_draft jobs")
        if not companion_jobs.was_read(ws_id, job_id, body.source_message):
            raise ValueError("Quoted source message was never read through SeedReflections MCP")
        conv = _lookup_conversation(runtime, ws_id, job["conversation_id"])
        verified = companion_result.verify(conv, body.source_message, body.quote, final_text)
    except ValueError as exc:
        _revoke_job_grant(ws_id, job)
        companion_jobs.transition(ws_id, job_id, "running", "failed", "verification_failed", {"error": str(exc)}, error=str(exc)[:200])
        raise HTTPException(status_code=400, detail=str(exc)) from None

    _revoke_job_grant(ws_id, job)
    updated = companion_jobs.transition(
        ws_id, job_id, "running", "completed", "completed",
        {"verified": verified},
        draft_text=final_text,
        source_message=body.source_message,
    )
    if not updated:
        raise HTTPException(status_code=409, detail="Job state changed concurrently")
    runtime.event_bus.publish(ws_id, "companion.job_completed", {"job_id": job_id, "verified": verified})
    return {"job": _serialize_job(ws_id, updated), "verified": verified}


@router.post("/device/jobs/{job_id}/fail")
def device_fail_job(
    job_id: str,
    body: FailJobBody,
    request: Request,
    runtime: AppRuntime = Depends(get_runtime),
):
    _ensure_companion_enabled(runtime)
    device = _require_device(request)
    ws_id = device["workspace_id"]
    job = companion_jobs.get(ws_id, job_id)
    if not job or job["device_id"] != device["id"]:
        raise HTTPException(status_code=404, detail="Job not found for device")
    _revoke_job_grant(ws_id, job)
    if job["state"] in {"running", "needs_input"}:
        updated = companion_jobs.transition(ws_id, job_id, job["state"], "failed", "failed", {"error": body.error}, error=body.error)
        runtime.event_bus.publish(ws_id, "companion.job_failed", {"job_id": job_id, "error": body.error})
        return {"job": updated}
    return {"job": job}
