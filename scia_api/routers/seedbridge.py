"""Tokenless consumer SeedBridge pairing, control-plane, device delivery, and silent installer routes."""
from __future__ import annotations

import base64
import io
import json
import re
import urllib.parse
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

import archive_store
import companion_pairing
import tenant_archive_store
from scia_api.deps import AppRuntime, SessionContext, get_runtime, require_authenticated, require_editor
from scia_store.seedbridge_store import SeedBridgeDeviceStore

router = APIRouter(prefix="/api/v2/seedbridge", tags=["seedbridge"])
_REPO_ROOT = Path(__file__).resolve().parents[2]
_PAIR_CODE_RE = re.compile(r"^srpair_[A-Za-z0-9_-]{16,80}$")


def _store(runtime: AppRuntime) -> SeedBridgeDeviceStore:
    data_dir = Path(runtime.repo.db.db_path).parent
    companion_pairing.DB_PATH = data_dir / "companion_pairing.db"
    return SeedBridgeDeviceStore(data_dir / "seedbridge_devices.db")


def _public_origin(request: Request, runtime: AppRuntime) -> str:
    if runtime.public_origin:
        return runtime.public_origin.rstrip("/")
    return str(request.base_url).rstrip("/")


def _bearer_token(authorization: str | None) -> str:
    raw = str(authorization or "").strip()
    if raw.lower().startswith("bearer "):
        return raw[7:].strip()
    return ""


def _require_device(
    runtime: AppRuntime,
    authorization: str | None,
) -> tuple[dict[str, Any], SeedBridgeDeviceStore]:
    store = _store(runtime)
    tok = _bearer_token(authorization)
    verified = companion_pairing.verify(tok)
    if not verified:
        raise HTTPException(status_code=401, detail="Invalid or revoked SeedBridge device session")
    return verified, store


class ClaimBody(BaseModel):
    code: str = Field(..., min_length=10, max_length=120)
    name: str = Field(default="My Computer", min_length=1, max_length=80)
    platform_os: str = Field(default="", max_length=40)
    installation_id: str = Field(default="", max_length=80)


class DeviceReportBody(BaseModel):
    state: str | None = Field(default=None, max_length=32)
    discovered: list[dict[str, Any]] | None = None
    progress: dict[str, Any] | None = None
    errors: list[dict[str, Any]] | None = None
    sync_completed: bool = False
    rescan_completed: bool = False


class DeviceImportBody(BaseModel):
    provider: str = Field(..., min_length=1, max_length=64)
    conversations: list[dict[str, Any]] = Field(..., min_length=1, max_length=100)


class AuthorizeBody(BaseModel):
    providers: list[str] = Field(default_factory=list, max_length=30)


class AddFolderBody(BaseModel):
    path: str = Field(..., min_length=2, max_length=400)
    label: str = Field(default="", max_length=80)
    project_name: str = Field(default="", max_length=80)
    enabled: bool = True


class ToggleFolderBody(BaseModel):
    enabled: bool


class ControlBody(BaseModel):
    action: str = Field(..., pattern="^(pause|resume|sync_now|rescan|disconnect)$")


