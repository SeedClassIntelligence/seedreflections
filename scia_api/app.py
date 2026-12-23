"""Modular FastAPI application factory for SeedReflections Unified Control Plane.

Serves BOTH:
  1. The complete SeedReflections platform (front-page website `/`, `/consumer`
     with SeedBridge, Library, Review, Overview, Tools, Prompt Engine, Settings,
     and `/admin`) via the in-process legacy bridge.
  2. The upgraded Phase 1-5 Control Plane (SSE streaming + native tools,
     persistent Work Sessions + unified diff proposals, pluggable OpenCode /
     Goose companion protocol, live OAuth 2.1 PKCE connectors, MCP + RFC 9728,
     Seed Signature digest bridge, and the Antigravity-style Agentic Workspace).

Run locally with:
    uvicorn scia_api.app:app --host 127.0.0.1 --port 8476
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from scia_api.code_sandbox import GeneratedFileStore
from scia_api.deps import AppRuntime, is_local_request_allowed
from scia_api.event_bus import WorkspaceEventBus
from scia_api.legacy_bridge import proxy_to_legacy
from scia_api.model_gateway_v2 import ModelGatewayV2
from scia_api.model_router import WorkspaceRateLimiter
from scia_api.module_system import ModuleSystemStore
from scia_api.routers import archive, artifacts, companion, connectors, mcp, modules as modules_router, projects, review, seedbridge, srt1 as srt1_router, system, work
from scia_api.srt1_bridge import SRT1Manager
from scia_api.work_jobs import DeepWorkJobStore
from scia_api.worker import BackgroundJobWorker
from scia_api.working_memory import WorkingMemoryStore
from scia_connectors import OAuthStateStore, default_connectors
from scia_store import LocalBlobStore, SQLiteDatabase, UnifiedArchiveRepository

ROOT = Path(__file__).resolve().parents[1]


def create_app(
    *,
    mode: str | None = None,
    public_origin: str | None = None,
    data_dir: str | Path | None = None,
    gateway: ModelGatewayV2 | None = None,
    connector_adapters: dict | None = None,
    companion_enabled: bool | None = None,
    billing_enabled: bool | None = None,
    teams_enabled: bool | None = None,
    external_ai_enabled: bool | None = None,
    legacy_platform_enabled: bool = True,
    legacy_data_bridge: bool | None = None,
) -> FastAPI:
    resolved_mode = (mode or os.environ.get("SEED_REFLECTIONS_MODE", "local")).strip().lower()
    if resolved_mode not in {"local", "hosted", "enterprise"}:
        raise RuntimeError(f"Invalid SEED_REFLECTIONS_MODE: {resolved_mode}")

    resolved_origin = (
        public_origin
        if public_origin is not None
        else os.environ.get("SEED_REFLECTIONS_PUBLIC_ORIGIN", "" if resolved_mode != "local" else "")
    ).rstrip("/")
    if resolved_mode != "local" and (not resolved_origin or resolved_origin == "*"):
        raise RuntimeError("Hosted/enterprise mode requires an explicit SEED_REFLECTIONS_PUBLIC_ORIGIN")

    default_data_dir = Path(os.environ.get("SEED_REFLECTIONS_DATA_DIR", ROOT / "data"))
    base_dir = Path(data_dir) if data_dir is not None else default_data_dir
    # Auto-enable legacy archive/artifact unification for real deployments while
    # keeping isolated temp-dir unit tests completely hermetic unless explicitly enabled.
    resolved_legacy_data_bridge = (
        legacy_data_bridge
        if legacy_data_bridge is not None
        else (legacy_platform_enabled and data_dir is None)
    )

    db = SQLiteDatabase(base_dir / "unified.db")
    blobs = LocalBlobStore(base_dir / "blobs")
    repo = UnifiedArchiveRepository(db, blobs)
    event_bus = WorkspaceEventBus()
    worker = BackgroundJobWorker(repo, event_bus)
    model_gw = gateway or ModelGatewayV2(
        monthly_budget_usd=float(os.environ.get("SEED_REFLECTIONS_AI_MONTHLY_BUDGET_USD", "50.0")),
        rate_limiter=WorkspaceRateLimiter(base_dir / "usage_throttle.db"),
    )

    oauth_state_store = OAuthStateStore(base_dir / "oauth_connectors.db")
    memory_store = WorkingMemoryStore(base_dir / "working_memory.db")
    generated_files = GeneratedFileStore(base_dir / "working_memory.db", base_dir / "blobs")
    deep_jobs = DeepWorkJobStore(db)
    srt1_mgr = SRT1Manager(base_dir)
    module_sys = ModuleSystemStore(base_dir / "module_system.db")
    resolved_connectors = connector_adapters if connector_adapters is not None else default_connectors()

    runtime = AppRuntime(
        mode=resolved_mode,
        public_origin=resolved_origin,
        repo=repo,
        event_bus=event_bus,
        worker=worker,
        gateway=model_gw,
        connectors=resolved_connectors,
        oauth_state_store=oauth_state_store,
        memory_store=memory_store,
        generated_files=generated_files,
        deep_jobs=deep_jobs,
        srt1=srt1_mgr,
        module_system=module_sys,
        companion_enabled=(
            companion_enabled
            if companion_enabled is not None
            else os.environ.get("SEED_REFLECTIONS_COMPANION_ENABLED", "0") == "1"
        ),
        billing_enabled=(
            billing_enabled
            if billing_enabled is not None
            else os.environ.get("SEED_REFLECTIONS_BILLING_ENABLED", "0") == "1"
        ),
        teams_enabled=(
            teams_enabled
            if teams_enabled is not None
            else os.environ.get("SEED_REFLECTIONS_TEAM_ENABLED", "0") == "1"
        ),
        external_ai_enabled=(
            external_ai_enabled
            if external_ai_enabled is not None
            else (
                os.environ.get("SEED_REFLECTIONS_EXTERNAL_AI_ENABLED") == "1"
                or (
                    os.environ.get("SEED_REFLECTIONS_EXTERNAL_AI_ENABLED") != "0"
                    and bool(
                        (os.environ.get("OPENROUTER_API_KEY") or "").strip()
                        or (os.environ.get("OPENAI_API_KEY") or "").strip()
                        or (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
                        or (os.environ.get("GEMINI_API_KEY") or "").strip()
                    )
                )
            )
        ),
        legacy_platform_enabled=legacy_platform_enabled,
        legacy_data_bridge=resolved_legacy_data_bridge,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if resolved_legacy_data_bridge and data_dir is None:
            import import_queue
            import_queue.resume(event_bus)
        from scia_api.auto_topics import ImportOrganizer
        organizer = ImportOrganizer(runtime)
        runtime.import_organizer = organizer
        event_bus.import_wakeup = organizer.wake
        organizer.start()
        try:
            yield
        finally:
            event_bus.import_wakeup = None
            organizer.close()
            worker.shutdown()

    api = FastAPI(
        title="SeedReflections Control Plane",
        version="2.0.0",
        docs_url=None if resolved_mode != "local" else "/api/v2/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    api.state.runtime = runtime

    @api.middleware("http")
    async def security_and_cors_middleware(request: Request, call_next):
        raw_path = (request.scope.get("raw_path") or b"").decode("latin-1", errors="ignore").lower()
        if ".." in request.url.path or "%2e%2e" in raw_path or ".." in raw_path:
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        if not is_local_request_allowed(request, runtime.mode):
            return JSONResponse(
                status_code=403,
                content={"error": "Local requests require a loopback Host and matching Origin"},
            )
        if request.method == "OPTIONS":
            resp = JSONResponse(status_code=204, content=None)
        else:
            resp = await call_next(request)

        # Strict CORS + security headers matching Caddy / S1 contract.
        origin = (request.headers.get("origin") or "").strip().rstrip("/")
        ext_allowed_paths = {
            "/api/v2/integrations/import",
            "/api/v2/integrations/import-attachment",
            "/api/v2/integrations/ping",
            "/api/v2/integrations/clipper-pair/start",
            "/api/v2/integrations/clipper-pair/poll",
        }
        if runtime.mode == "local":
            if origin:
                resp.headers["Access-Control-Allow-Origin"] = origin
        elif origin.startswith(("chrome-extension://", "moz-extension://")) and request.url.path in ext_allowed_paths:
            resp.headers["Access-Control-Allow-Origin"] = origin
        elif runtime.public_origin:
            resp.headers["Access-Control-Allow-Origin"] = runtime.public_origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob: https:; "
            "connect-src 'self' http://127.0.0.1:* http://localhost:*; "
            "frame-src 'self' seedbridge:; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'",
        )
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    api.include_router(system.router)
    api.include_router(archive.router)
    api.include_router(projects.router)
    api.include_router(modules_router.router)
    api.include_router(review.router)
    api.include_router(srt1_router.router)
    api.include_router(artifacts.router)
    api.include_router(work.router)
    api.include_router(companion.router)
    api.include_router(connectors.router)
    api.include_router(mcp.router)
    api.include_router(seedbridge.router)

    web_dist = (ROOT / "web" / "dist").resolve()
    embed_dist = (ROOT / "web" / "dist-embed").resolve()

    def _safe_file(base: Path, rel_path: str) -> Path | None:
        if not base.is_dir():
            return None
        candidate = (base / rel_path.lstrip("/")).resolve()
        if not candidate.is_relative_to(base) or not candidate.is_file():
            return None
        return candidate

    @api.get("/assets/evidence.js")
    def serve_evidence():
        return FileResponse(ROOT / "assets" / "evidence.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    @api.get("/assets/agent-workspace.js")
    def serve_embedded_workspace_js():
        target = _safe_file(embed_dist, "agent-workspace.js")
        if not target:
            return JSONResponse(status_code=404, content={"detail": "Agent workspace bundle not built"})
        return FileResponse(target, media_type="application/javascript", headers={"Cache-Control": "no-cache"})

    @api.get("/assets/agent-workspace.css")
    def serve_embedded_workspace_css():
        target = _safe_file(embed_dist, "agent-workspace.css")
        if not target:
            return JSONResponse(status_code=404, content={"detail": "Agent workspace stylesheet not built"})
        return FileResponse(target, media_type="text/css", headers={"Cache-Control": "no-cache"})

    @api.get("/app")
    def serve_spa_root():
        index_file = _safe_file(web_dist, "index.html")
        if not index_file:
            return JSONResponse(status_code=404, content={"detail": "Frontend bundle not built (run npm run build in web/)"})
        return FileResponse(index_file, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})

    @api.get("/app/{asset_path:path}")
    def serve_spa_asset(asset_path: str):
        target = _safe_file(web_dist, asset_path)
        if target:
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if asset_path.startswith("assets/") else {"Cache-Control": "no-cache"}
            return FileResponse(target, headers=headers)
        if "." in Path(asset_path).name:
            return JSONResponse(status_code=404, content={"detail": "Asset not found"})
        index_file = _safe_file(web_dist, "index.html")
        if not index_file:
            return JSONResponse(status_code=404, content={"detail": "Frontend bundle not built"})
        return FileResponse(index_file, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})

    @api.get("/workspace")
    def redirect_workspace():
        return RedirectResponse(url="/app", status_code=302)

    if legacy_platform_enabled:
        @api.api_route("/", methods=["GET", "HEAD"])
        async def legacy_root(request: Request):
            return await proxy_to_legacy(
                request,
                mode=runtime.mode,
                public_origin=runtime.public_origin,
                companion_enabled=runtime.companion_enabled,
            )

        @api.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"])
        async def legacy_catchall(request: Request, full_path: str):
            resp = await proxy_to_legacy(
                request,
                mode=runtime.mode,
                public_origin=runtime.public_origin,
                companion_enabled=runtime.companion_enabled,
            )
            if (
                request.method == "POST"
                and request.url.path == "/api/v2/integrations/import"
                and resp.status_code in {200, 201, 202}
            ):
                try:
                    import json as _json
                    import integration_store as _integration_store

                    auth_hdr = request.headers.get("authorization", "")
                    bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
                    integration = _integration_store.authenticate(bearer) if bearer else None
                    if integration:
                        payload = _json.loads(resp.body.decode("utf-8", errors="ignore") or "{}")
                        runtime.event_bus.publish(
                            integration["workspace_id"],
                            "archive.updated",
                            {
                                "source": "seedbridge_anywhere",
                                "provider": integration.get("provider"),
                                "integration_id": integration.get("id"),
                                "conversation_count": payload.get("conversation_count", 0),
                                "message_count": payload.get("message_count", 0),
                            },
                        )
                except Exception:
                    pass
            return resp

    return api


app = create_app()
