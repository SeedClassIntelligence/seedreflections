"""System health, capabilities, session bootstrap, runner catalog, and Private Local launcher endpoints."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import Response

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


@router.get("/local/download")
def download_private_local_launcher():
    """Package a 1-click Private Local launcher ZIP (Windows .cmd + macOS/Linux .sh + README).

    Runs the open-source SeedReflections workspace strictly on 127.0.0.1:8476 with
    SEED_REFLECTIONS_MODE=local and local Ollama auto-detection so archive data, search,
    backups, and local model calls never leave the user's computer.
    """
    repo_url = "https://github.com/SeedClassIntelligence/seedreflections.git"

    start_cmd = (
        "@echo off\r\n"
        "setlocal\r\n"
        "echo ============================================================\r\n"
        "echo  SeedReflections Private Local Mode (127.0.0.1:8476)\r\n"
        "echo  Archive, search, backups, and Ollama inference stay local.\r\n"
        "echo ============================================================\r\n"
        "echo.\r\n"
        "where python >nul 2>nul\r\n"
        "if %errorlevel%==0 (\r\n"
        "  set PYEXE=python\r\n"
        ") else (\r\n"
        "  where py >nul 2>nul\r\n"
        "  if %errorlevel%==0 (\r\n"
        "    set PYEXE=py -3\r\n"
        "  ) else (\r\n"
        "    echo Python 3.10+ is required. Download from https://python.org and re-run.\r\n"
        "    pause\r\n"
        "    exit /b 1\r\n"
        "  )\r\n"
        ")\r\n"
        "set INSTALL_DIR=%LOCALAPPDATA%\\SeedReflections-Local\r\n"
        "if not exist \"%INSTALL_DIR%\\scia_api\\app.py\" (\r\n"
        "  where git >nul 2>nul\r\n"
        "  if %errorlevel% neq 0 (\r\n"
        "    echo Git is required on first install. Download from https://git-scm.com and re-run.\r\n"
        "    pause\r\n"
        "    exit /b 1\r\n"
        "  )\r\n"
        "  echo Downloading SeedReflections open-source workspace into %INSTALL_DIR%...\r\n"
        f"  git clone --depth 1 \"{repo_url}\" \"%INSTALL_DIR%\"\r\n"
        "  if %errorlevel% neq 0 ( pause & exit /b 1 )\r\n"
        ") else (\r\n"
        "  echo Found existing local installation at %INSTALL_DIR%.\r\n"
        ")\r\n"
        "cd /d \"%INSTALL_DIR%\"\r\n"
        "if not exist \".venv\\Scripts\\python.exe\" (\r\n"
        "  echo Creating isolated Python virtual environment...\r\n"
        "  %PYEXE% -m venv .venv\r\n"
        "  .venv\\Scripts\\python.exe -m pip install --upgrade pip\r\n"
        "  .venv\\Scripts\\python.exe -m pip install -r requirements.txt\r\n"
        ")\r\n"
        "set SEED_REFLECTIONS_MODE=local\r\n"
        "set SEED_REFLECTIONS_HOST=127.0.0.1\r\n"
        "set SEED_REFLECTIONS_PORT=8476\r\n"
        "set SEED_REFLECTIONS_COMPANION_ENABLED=1\r\n"
        "echo.\r\n"
        "echo Launching Private Local SeedReflections at http://127.0.0.1:8476/consumer\r\n"
        "echo Tip: Install Ollama (https://ollama.com) and run `ollama pull qwen4:35b-a3b` for offline AI.\r\n"
        "echo Press Ctrl+C in this window to stop the local server.\r\n"
        "start \"\" \"http://127.0.0.1:8476/consumer\"\r\n"
        ".venv\\Scripts\\python.exe -m uvicorn scia_api.app:app --host 127.0.0.1 --port 8476\r\n"
    )

    start_sh = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "INSTALL_DIR=\"${HOME}/.seedreflections-local\"\n"
        "echo \"=== SeedReflections Private Local Mode (127.0.0.1:8476) ===\"\n"
        "if [ ! -f \"${INSTALL_DIR}/scia_api/app.py\" ]; then\n"
        f"  git clone --depth 1 \"{repo_url}\" \"${{INSTALL_DIR}}\"\n"
        "fi\n"
        "cd \"${INSTALL_DIR}\"\n"
        "if [ ! -x \".venv/bin/python\" ]; then\n"
        "  python3 -m venv .venv\n"
        "  .venv/bin/python -m pip install --upgrade pip\n"
        "  .venv/bin/python -m pip install -r requirements.txt\n"
        "fi\n"
        "export SEED_REFLECTIONS_MODE=local\n"
        "export SEED_REFLECTIONS_HOST=127.0.0.1\n"
        "export SEED_REFLECTIONS_PORT=8476\n"
        "export SEED_REFLECTIONS_COMPANION_ENABLED=1\n"
        "echo \"Opening http://127.0.0.1:8476/consumer (Ctrl+C to stop)...\"\n"
        "(sleep 2 && (open \"http://127.0.0.1:8476/consumer\" 2>/dev/null || xdg-open \"http://127.0.0.1:8476/consumer\" 2>/dev/null || true)) &\n"
        "exec .venv/bin/python -m uvicorn scia_api.app:app --host 127.0.0.1 --port 8476\n"
    )

    readme = (
        "SeedReflections — Private Local Mode Launcher\n"
        "=============================================\n\n"
        "What this gives you:\n"
        "  1. Runs the full SeedReflections server strictly on http://127.0.0.1:8476\n"
        "  2. Keeps your SQLite archive, search index, Isolated Projects, and backups 100% on your machine.\n"
        "  3. Auto-detects any local model installed in Ollama (e.g. `ollama pull qwen4:35b-a3b`).\n"
        "  4. Enables the Pre-Send Cloud Disclosure Gate by default so nothing is ever sent to a\n"
        "     cloud API without showing you the exact context and destination first.\n\n"
        "How to start:\n"
        "  - Windows: Unzip this folder and double-click Start-Private-Local.cmd\n"
        "  - macOS/Linux: Unzip and run ./start-private-local.sh\n\n"
        "Important note about previously hosted archives:\n"
        "  Running Private Local mode keeps all NEW local data strictly on your computer, but it does\n"
        "  not automatically delete conversations previously synced to https://seedreflections.com.\n"
        "  To erase a hosted copy, sign in to https://seedreflections.com -> Settings -> Delete account.\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SeedReflections-Local/Start-Private-Local.cmd", start_cmd)
        info = zipfile.ZipInfo("SeedReflections-Local/start-private-local.sh")
        info.external_attr = 0o755 << 16
        zf.writestr(info, start_sh)
        zf.writestr("SeedReflections-Local/README-Private-Local.txt", readme)

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="SeedReflections-Private-Local.zip"',
            "Cache-Control": "no-store",
        },
    )