@router.post("/pair/start", status_code=201)
def start_seedbridge_pairing(
    request: Request,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Create a short-lived (10-minute), single-use pairing code for tokenless SeedBridge approval."""
    _store(runtime)
    owner_id = session.user_id or "owner"
    try:
        req = companion_pairing.create_request(session.workspace_id, owner_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    origin = _public_origin(request, runtime)
    q = urllib.parse.urlencode({"origin": origin, "code": req["code"]})
    return {
        "request_id": req["id"],
        "code": req["code"],
        "expires_at": req["expires_at"],
        "origin": origin,
        "protocol_url": f"seedbridge://pair?{q}",
        "installer_url": f"/api/v2/seedbridge/download?{urllib.parse.urlencode({'code': req['code']})}",
    }


@router.post("/device/claim", status_code=201)
def claim_seedbridge_device(
    body: ClaimBody,
    runtime: AppRuntime = Depends(get_runtime),
):
    """Exchange a single-use short-lived pairing code for a revocable device token (never shown to users)."""
    store = _store(runtime)
    claimed = companion_pairing.claim(body.code.strip(), body.name.strip())
    if not claimed:
        raise HTTPException(status_code=400, detail="Pairing code expired, already used, or device limit reached")
    device = store.register_device(
        device_id=claimed["device_id"],
        workspace_id=claimed["workspace_id"],
        owner_id=claimed["owner_id"],
        name=body.name.strip(),
        platform_os=body.platform_os.strip(),
        installation_id=body.installation_id.strip(),
    )
    for old_id in device.pop("superseded_device_ids", []) or []:
        companion_pairing.revoke(
            claimed["workspace_id"],
            claimed["owner_id"],
            old_id,
        )
    return {
        "device_id": claimed["device_id"],
        "token": claimed["token"],
        "expires_at": claimed["expires_at"],
        "device": device,
    }


@router.post("/device/report")
def report_seedbridge_device(
    body: DeviceReportBody,
    authorization: str | None = Header(default=None),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Companion heartbeat: reports discovered platforms, live progress & errors; receives web UI policy."""
    verified, store = _require_device(runtime, authorization)
    updated = store.record_report(
        verified["id"],
        state=body.state,
        discovered=body.discovered,
        progress=body.progress,
        errors=body.errors,
        sync_completed=body.sync_completed,
        rescan_completed=body.rescan_completed,
    )
    if not updated:
        raise HTTPException(status_code=401, detail="SeedBridge device was disconnected")
    return {
        "active": True,
        "paused": updated["paused"],
        "authorized_providers": updated["authorized_providers"],
        "custom_folders": updated.get("custom_folders", []),
        "sync_requested_at": updated["sync_requested_at"],
        "rescan_requested_at": updated["rescan_requested_at"],
    }


@router.post("/device/import", status_code=202)
def import_from_seedbridge_device(
    body: DeviceImportBody,
    authorization: str | None = Header(default=None),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Deliver conversations from a paired SeedBridge companion strictly into its owner's workspace."""
    verified, store = _require_device(runtime, authorization)
    device = store.get_device(verified["workspace_id"], verified["owner_id"], verified["id"])
    if not device:
        raise HTTPException(status_code=401, detail="SeedBridge device was disconnected")
    if device["paused"]:
        raise HTTPException(status_code=409, detail="SeedBridge syncing is paused in SeedReflections")
    provider = body.provider.strip().lower()
    if provider.startswith("folder:"):
        folder_id = provider.split(":", 1)[1]
        allowed_folders = {
            str(f.get("id") or "").lower()
            for f in (device.get("custom_folders") or [])
            if f.get("enabled")
        }
        if folder_id not in allowed_folders:
            raise HTTPException(status_code=403, detail=f"Knowledge Folder '{folder_id}' is not enabled in SeedReflections")
    elif provider not in set(device["authorized_providers"]):
        raise HTTPException(status_code=403, detail=f"Platform '{provider}' is not authorized in SeedReflections")

    normalized = []
    default_platform = "work_folder" if provider.startswith("folder:") else provider
    for item in body.conversations:
        if not isinstance(item, dict):
            continue
        rec = dict(item)
        rec.setdefault("source_platform", default_platform)
        normalized.append(rec)
    if not normalized:
        raise HTTPException(status_code=400, detail="No valid conversations in batch")

    payload = json.dumps({"conversations": normalized}, ensure_ascii=False)
    safe_tag = re.sub(r"[^a-z0-9_-]+", "-", provider).strip("-") or "seedbridge"
    filename = f"{safe_tag}-seedbridge-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.json"
    ws_id = verified["workspace_id"]
    if runtime.mode == "local" and ws_id == "local":
        result = archive_store.import_json(payload, filename)
    elif runtime.legacy_data_bridge:
        result = tenant_archive_store.import_json(ws_id, payload, filename)
    else:
        result = runtime.repo.import_conversations(ws_id, normalized, filename=filename, platform=default_platform)
    delivered = int(result.get("conversation_count") or len(normalized))
    store.record_delivery(verified["id"], delivered)
    runtime.event_bus.publish(
        ws_id,
        "archive.updated",
        {"source": "seedbridge", "provider": provider, "conversation_count": delivered},
    )
    return {"status": "imported", "conversation_count": delivered, "provider": provider}


@router.get("/devices")
def list_seedbridge_devices(
    session: SessionContext = Depends(require_authenticated),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Return paired SeedBridge computers, discovered apps/counts, live progress, errors, and pause state."""
    store = _store(runtime)
    owner_id = session.user_id or "owner"
    return {"devices": store.list_devices(session.workspace_id, owner_id)}


@router.post("/devices/{device_id}/authorize")
def authorize_seedbridge_platforms(
    device_id: str,
    body: AuthorizeBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Persist the user's explicit per-platform selection (never 'all' by default; Downloads strictly opt-in)."""
    store = _store(runtime)
    owner_id = session.user_id or "owner"
    updated = store.set_authorized_providers(session.workspace_id, owner_id, device_id, body.providers)
    if not updated:
        raise HTTPException(status_code=404, detail="SeedBridge device not found")
    return {"device": updated}


@router.post("/devices/{device_id}/folders", status_code=201)
def add_seedbridge_knowledge_folder(
    device_id: str,
    body: AddFolderBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Explicitly authorize a user-selected local Knowledge Folder (PDFs, Markdown, Word docs, notes) for read-only sync."""
    store = _store(runtime)
    owner_id = session.user_id or "owner"
    try:
        updated = store.add_custom_folder(
            session.workspace_id,
            owner_id,
            device_id,
            path=body.path,
            label=body.label,
            project_name=body.project_name,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not updated:
        raise HTTPException(status_code=404, detail="SeedBridge device not found")
    return {"device": updated}


@router.delete("/devices/{device_id}/folders/{folder_id}")
def remove_seedbridge_knowledge_folder(
    device_id: str,
    folder_id: str,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Remove a user-selected Knowledge Folder from SeedBridge sync (already imported library entries remain)."""
    store = _store(runtime)
    owner_id = session.user_id or "owner"
    updated = store.remove_custom_folder(session.workspace_id, owner_id, device_id, folder_id)
    if not updated:
        raise HTTPException(status_code=404, detail="SeedBridge device not found")
    return {"device": updated}


@router.post("/devices/{device_id}/folders/{folder_id}/toggle")
def toggle_seedbridge_knowledge_folder(
    device_id: str,
    folder_id: str,
    body: ToggleFolderBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Enable or pause a user-selected Knowledge Folder without removing it."""
    store = _store(runtime)
    owner_id = session.user_id or "owner"
    updated = store.toggle_custom_folder(session.workspace_id, owner_id, device_id, folder_id, body.enabled)
    if not updated:
        raise HTTPException(status_code=404, detail="SeedBridge device or folder not found")
    return {"device": updated}


@router.post("/devices/{device_id}/control")
def control_seedbridge_device(
    device_id: str,
    body: ControlBody,
    session: SessionContext = Depends(require_editor),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Pause, resume, trigger sync/rescan, or disconnect a paired SeedBridge companion from the web UI."""
    store = _store(runtime)
    owner_id = session.user_id or "owner"
    updated = store.set_control_action(session.workspace_id, owner_id, device_id, body.action)
    if not updated:
        raise HTTPException(status_code=404, detail="SeedBridge device not found")
    if body.action == "disconnect":
        companion_pairing.revoke(session.workspace_id, owner_id, device_id)
    return {"device": updated, "action": body.action}


@router.get("/download")
@router.get("/installer")
def download_seedbridge_installer(
    request: Request,
    code: str = Query(default="", max_length=120),
    runtime: AppRuntime = Depends(get_runtime),
):
    """Package the standalone silent SeedBridge v3.0 installer (protocol handler + no open terminal window).

    When invoked with a short-lived single-use `srpair_...` code from the logged-in SeedReflections UI,
    embeds a temporary `pair_bootstrap.json` that the installer claims and immediately deletes so the
    user never sees or copies any API key.
    """
    client_path = _REPO_ROOT / "seedbridge_client.py"
    formats_path = _REPO_ROOT / "cli" / "cli_anything" / "seedreflections" / "core" / "source_formats.py"
    if not client_path.is_file() or not formats_path.is_file():
        raise HTTPException(status_code=404, detail="SeedBridge package files not found")

    origin = _public_origin(request, runtime)
    clean_code = code.strip() if _PAIR_CODE_RE.match(code.strip()) else ""

    py_unpack = (
        "import json, os, pathlib, re, urllib.parse, urllib.request, zipfile\n"
        "stage = pathlib.Path(os.environ['STAGE_DIR'])\n"
        "stage.mkdir(parents=True, exist_ok=True)\n"
        "hint = os.environ.get('WORK_DIR', '')\n"
        "profile = pathlib.Path(os.environ.get('USERPROFILE', str(pathlib.Path.home())))\n"
        "dl_dir, desk_dir = profile / 'Downloads', profile / 'Desktop'\n"
        "zip_path = None\n"
        "m = re.search(r'(seedreflections-seedbridge[^\\\\/:*?\"<>|]*\\.zip)', hint, re.I)\n"
        "if m:\n"
        "    cand = dl_dir / m.group(1)\n"
        "    if cand.is_file():\n"
        "        zip_path = cand\n"
        "if zip_path is None:\n"
        "    cands = []\n"
        "    for d in (dl_dir, desk_dir):\n"
        "        if d.is_dir():\n"
        "            cands.extend(d.glob('seedreflections-seedbridge*.zip'))\n"
        "    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)\n"
        "    if cands:\n"
        "        zip_path = cands[0]\n"
        "if zip_path is not None:\n"
        "    with zipfile.ZipFile(zip_path, 'r') as zf:\n"
        "        zf.extractall(stage)\n"
        "else:\n"
        "    dl_zip = stage / 'seedbridge.zip'\n"
        "    origin = os.environ.get('SR_ORIGIN', '').rstrip('/')\n"
        "    code = os.environ.get('SR_CODE', '')\n"
        "    q = ('?code=' + urllib.parse.quote(code)) if code else ''\n"
        "    urllib.request.urlretrieve(origin + '/api/v2/seedbridge/download' + q, dl_zip)\n"
        "    with zipfile.ZipFile(dl_zip, 'r') as zf:\n"
        "        zf.extractall(stage)\n"
        "    dl_zip.unlink(missing_ok=True)\n"
        "code = os.environ.get('SR_CODE', '')\n"
        "boot = stage / 'pair_bootstrap.json'\n"
        "if code and not boot.is_file():\n"
        "    boot.write_text(json.dumps({'server': os.environ.get('SR_ORIGIN', ''), 'code': code}), encoding='utf-8')\n"
    )
    py_b64 = base64.b64encode(py_unpack.encode("utf-8")).decode("ascii")

    install_cmd = (
        "@echo off\r\n"
        "setlocal\r\n"
        "set \"WORK_DIR=%~dp0\"\r\n"
        "set \"STAGE_DIR=%LOCALAPPDATA%\\SeedReflections\\SeedBridge\\_stage_%RANDOM%\"\r\n"
        "set \"USED_STAGE=0\"\r\n"
        f"set \"SR_ORIGIN={origin}\"\r\n"
        f"set \"SR_CODE={clean_code}\"\r\n"
        "cd /d \"%WORK_DIR%\"\r\n"
        "echo Installing SeedBridge Companion (read-only, silent background sync)...\r\n"
        "set \"PYEXE=\"\r\n"
        "where python >nul 2>nul\r\n"
        "if %errorlevel%==0 set \"PYEXE=python\"\r\n"
        "if not defined PYEXE (\r\n"
        "  where py >nul 2>nul\r\n"
        "  if %errorlevel%==0 set \"PYEXE=py -3\"\r\n"
        ")\r\n"
        "if not defined PYEXE (\r\n"
        "  echo.\r\n"
        "  echo Python 3 was not found on this PC. Install Python 3 from https://www.python.org/downloads/ and re-run Install-SeedBridge.cmd.\r\n"
        "  pause\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        "if not exist \"seedbridge_client.py\" (\r\n"
        "  echo Detected launch directly from inside a ZIP preview - unpacking SeedBridge automatically...\r\n"
        f"  %PYEXE% -c \"import base64; exec(base64.b64decode('{py_b64}').decode('utf-8'))\"\r\n"
        "  if errorlevel 1 (\r\n"
        "    echo.\r\n"
        "    echo Could not unpack the SeedBridge ZIP automatically.\r\n"
        "    echo Right-click seedreflections-seedbridge.zip, click Extract All, then double-click Install-SeedBridge.cmd.\r\n"
        "    pause\r\n"
        "    exit /b 1\r\n"
        "  )\r\n"
        "  set \"USED_STAGE=1\"\r\n"
        "  cd /d \"%STAGE_DIR%\"\r\n"
        ")\r\n"
        "%PYEXE% seedbridge_client.py install --server \"%SR_ORIGIN%\"\r\n"
        "set \"INSTALL_RC=%errorlevel%\"\r\n"
        "if \"%USED_STAGE%\"==\"1\" (\r\n"
        "  cd /d \"%TEMP%\"\r\n"
        "  rmdir /s /q \"%STAGE_DIR%\" >nul 2>nul\r\n"
        ")\r\n"
        "if %INSTALL_RC% neq 0 (\r\n"
        "  echo.\r\n"
        "  echo SeedBridge installation could not finish - exit code %INSTALL_RC%.\r\n"
        "  pause\r\n"
        "  exit /b 1\r\n"
        ")\r\n"
        "echo.\r\n"
        "echo SeedBridge is installed and running silently in the background!\r\n"
        "echo Return to your SeedReflections browser tab to choose which AI apps to sync.\r\n"
        "timeout /t 4 >nul\r\n"
    )
    install_sh = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "cd \"$(dirname \"$0\")\"\n"
        f"python3 seedbridge_client.py install --server \"{origin}\"\n"
        "echo \"SeedBridge is installed and running silently in the background. Return to SeedReflections to pick which platforms to sync.\"\n"
    )
    readme = (
        "SeedBridge Companion Installer (v3.3)\n"
        "=====================================\n\n"
        "1. Unzip this folder (or just double-click Install-SeedBridge.cmd — it auto-unpacks if run inside the ZIP).\n"
        "2. Windows: double-click Install-SeedBridge.cmd\n"
        "   macOS / Linux: run  bash install-seedbridge.sh\n"
        "3. Return to your SeedReflections browser tab — your computer will appear automatically.\n"
        "4. Check ONLY the AI apps or exports you want to sync (nothing is synced until you choose)\n"
        "   and manage progress, pause, resume, and disconnect right inside SeedReflections.\n\n"
        "Supports Antigravity Chats + Antigravity Docs & Blueprints, Codex, Claude Code/Cowork,\n"
        "Cursor, Gemini CLI, Google AI Studio, multi-part 2 GB+ Google Takeout ZIPs (Gmail .mbox\n"
        "streaming without attachments, Gemini Apps, AI Studio, Calendar, Keep — skipping heavy\n"
        "photos/videos automatically), ChatGPT, Claude, Grok, and Opt-In Knowledge Folders (.pdf/.docx/.md/.txt).\n\n"
        "No API token copy/paste. No open command window. Read-only — never alters your files.\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(client_path, arcname="seedbridge_client.py")
        zf.write(formats_path, arcname="source_formats.py")
        zf.writestr("Install-SeedBridge.cmd", install_cmd)
        # Keep Run-SeedBridge.bat alias pointing to the clean installer so muscle memory never breaks
        zf.writestr("Run-SeedBridge.bat", install_cmd)
        sh_info = zipfile.ZipInfo("install-seedbridge.sh")
        sh_info.external_attr = 0o755 << 16
        zf.writestr(sh_info, install_sh)
        zf.writestr("README.txt", readme)
        if clean_code:
            zf.writestr(
                "pair_bootstrap.json",
                json.dumps({"server": origin, "code": clean_code}, indent=2),
            )
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="seedreflections-seedbridge.zip"',
            "Cache-Control": "no-store",
        },
    )
