"""SeedBridge v2.0 desktop companion for automated, user-consented hosted synchronization.

Pure Python 3 standard library when distributed standalone (zero pip install required).
Pairing validates a scoped delivery token; `scan` discovers known local AI apps and
export archives (Antigravity, Codex, Claude Code, Gemini CLI, OpenCode, Cursor, Jan,
and Downloads AI Exports) with exact counts; `auto` lets you pick platforms or Load All
in one step without ever pasting a folder path; `sync` / `watch` deliver only changed
conversation files incrementally via SHA-256 hashing.
"""
from __future__ import annotations

import argparse, base64, ctypes, hashlib, json, os, platform, secrets, shutil, socket, sqlite3, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, zipfile
from contextlib import contextmanager
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

try:
    from cli.cli_anything.seedreflections.core.source_formats import (
        candidate_conversation_files,
        conversation_message_count,
        eligible_file,
        iter_conversations_from_file,
        provider_catalog,
        summarize_knowledge_folder,
    )
except ImportError:
    from source_formats import (
        candidate_conversation_files,
        conversation_message_count,
        eligible_file,
        iter_conversations_from_file,
        provider_catalog,
        summarize_knowledge_folder,
    )

VERSION = "3.3"
DEFAULT_SERVER = "https://seedreflections.com"
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_ZIP_BYTES = 50 * 1024 * 1024 * 1024
MAX_SESSION_FILE_BYTES = 250 * 1024 * 1024
FAST_ZIP_HASH_THRESHOLD = 100 * 1024 * 1024
PROVIDERS = provider_catalog()


def _providers():
    return provider_catalog()


def _file_limit(path):
    suffix = path.suffix.lower()
    if suffix in {".zip", ".mbox"}:
        return MAX_ZIP_BYTES
    return MAX_FILE_BYTES if suffix == ".json" else MAX_SESSION_FILE_BYTES


def _file_sha256(path):
    """Hash files for incremental sync; for >100MB ZIPs or .mbox mail archives,
    compute a fast deterministic fingerprint without re-reading gigabytes every 60s."""
    st = path.stat()
    suffix = path.suffix.lower()
    if suffix == ".zip" and st.st_size > FAST_ZIP_HASH_THRESHOLD:
        digest = hashlib.sha256()
        digest.update(f"zipv1:{st.st_size}:{st.st_mtime_ns}\n".encode("utf-8"))
        try:
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    digest.update(f"{info.filename}|{info.file_size}|{info.CRC}\n".encode("utf-8", errors="replace"))
            return digest.hexdigest()
        except Exception:
            pass
    if suffix == ".mbox" and st.st_size > FAST_ZIP_HASH_THRESHOLD:
        digest = hashlib.sha256()
        digest.update(f"mboxv1:{st.st_size}:{st.st_mtime_ns}\n".encode("utf-8"))
        with path.open("rb") as stream:
            digest.update(stream.read(1024 * 1024))
            stream.seek(max(0, st.st_size - 1024 * 1024))
            digest.update(stream.read(1024 * 1024))
        return digest.hexdigest()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def bridge_home():
    explicit = os.environ.get("SEEDBRIDGE_HOME")
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "SeedReflections" / "SeedBridge"
    return Path.home() / ".seedreflections" / "seedbridge"


def _atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    temporary.replace(path)


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_functions():
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    protect = crypt32.CryptProtectData
    protect.argtypes = [
        ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
    ]
    protect.restype = wintypes.BOOL
    unprotect = crypt32.CryptUnprotectData
    unprotect.argtypes = [
        ctypes.POINTER(_Blob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_Blob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob),
    ]
    unprotect.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return protect, unprotect, kernel32.LocalFree


def _windows_protect(raw):
    incoming = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    source = _Blob(len(raw), incoming)
    output = _Blob()
    protect, _, local_free = _dpapi_functions()
    if not protect(ctypes.byref(source), "SeedBridge", None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return bytes(ctypes.string_at(output.pbData, output.cbData))
    finally:
        local_free(output.pbData)


def _windows_unprotect(raw):
    incoming = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    source = _Blob(len(raw), incoming)
    output = _Blob()
    _, unprotect, local_free = _dpapi_functions()
    if not unprotect(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return bytes(ctypes.string_at(output.pbData, output.cbData))
    finally:
        local_free(output.pbData)


def protect_token(token):
    raw = token.encode("utf-8")
    return "dpapi:" + base64.b64encode(_windows_protect(raw)).decode() if os.name == "nt" else "file:" + base64.b64encode(raw).decode()


def unprotect_token(value):
    scheme, encoded = value.split(":", 1)
    raw = base64.b64decode(encoded)
    if scheme == "dpapi":
        return _windows_unprotect(raw).decode("utf-8")
    if scheme == "file":
        return raw.decode("utf-8")
    raise ValueError("Unknown SeedBridge token protection scheme")


def _config_path():
    return bridge_home() / "config.json"


def _state_path():
    return bridge_home() / "state.db"


def load_config(required=True):
    path = _config_path()
    if not path.exists():
        if required:
            raise RuntimeError("SeedBridge is not paired. Run: seedbridge pair --server URL --token TOKEN")
        return {"sources": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("sources", [])
    return data


def _request(server, path, token, payload=None):
    url = server.rstrip("/") + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b"{}"
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "User-Agent": "SeedBridge/" + VERSION},
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8"))
        except Exception:
            detail = {"error": str(exc)}
        return exc.code, detail


def _validate_server_url(server):
    parsed = urllib.parse.urlparse(str(server or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("SeedBridge server must be an http(s) URL")
    if parsed.scheme != "https" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("Remote SeedBridge pairing requires HTTPS")
    return str(server).strip().rstrip("/")


def _save_protected_token(config, token):
    try:
        protected = protect_token(token)
        token_settings = {"token": protected, "token_storage": "windows_dpapi" if os.name == "nt" else "restricted_file"}
    except OSError:
        token_settings = {"token_env": "SEEDBRIDGE_TOKEN", "token_storage": "environment_required"}
    config.pop("token", None)
    config.pop("token_env", None)
    config.update(token_settings)
    return token_settings


def _load_saved_token(config):
    if config.get("token"):
        return unprotect_token(config["token"])
    token = os.environ.get(config.get("token_env") or "SEEDBRIDGE_TOKEN")
    if not token:
        raise RuntimeError("Set SEEDBRIDGE_TOKEN for this paired bridge; protected OS token storage was unavailable")
    return token


def _installation_id_path():
    return _config_path().parent / "installation_id"


def _load_or_create_installation_id():
    """Return a persistent random ID unique to this local SeedBridge installation."""
    path = _installation_id_path()
    try:
        if path.is_file():
            existing = path.read_text(encoding="utf-8").strip()
            if existing.startswith("sbinst_") and 16 <= len(existing) <= 80:
                return existing
    except OSError:
        pass
    # Also check legacy config.json if it already recorded an installation_id
    try:
        cfg = load_config(False)
        existing = str(cfg.get("installation_id") or "").strip()
        if existing.startswith("sbinst_") and 16 <= len(existing) <= 80:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(existing, encoding="utf-8")
            return existing
    except Exception:
        pass
    new_id = "sbinst_" + secrets.token_hex(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_id, encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return new_id


def claim_pair_code(server, code, name=None):
    """Exchange a short-lived single-use srpair_ code for a revocable device token (never shown to users)."""
    new_server = _validate_server_url(server)
    clean_code = str(code or "").strip()
    if not clean_code.startswith("srpair_"):
        raise ValueError("A valid short-lived SeedBridge pairing code is required")
    device_name = (name or socket.gethostname() or "My Computer").strip()[:80]
    plat_os = f"{platform.system()} {platform.release()}".strip()[:40]
    installation_id = _load_or_create_installation_id()
    status_code, result = _request(
        new_server,
        "/api/v2/seedbridge/device/claim",
        "",
        {
            "code": clean_code,
            "name": device_name,
            "platform_os": plat_os,
            "installation_id": installation_id,
        },
    )
    if status_code not in {200, 201} or not result.get("token"):
        raise RuntimeError(result.get("detail") or result.get("error") or f"Pairing failed ({status_code})")

    current = load_config(False)
    previous_server = (current.get("server") or "").rstrip("/")
    previous_device = current.get("device_id")
    if (previous_server and previous_server != new_server) or (previous_device and previous_device != result.get("device_id")):
        try:
            _state_path().unlink(missing_ok=True)
        except OSError:
            pass
    token_settings = _save_protected_token(current, result["token"])
    current.update({
        "server": new_server,
        "auth_mode": "device",
        "device_id": result["device_id"],
        "device_name": device_name,
        "installation_id": installation_id,
        "paired_at": _now(),
    })
    _atomic_json(_config_path(), current)
    return {
        "status": "paired",
        "server": new_server,
        "device_id": result["device_id"],
        "device_name": device_name,
        "token_storage": token_settings["token_storage"],
    }


def _silent_python_exe():
    if os.name == "nt":
        py = Path(sys.executable)
        pyw = py.with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return sys.executable


def _app_dir():
    return bridge_home() / "app"


def _pid_path():
    return bridge_home() / "daemon.pid"


def _is_pid_running(pid):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        if os.name == "nt":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                exit_code = wintypes.DWORD()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _spawn_silent_daemon(script_path=None):
    pid_file = _pid_path()
    if pid_file.is_file():
        try:
            old_pid = int(pid_file.read_text(encoding="utf-8").strip())
            if _is_pid_running(old_pid):
                return {"started": False, "already_running": True, "pid": old_pid}
        except Exception:
            pass
    target_script = str(script_path or (_app_dir() / "seedbridge_client.py"))
    if not Path(target_script).is_file():
        target_script = str(Path(__file__).resolve())
    cmd = [_silent_python_exe(), target_script, "daemon"]
    kwargs = {"cwd": str(Path(target_script).parent), "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    return {"started": True, "already_running": False, "pid": proc.pid}


def _register_windows_protocol_and_startup(installed_script: Path):
    if os.name != "nt":
        return {"protocol_registered": False, "startup_registered": False}
    import winreg
    pyw = _silent_python_exe()
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\seedbridge") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:SeedBridge Companion Protocol")
        winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\seedbridge\shell\open\command") as k:
        winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{pyw}" "{installed_script}" handle-uri "%1"')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
        winreg.SetValueEx(k, "SeedBridgeCompanion", 0, winreg.REG_SZ, f'"{pyw}" "{installed_script}" daemon')
    return {"protocol_registered": True, "startup_registered": True}


def _report_device(server, token, *, state=None, discovered=None, progress=None, errors=None, sync_completed=False, rescan_completed=False):
    payload = {
        "state": state,
        "discovered": discovered,
        "progress": progress,
        "errors": errors,
        "sync_completed": bool(sync_completed),
        "rescan_completed": bool(rescan_completed),
    }
    return _request(server, "/api/v2/seedbridge/device/report", token, payload)


def _sync_authorized_providers_to_server(server, token, authorized_providers, discovered_entries, custom_folders=None):
    """Sync ONLY user-authorized platforms and enabled Knowledge Folders via /api/v2/seedbridge/device/import."""
    by_provider = {entry["provider"]: entry for entry in (discovered_entries or [])}
    all_errors = []
    total_delivered = 0
    total_duplicates_skipped = 0

    sync_targets = []
    for provider in (authorized_providers or []):
        entry = by_provider.get(provider)
        if not entry or not entry.get("paths"):
            continue
        for raw_root in entry["paths"]:
            sync_targets.append({"provider": provider, "raw_root": raw_root, "project_name": None, "dedup_content": False})
    for folder in (custom_folders or []):
        if not isinstance(folder, dict) or not folder.get("enabled") or not folder.get("id") or not folder.get("path"):
            continue
        sync_targets.append({
            "provider": f"folder:{folder['id']}",
            "raw_root": folder["path"],
            "project_name": folder.get("project_name") or folder.get("label") or None,
            "dedup_content": True,
        })

    with _state_db() as db:
        for target in sync_targets:
            provider = target["provider"]
            try:
                root = _safe_root(target["raw_root"])
            except Exception as exc:
                if len(all_errors) < 20:
                    all_errors.append({"provider": provider, "path": str(target["raw_root"]), "error": str(exc)})
                continue
            source_key = hashlib.sha256((provider + "\0" + str(root)).encode()).hexdigest()[:24]
            candidates = [
                p for p in candidate_conversation_files(root, provider)
                if eligible_file(p, provider) and p.stat().st_size <= _file_limit(p)
            ]
            synced_files = failed_files = delivered_here = dups_here = 0
            _report_device(
                server,
                token,
                state="syncing",
                progress={"provider": provider, "checked": 0, "total": len(candidates), "synced": 0, "delivered": 0, "duplicates_skipped": 0, "failed": 0},
            )
            for idx, path in enumerate(candidates, 1):
                relative = path.relative_to(root).as_posix()
                digest = _file_sha256(path)
                prior = db.execute("SELECT sha256 FROM files WHERE source_id=? AND path=?", (source_key, relative)).fetchone()
                if prior and prior[0] == digest:
                    continue
                if target["dedup_content"]:
                    dup_row = db.execute("SELECT first_path FROM content_hashes WHERE sha256=?", (digest,)).fetchone()
                    if dup_row:
                        db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?)", (source_key, relative, digest, _now()))
                        dups_here += 1
                        total_duplicates_skipped += 1
                        continue
                try:
                    batch = []
                    batch_bytes = 0
                    imported = 0

                    def flush_batch():
                        nonlocal batch, batch_bytes, imported
                        if not batch:
                            return
                        sc, res = _request(
                            server,
                            "/api/v2/seedbridge/device/import",
                            token,
                            {"provider": provider, "conversations": batch},
                        )
                        if sc == 401:
                            raise PermissionError("Device was disconnected")
                        if sc == 409:
                            raise InterruptedError("Sync paused in SeedReflections")
                        if sc not in {200, 201, 202}:
                            raise RuntimeError(res.get("detail") or res.get("error") or f"Delivery failed ({sc})")
                        imported += int(res.get("conversation_count") or len(batch))
                        batch = []
                        batch_bytes = 0

                    for record in iter_conversations_from_file(path, root, provider, project_name=target["project_name"]):
                        item_bytes = len(json.dumps(record, ensure_ascii=False).encode("utf-8"))
                        if batch and (len(batch) >= 50 or batch_bytes + item_bytes > 2 * 1024 * 1024):
                            flush_batch()
                        batch.append(record)
                        batch_bytes += item_bytes
                    flush_batch()
                    if not imported:
                        continue
                    if _file_sha256(path) != digest:
                        raise ValueError("Source changed during sync; will retry next cycle")
                    db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?)", (source_key, relative, digest, _now()))
                    if target["dedup_content"]:
                        db.execute("INSERT OR IGNORE INTO content_hashes VALUES(?,?,?)", (digest, relative, _now()))
                    synced_files += 1
                    delivered_here += imported
                    total_delivered += imported
                    if idx % 5 == 0 or idx == len(candidates):
                        sc_rep, pol = _report_device(
                            server,
                            token,
                            state="syncing",
                            progress={
                                "provider": provider,
                                "checked": idx,
                                "total": len(candidates),
                                "synced": synced_files,
                                "delivered": delivered_here,
                                "duplicates_skipped": dups_here,
                                "failed": failed_files,
                            },
                        )
                        if sc_rep == 401:
                            raise PermissionError("Device was disconnected")
                        if isinstance(pol, dict) and pol.get("paused"):
                            raise InterruptedError("Sync paused in SeedReflections")
                except (PermissionError, InterruptedError):
                    raise
                except Exception as exc:
                    failed_files += 1
                    if len(all_errors) < 20:
                        err_entry = {"provider": provider, "path": relative, "error": str(exc)}
                        if getattr(exc, "members", None):
                            err_entry["failed_members"] = list(exc.members)
                        all_errors.append(err_entry)
    return {"delivered": total_delivered, "duplicates_skipped": total_duplicates_skipped, "errors": all_errors}


def run_daemon(poll_interval=6, max_cycles=0):
    """Silent background SeedBridge daemon controlled entirely from the SeedReflections web UI."""
    pid_file = _pid_path()
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    last_scan_at = 0.0
    last_sync_at = 0.0
    last_handled_sync_req = 0
    last_handled_rescan_req = 0
    cached_discovered = []
    cached_custom_folders = []
    cycles = 0
    try:
        while True:
            config = load_config(False)
            if not config.get("server") or config.get("auth_mode") != "device":
                time.sleep(poll_interval)
                cycles += 1
                if max_cycles and cycles >= max_cycles:
                    break
                continue
            server = config["server"]
            token = _load_saved_token(config)
            now_mono = time.monotonic()

            if not cached_discovered or (now_mono - last_scan_at) >= 300:
                _report_device(server, token, state="scanning")
                report = scan(custom_folders=cached_custom_folders)
                cached_discovered = [p for p in report["platforms"] if p["detected"]]
                last_scan_at = now_mono
                sc, policy = _report_device(
                    server, token, state="ready", discovered=cached_discovered, rescan_completed=True
                )
            else:
                sc, policy = _report_device(server, token, state="idle")

            if sc == 401:
                config.pop("token", None)
                config.pop("device_id", None)
                _atomic_json(_config_path(), config)
                return {"status": "disconnected"}

            if sc == 200 and isinstance(policy, dict):
                policy_folders = list(policy.get("custom_folders") or [])
                folders_changed = json.dumps(policy_folders, sort_keys=True) != json.dumps(cached_custom_folders, sort_keys=True)
                if folders_changed:
                    cached_custom_folders = policy_folders
                rescan_req = int(policy.get("rescan_requested_at") or 0)
                if folders_changed or rescan_req > last_handled_rescan_req:
                    _report_device(server, token, state="scanning")
                    report = scan(custom_folders=cached_custom_folders)
                    cached_discovered = [p for p in report["platforms"] if p["detected"]]
                    last_scan_at = time.monotonic()
                    if rescan_req:
                        last_handled_rescan_req = rescan_req
                    sc, policy = _report_device(
                        server, token, state="ready", discovered=cached_discovered, rescan_completed=True
                    )

                paused = bool(policy.get("paused"))
                authorized = list(policy.get("authorized_providers") or [])
                enabled_folders = [f for f in cached_custom_folders if isinstance(f, dict) and f.get("enabled")]
                has_work = bool(authorized or enabled_folders)
                sync_req = int(policy.get("sync_requested_at") or 0)
                due_periodic = has_work and (time.monotonic() - last_sync_at) >= 60
                due_explicit = has_work and (sync_req > last_handled_sync_req or folders_changed)

                if not paused and (due_explicit or due_periodic):
                    try:
                        res = _sync_authorized_providers_to_server(
                            server, token, authorized, cached_discovered, custom_folders=enabled_folders
                        )
                        last_sync_at = time.monotonic()
                        if sync_req:
                            last_handled_sync_req = sync_req
                        _report_device(
                            server,
                            token,
                            state="idle",
                            progress={
                                "done": True,
                                "delivered": res["delivered"],
                                "duplicates_skipped": res.get("duplicates_skipped", 0),
                            },
                            errors=res["errors"],
                            sync_completed=True,
                        )
                    except PermissionError:
                        config.pop("token", None)
                        config.pop("device_id", None)
                        _atomic_json(_config_path(), config)
                        return {"status": "disconnected"}
                    except InterruptedError:
                        _report_device(server, token, state="paused")

            cycles += 1
            if max_cycles and cycles >= max_cycles:
                break
            time.sleep(max(2, int(poll_interval)))
    finally:
        try:
            if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink(missing_ok=True)
        except OSError:
            pass
    return {"status": "stopped"}


def handle_protocol_uri(uri):
    """Handle seedbridge://pair?origin=...&code=srpair_... launched directly from SeedReflections."""
    parsed = urllib.parse.urlparse(str(uri or "").strip())
    if parsed.scheme.lower() != "seedbridge":
        raise ValueError("Unsupported protocol URI")
    qs = urllib.parse.parse_qs(parsed.query)
    action = (parsed.netloc or parsed.path.strip("/") or "pair").lower()
    if action == "pair":
        origin = (qs.get("origin") or [DEFAULT_SERVER])[0]
        code = (qs.get("code") or [""])[0]
        paired = claim_pair_code(origin, code)
        # Push initial discovery manifest immediately so the browser shows detected apps within ~2s
        cfg = load_config()
        tok = _load_saved_token(cfg)
        report = scan()
        found = [p for p in report["platforms"] if p["detected"]]
        _report_device(cfg["server"], tok, state="ready", discovered=found, rescan_completed=True)
        daemon = _spawn_silent_daemon()
        return {"paired": paired, "discovered_count": len(found), "daemon": daemon}
    daemon = _spawn_silent_daemon()
    return {"action": action, "daemon": daemon}


def install_companion(server=None):
    """Install SeedBridge into AppData, register seedbridge:// protocol, claim bootstrap code if present, and start silent daemon."""
    src_dir = Path(__file__).resolve().parent
    app_dir = _app_dir()
    app_dir.mkdir(parents=True, exist_ok=True)
    installed_client = app_dir / "seedbridge_client.py"
    shutil.copy2(Path(__file__).resolve(), installed_client)
    src_formats = src_dir / "source_formats.py"
    if not src_formats.is_file():
        src_formats = src_dir / "cli" / "cli_anything" / "seedreflections" / "core" / "source_formats.py"
    if src_formats.is_file():
        shutil.copy2(src_formats, app_dir / "source_formats.py")

    reg = _register_windows_protocol_and_startup(installed_client)

    paired = None
    bootstrap_path = src_dir / "pair_bootstrap.json"
    if bootstrap_path.is_file():
        try:
            boot = json.loads(bootstrap_path.read_text(encoding="utf-8"))
            if boot.get("code"):
                paired = claim_pair_code(boot.get("server") or server or DEFAULT_SERVER, boot["code"])
        finally:
            try:
                bootstrap_path.unlink(missing_ok=True)
            except OSError:
                pass

    discovered_count = 0
    if paired:
        cfg = load_config()
        tok = _load_saved_token(cfg)
        report = scan()
        found = [p for p in report["platforms"] if p["detected"]]
        discovered_count = len(found)
        _report_device(cfg["server"], tok, state="ready", discovered=found, rescan_completed=True)

    daemon = _spawn_silent_daemon(installed_client)
    return {
        "installed": True,
        "app_dir": str(app_dir),
        "registration": reg,
        "paired": bool(paired),
        "discovered_count": discovered_count,
        "daemon": daemon,
    }


def pair(server, token):
    parsed = urllib.parse.urlparse(server)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("SeedBridge server must be an http(s) URL")
    if parsed.scheme != "https" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("Remote SeedBridge pairing requires HTTPS")
    if not str(token).startswith("sr_live_"):
        raise ValueError("A scoped Seed Reflections connection token is required")
    status, result = _request(server, "/api/v2/integrations/ping", token)
    if status != 200:
        raise RuntimeError(result.get("error") or "SeedBridge pairing validation failed")
    current = load_config(False)
    previous_server = (current.get("server") or "").rstrip("/")
    new_server = server.rstrip("/")
    if previous_server and previous_server != new_server:
        try:
            _state_path().unlink(missing_ok=True)
        except OSError:
            pass
    try:
        protected = protect_token(token)
        token_settings = {"token": protected, "token_storage": "windows_dpapi" if os.name == "nt" else "restricted_file"}
    except OSError:
        token_settings = {"token_env": "SEEDBRIDGE_TOKEN", "token_storage": "environment_required"}
    current.pop("token", None)
    current.pop("token_env", None)
    current.update({"server": new_server, "paired_at": _now(), "integration": result, **token_settings})
    _atomic_json(_config_path(), current)
    return {
        "status": "paired",
        "server": current["server"],
        "integration": result,
        "token_storage": current["token_storage"],
        "environment_required": current["token_storage"] == "environment_required",
    }


def discover():
    results = []
    for provider, definition in _providers().items():
        if provider == "folder":
            continue
        paths = []
        for candidate in definition["paths"]:
            try:
                if candidate.is_dir():
                    resolved = str(candidate.resolve())
                    if resolved not in paths:
                        paths.append(resolved)
            except OSError:
                pass
        results.append({"provider": provider, "name": definition["name"], "detected": bool(paths), "paths": paths})
    return results


def scan(max_files_per_source=5000, custom_folders=None):
    """Discover all known local AI platforms plus any user-added Knowledge Folders with exact readable counts."""
    discovered = discover()
    entries = []
    for item in discovered:
        provider = item["provider"]
        total_files = 0
        total_conversations = 0
        total_messages = 0
        active_paths = []
        for raw_path in item["paths"]:
            root = Path(raw_path)
            try:
                files = candidate_conversation_files(root, provider, max_files=max_files_per_source)
            except OSError:
                files = []
            path_convs = 0
            path_files = 0
            for fpath in files:
                try:
                    if fpath.stat().st_size > _file_limit(fpath):
                        continue
                    c_count = 0
                    m_count = 0
                    for conv in iter_conversations_from_file(fpath, root, provider):
                        c_count += 1
                        m_count += conversation_message_count(conv) or 0
                    if c_count > 0:
                        path_files += 1
                        path_convs += c_count
                        total_messages += m_count
                except Exception:
                    continue
            if path_files > 0:
                total_files += path_files
                total_conversations += path_convs
                active_paths.append(raw_path)
        entries.append({
            "provider": provider,
            "name": item["name"],
            "detected": bool(active_paths),
            "paths": active_paths,
            "file_count": total_files,
            "conversation_count": total_conversations,
            "message_count": total_messages,
        })
    for folder in (custom_folders or []):
        if not isinstance(folder, dict) or not folder.get("id") or not folder.get("path"):
            continue
        raw_path = str(folder["path"])
        try:
            root = _safe_root(raw_path)
            summary = summarize_knowledge_folder(root, max_files=max_files_per_source)
            entries.append({
                "provider": f"folder:{folder['id']}",
                "folder_id": folder["id"],
                "kind": "knowledge_folder",
                "name": folder.get("label") or root.name,
                "project_name": folder.get("project_name") or "",
                "detected": True,
                "exists": True,
                "paths": [str(root)],
                "file_count": summary["file_count"],
                "unique_file_count": summary["unique_file_count"],
                "duplicate_file_count": summary["duplicate_file_count"],
                "file_types": summary["file_types"],
                "subprojects": summary["subprojects"],
                "conversation_count": summary["unique_file_count"],
                "message_count": summary["unique_file_count"],
            })
        except Exception as exc:
            entries.append({
                "provider": f"folder:{folder['id']}",
                "folder_id": folder["id"],
                "kind": "knowledge_folder",
                "name": folder.get("label") or Path(raw_path).name or raw_path,
                "project_name": folder.get("project_name") or "",
                "detected": True,
                "exists": False,
                "error": str(exc),
                "paths": [raw_path],
                "file_count": 0,
                "unique_file_count": 0,
                "duplicate_file_count": 0,
                "file_types": {},
                "subprojects": [],
                "conversation_count": 0,
                "message_count": 0,
            })
    return {
        "scanned_at": _now(),
        "detected_count": sum(1 for e in entries if e["detected"]),
        "total_conversations": sum(e["conversation_count"] for e in entries),
        "platforms": entries,
    }


def _safe_root(value):
    root = Path(value).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("The selected source folder does not exist")
    if root == Path(root.anchor) or root == Path.home().resolve():
        raise ValueError("Choose a specific AI application data folder, not an entire drive or home folder")
    return root


def preview(provider, path):
    if provider not in _providers():
        raise ValueError("Unsupported SeedBridge provider")
    root = _safe_root(path)
    items = []
    for source in candidate_conversation_files(root, provider):
        if not eligible_file(source, provider):
            continue
        stat = source.stat()
        if stat.st_size > _file_limit(source):
            continue
        count = messages = 0
        try:
            for conversation in iter_conversations_from_file(source, root, provider):
                count += 1
                messages += conversation_message_count(conversation) or 0
        except Exception:
            continue
        if not count:
            continue
        items.append({
            "path": source.relative_to(root).as_posix(),
            "bytes": stat.st_size,
            "sha256": _file_sha256(source),
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
            "conversation_count": count,
            "message_count": messages,
        })
    return {"provider": provider, "root_path": str(root), "eligible": items, "count": len(items)}


def connect(provider, path, authorize=False):
    result = preview(provider, path)
    if not authorize:
        return {**result, "connected": False, "authorization_required": True}
    config = load_config()
    source = {
        "id": hashlib.sha256((provider + "\0" + result["root_path"]).encode()).hexdigest()[:24],
        "provider": provider,
        "root_path": result["root_path"],
        "authorized_at": _now(),
        "read_only": True,
    }
    config["sources"] = [item for item in config["sources"] if item["id"] != source["id"]] + [source]
    _atomic_json(_config_path(), config)
    return {**result, "connected": True, "source": source}


def connect_all(providers=None, authorize=False):
    """Auto-connect all detected local AI platforms (or a chosen subset) without manual path entry."""
    report = scan()
    allowed = {p.strip().lower() for p in providers} if providers else None
    targets = [
        entry for entry in report["platforms"]
        if entry["detected"] and (allowed is None or entry["provider"] in allowed)
    ]
    if not authorize:
        return {
            "connected": False,
            "authorization_required": True,
            "targets": targets,
            "total_conversations": sum(t["conversation_count"] for t in targets),
        }
    connected = []
    for entry in targets:
        for folder in entry["paths"]:
            connected.append(connect(entry["provider"], folder, authorize=True))
    return {
        "connected": True,
        "connected_count": len(connected),
        "sources": [c["source"] for c in connected],
    }


@contextmanager
def _state_db():
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS files(source_id TEXT,path TEXT,sha256 TEXT,synced_at TEXT,PRIMARY KEY(source_id,path))")
    db.execute("CREATE TABLE IF NOT EXISTS content_hashes(sha256 TEXT PRIMARY KEY,first_path TEXT,synced_at TEXT)")
    try:
        yield db
        db.commit()
    finally:
        db.close()


def _upload_work_package_attachment(server, token, *, conversation_source_id, platform, filename, content_bytes, direction="uploaded", kind="", provider_file_id="", message_ordinal=-1, source_origin="seedbridge"):
    if not content_bytes or len(content_bytes) > 25 * 1024 * 1024:
        return False
    status, _ = _request(
        server,
        "/api/v2/integrations/import-attachment",
        token,
        {
            "conversation_source_id": str(conversation_source_id or ""),
            "platform": str(platform or ""),
            "filename": str(filename or "attachment.bin"),
            "direction": direction,
            "kind": kind,
            "provider_file_id": str(provider_file_id or ""),
            "message_ordinal": int(message_ordinal),
            "content_base64": base64.b64encode(content_bytes).decode("ascii"),
            "source_origin": source_origin,
        },
    )
    return status in {200, 201, 202}


def _collect_local_attachments_for_record(record, source_path, provider):
    """Find real sibling bytes on disk for Antigravity brain sessions or unzipped ChatGPT export folders."""
    out = []
    if not isinstance(record, dict):
        return out
    src_id = str(record.get("id") or record.get("uuid") or record.get("conversation_id") or "")
    if not src_id:
        return out
    p = Path(source_path)
    # 1) Antigravity brain session: <brain>/<session-uuid>/.system_generated/logs/transcript.jsonl
    if provider == "antigravity" and p.name == "transcript.jsonl" and p.parent.name == "logs" and p.parent.parent.name == ".system_generated":
        session_dir = p.parent.parent.parent
        uploaded_dir = session_dir / ".user_uploaded"
        if uploaded_dir.is_dir():
            for fp in sorted(uploaded_dir.iterdir()):
                if fp.is_file() and not fp.name.startswith(".") and fp.stat().st_size <= 25 * 1024 * 1024:
                    out.append({
                        "conversation_source_id": src_id,
                        "platform": "antigravity",
                        "filename": fp.name,
                        "path": fp,
                        "direction": "uploaded",
                        "kind": "file",
                        "provider_file_id": f"antigravity-upload:{session_dir.name}:{fp.name}",
                    })
        for fp in sorted(session_dir.iterdir()):
            if not fp.is_file() or fp.name.startswith(".") or fp.name.endswith(".metadata.json") or ".resolved" in fp.name:
                continue
            if fp.suffix.lower() in {".md", ".json", ".png", ".jpg", ".jpeg", ".webp", ".html", ".svg", ".pdf", ".docx", ".csv", ".txt", ".py"} and fp.stat().st_size <= 25 * 1024 * 1024:
                out.append({
                    "conversation_source_id": src_id,
                    "platform": "antigravity",
                    "filename": fp.name,
                    "path": fp,
                    "direction": "generated",
                    "kind": "artifact",
                    "provider_file_id": f"antigravity-artifact:{session_dir.name}:{fp.name}",
                })
        return out
    # 2) ChatGPT unzipped export folder: sibling file-<id>.dat files alongside conversations-*.json
    if isinstance(record.get("mapping"), dict) and p.is_file() and p.suffix.lower() == ".json":
        parent_dir = p.parent
        asset_names = {}
        map_file = parent_dir / "conversation_asset_file_names.json"
        if map_file.is_file():
            try:
                asset_names = json.loads(map_file.read_text(encoding="utf-8-sig", errors="replace"))
            except Exception:
                asset_names = {}
        seen_fids = set()
        for node in (record.get("mapping") or {}).values():
            msg = node.get("message") if isinstance(node, dict) else None
            if not isinstance(msg, dict):
                continue
            role = str((msg.get("author") or {}).get("role") or "user").lower()
            direction = "generated" if role in {"assistant", "tool"} else "uploaded"
            for att in (msg.get("metadata") or {}).get("attachments") or []:
                if not isinstance(att, dict) or not att.get("id"):
                    continue
                fid = str(att["id"]).strip()
                if not fid or fid in seen_fids:
                    continue
                seen_fids.add(fid)
                dat_path = parent_dir / f"{fid}.dat"
                if dat_path.is_file() and dat_path.stat().st_size <= 25 * 1024 * 1024:
                    fname = str(att.get("name") or asset_names.get(f"{fid}.dat") or fid)
                    out.append({
                        "conversation_source_id": src_id,
                        "platform": "chatgpt",
                        "filename": fname,
                        "path": dat_path,
                        "direction": direction,
                        "kind": "file",
                        "provider_file_id": fid,
                    })
            for pt in (msg.get("content") or {}).get("parts") or []:
                if isinstance(pt, dict) and pt.get("asset_pointer"):
                    fid = str(pt["asset_pointer"]).split("://", 1)[-1].strip()
                    if not fid or fid in seen_fids:
                        continue
                    seen_fids.add(fid)
                    dat_path = parent_dir / f"{fid}.dat"
                    if dat_path.is_file() and dat_path.stat().st_size <= 25 * 1024 * 1024:
                        fname = str(asset_names.get(f"{fid}.dat") or fid)
                        out.append({
                            "conversation_source_id": src_id,
                            "platform": "chatgpt",
                            "filename": fname,
                            "path": dat_path,
                            "direction": direction,
                            "kind": "image" if "image" in str(pt.get("content_type") or "") else "file",
                            "provider_file_id": fid,
                        })
    return out


def sync(source_id=None, progress=False):
    config = load_config()
    if config.get("token"):
        token = unprotect_token(config["token"])
    else:
        token = os.environ.get(config.get("token_env") or "SEEDBRIDGE_TOKEN")
        if not token:
            raise RuntimeError("Set SEEDBRIDGE_TOKEN for this paired bridge; protected OS token storage was unavailable")
    outcomes = []
    sources = [item for item in config["sources"] if source_id in {None, item["id"]}]
    if source_id and not sources:
        raise KeyError("Authorized SeedBridge source not found")
    with _state_db() as db:
        for source in sources:
            root = _safe_root(source["root_path"])
            changed = unchanged = failed = conversations_delivered = 0
            errors = []
            candidates = [
                p for p in candidate_conversation_files(root, source["provider"])
                if eligible_file(p, source["provider"]) and p.stat().st_size <= _file_limit(p)
            ]
            if progress:
                print(f"  [{source['provider']}] checking {len(candidates)} file(s)...", flush=True)
            for idx, path in enumerate(candidates, 1):
                relative = path.relative_to(root).as_posix()
                digest = _file_sha256(path)
                prior = db.execute("SELECT sha256 FROM files WHERE source_id=? AND path=?", (source["id"], relative)).fetchone()
                if prior and prior[0] == digest:
                    unchanged += 1
                    continue
                try:
                    batch = []
                    batch_bytes = 0
                    imported = 0

                    def flush_batch():
                        nonlocal batch, batch_bytes, imported
                        if not batch:
                            return
                        status, result = _request(config["server"], "/api/v2/integrations/import", token, {"conversations": batch})
                        if status not in {200, 201, 202}:
                            raise RuntimeError(result.get("error") or f"Delivery failed ({status})")
                        imported += int(result.get("conversation_count") or len(batch))
                        for rec in batch:
                            for att in _collect_local_attachments_for_record(rec, path, source["provider"]):
                                try:
                                    _upload_work_package_attachment(
                                        config["server"],
                                        token,
                                        conversation_source_id=att["conversation_source_id"],
                                        platform=att["platform"],
                                        filename=att["filename"],
                                        content_bytes=att["path"].read_bytes(),
                                        direction=att["direction"],
                                        kind=att["kind"],
                                        provider_file_id=att["provider_file_id"],
                                        source_origin="seedbridge",
                                    )
                                except Exception:
                                    pass
                        batch = []
                        batch_bytes = 0

                    for record in iter_conversations_from_file(path, root, source["provider"]):
                        item_bytes = len(json.dumps(record, ensure_ascii=False).encode("utf-8"))
                        if batch and (len(batch) >= 50 or batch_bytes + item_bytes > 2 * 1024 * 1024):
                            flush_batch()
                        batch.append(record)
                        batch_bytes += item_bytes
                    flush_batch()
                    if not imported:
                        continue
                    if _file_sha256(path) != digest:
                        raise ValueError("Source changed during sync; retry after it settles")
                    db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?)", (source["id"], relative, digest, _now()))
                    changed += 1
                    conversations_delivered += imported
                    if progress and (changed % 10 == 0 or idx == len(candidates)):
                        print(f"    -> {idx}/{len(candidates)} checked ({changed} synced, {conversations_delivered} conversations)", flush=True)
                except Exception as exc:
                    failed += 1
                    if len(errors) < 20:
                        err_entry = {"path": relative, "error": str(exc)}
                        if getattr(exc, "members", None):
                            err_entry["failed_members"] = list(exc.members)
                        errors.append(err_entry)
                    if progress and failed <= 3:
                        print(f"    ! skipped {relative}: {exc}", flush=True)
            if progress:
                print(f"  [{source['provider']}] done: {changed} synced ({conversations_delivered} conversations), {unchanged} unchanged, {failed} failed.", flush=True)
            outcomes.append({
                "source_id": source["id"],
                "provider": source["provider"],
                "files_synced": changed,
                "conversations_delivered": conversations_delivered,
                "files_unchanged": unchanged,
                "files_failed": failed,
                "errors": errors,
            })
    return {
        "status": "complete" if all(not item["files_failed"] for item in outcomes) else "attention",
        "sources": outcomes,
        "synced_at": _now(),
    }


def watch(interval=60, source_id=None):
    """Continuously watch authorized AI folders and incrementally sync new/updated chats."""
    interval = max(10, int(interval))
    print(f"SeedBridge auto-sync active (checking every {interval}s). Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            result = sync(source_id=source_id)
            delivered = sum(s.get("conversations_delivered", 0) for s in result["sources"])
            changed = sum(s.get("files_synced", 0) for s in result["sources"])
            if changed:
                print(f"[{result['synced_at']}] Synced {changed} updated file(s) ({delivered} conversation(s)).", flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nSeedBridge auto-sync stopped.", flush=True)
        return {"status": "stopped", "stopped_at": _now()}


def _verify_saved_connection():
    """Return (ok, reason) by pinging the saved server with the saved token."""
    try:
        config = load_config()
        if config.get("token"):
            tok = unprotect_token(config["token"])
        else:
            tok = os.environ.get(config.get("token_env") or "SEEDBRIDGE_TOKEN") or ""
        if not tok:
            return False, "No saved token found"
        code, res = _request(config["server"], "/api/v2/integrations/ping", tok)
        if code == 200:
            return True, ""
        return False, res.get("error") or f"Server returned HTTP {code}"
    except Exception as exc:
        return False, str(exc)


def run_auto_wizard(server=None, token=None, select_all=False, start_watch=False, interval=60):
    """Interactive zero-path-pasting wizard: pair -> auto-scan PC -> pick or Load All -> sync -> optional watch."""
    print("\n=== SeedBridge v2.0 · Automatic AI Conversation Discovery ===\n", flush=True)
    st = status()
    desired_server = (server or "").strip().rstrip("/")
    saved_server = (st.get("server") or "").strip().rstrip("/")
    needs_pair = not st["paired"]

    if not needs_pair and desired_server and saved_server != desired_server:
        print(f"Previously paired to: {saved_server}")
        print(f"Requested server:     {desired_server}")
        ans = input(f"Switch SeedBridge to {desired_server}? [Y/n]: ").strip().lower()
        if ans in {"", "y", "yes"}:
            needs_pair = True
        else:
            desired_server = saved_server

    if not needs_pair and not token:
        ok, reason = _verify_saved_connection()
        if not ok:
            print(f"Saved connection to {saved_server} failed ({reason}). Let's re-pair.")
            needs_pair = True

    if token:
        target_server = desired_server or saved_server or DEFAULT_SERVER
        print(f"Pairing with {target_server} ...", flush=True)
        pair(target_server, token.strip())
        print("Paired successfully.\n", flush=True)
    elif needs_pair:
        default_srv = desired_server or DEFAULT_SERVER
        if desired_server:
            target_server = desired_server
            print(f"Target server: {target_server}", flush=True)
        else:
            entered_srv = input(f"SeedReflections address [{default_srv}]: ").strip()
            target_server = default_srv if (not entered_srv or entered_srv.lower() in {"y", "yes"}) else entered_srv
        entered_token = input("Paste your SeedBridge token (sr_live_...): ").strip()
        if not entered_token:
            raise RuntimeError("A SeedBridge token is required. Create one in SeedReflections -> Sources & SeedBridge.")
        pair(target_server, entered_token)
        print(f"Paired with {target_server}.\n", flush=True)
    else:
        print(f"Connected to {saved_server} (verified ✓)\n", flush=True)

    print("Scanning known AI folders on this computer (read-only)...", flush=True)
    report = scan()
    found = [p for p in report["platforms"] if p["detected"]]
    if not found:
        print("\nNo supported local AI conversations were found on this computer.")
        print("Tip: For live web chats (ChatGPT, Claude, Gemini), use SeedReflections Capture (Browser Clipper).")
        return {"status": "none_found", "scan": report}

    print(f"\nFound {report['total_conversations']:,} conversation(s) across {len(found)} platform(s):\n", flush=True)
    for idx, entry in enumerate(found, 1):
        opt_note = "  [opt-in: personal Downloads folder]" if entry["provider"] == "exports" else ""
        print(f"  [{idx}] {entry['name']:<24} {entry['conversation_count']:>5,} conversation(s)  ({entry['file_count']} file(s)){opt_note}")
        for p in entry["paths"]:
            print(f"      {p}")

    chosen = []
    if select_all:
        chosen = [e for e in found if e["provider"] != "exports"]
    else:
        choice = input("\nEnter platform numbers to authorize (e.g. 1,2), [A]ll (including Downloads), or [Q]uit: ").strip()
        if not choice or choice.lower().startswith("q"):
            print("Cancelled — nothing was authorized.")
            return {"status": "cancelled"}
        if choice.lower().startswith("a"):
            chosen = found
        else:
            for part in choice.replace(" ", ",").split(","):
                if part.isdigit():
                    num = int(part)
                    if 1 <= num <= len(found) and found[num - 1] not in chosen:
                        chosen.append(found[num - 1])
            if not chosen:
                print("No valid selection made — nothing was authorized.")
                return {"status": "cancelled"}

    print(f"\nAuthorizing {len(chosen)} platform(s) (read-only) and syncing to SeedReflections...\n", flush=True)
    connected = connect_all([c["provider"] for c in chosen], authorize=True)
    sync_result = sync(progress=True)
    total_files = sum(s["files_synced"] for s in sync_result["sources"])
    total_convs = sum(s["conversations_delivered"] for s in sync_result["sources"])
    total_unchanged = sum(s["files_unchanged"] for s in sync_result["sources"])
    total_failed = sum(s["files_failed"] for s in sync_result["sources"])
    print(f"\nDone! Synced {total_files} file(s) ({total_convs:,} conversations delivered, {total_unchanged} unchanged, {total_failed} failed).", flush=True)
    if total_failed:
        first_err = next((e["error"] for s in sync_result["sources"] for e in s.get("errors", [])), "Unknown error")
        print(f"First error: {first_err}", flush=True)

    should_watch = start_watch
    if not should_watch and not select_all:
        ans = input("Keep running in auto-sync watch mode for new conversations? [y/N]: ").strip().lower()
        should_watch = ans in {"y", "yes"}
    if should_watch:
        watch(interval=interval)
    return {"status": "complete", "connected": connected, "sync": sync_result}


def status():
    config = load_config(False)
    return {
        "name": "SeedBridge",
        "version": VERSION,
        "paired": bool(config.get("server") and (config.get("token") or config.get("token_env"))),
        "server": config.get("server"),
        "integration": config.get("integration"),
        "sources": config.get("sources", []),
        "home": str(bridge_home()),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="seedbridge", description="Read-only Seed Reflections desktop companion")
    commands = parser.add_subparsers(dest="command", required=True)
    pair_cmd = commands.add_parser("pair")
    pair_cmd.add_argument("--server", required=True)
    pair_cmd.add_argument("--token", required=True)
    commands.add_parser("discover")
    commands.add_parser("scan")
    commands.add_parser("status")
    preview_cmd = commands.add_parser("preview")
    preview_cmd.add_argument("--provider", required=True)
    preview_cmd.add_argument("--path", required=True)
    connect_cmd = commands.add_parser("connect")
    connect_cmd.add_argument("--provider", required=True)
    connect_cmd.add_argument("--path", required=True)
    connect_cmd.add_argument("--authorize", action="store_true")
    conn_all = commands.add_parser("connect-all")
    conn_all.add_argument("--providers", help="Comma-separated provider keys (default: all detected)")
    conn_all.add_argument("--authorize", action="store_true")
    sync_cmd = commands.add_parser("sync")
    sync_cmd.add_argument("--source-id")
    watch_cmd = commands.add_parser("watch")
    watch_cmd.add_argument("--interval", type=int, default=60)
    watch_cmd.add_argument("--source-id")
    auto_cmd = commands.add_parser("auto")
    auto_cmd.add_argument("--server", default=None)
    auto_cmd.add_argument("--token", default=None)
    auto_cmd.add_argument("--all", dest="select_all", action="store_true")
    auto_cmd.add_argument("--watch", dest="start_watch", action="store_true")
    auto_cmd.add_argument("--interval", type=int, default=60)
    install_cmd = commands.add_parser("install")
    install_cmd.add_argument("--server", default=None)
    uri_cmd = commands.add_parser("handle-uri")
    uri_cmd.add_argument("uri")
    daemon_cmd = commands.add_parser("daemon")
    daemon_cmd.add_argument("--interval", type=int, default=6)
    claim_cmd = commands.add_parser("claim")
    claim_cmd.add_argument("--server", required=True)
    claim_cmd.add_argument("--code", required=True)
    claim_cmd.add_argument("--name", default=None)
    args = parser.parse_args(argv)
    try:
        if args.command == "auto":
            run_auto_wizard(
                server=args.server,
                token=args.token,
                select_all=args.select_all,
                start_watch=args.start_watch,
                interval=args.interval,
            )
            return 0
        if args.command == "watch":
            watch(interval=args.interval, source_id=args.source_id)
            return 0
        if args.command == "daemon":
            run_daemon(poll_interval=args.interval)
            return 0
        if args.command == "install":
            print(json.dumps(install_companion(server=args.server), indent=2))
            return 0
        if args.command == "handle-uri":
            print(json.dumps(handle_protocol_uri(args.uri), indent=2))
            return 0
        if args.command == "claim":
            print(json.dumps(claim_pair_code(args.server, args.code, name=args.name), indent=2))
            return 0
        if args.command == "connect-all":
            provs = [p.strip() for p in args.providers.split(",") if p.strip()] if args.providers else None
            result = connect_all(provs, authorize=args.authorize)
        else:
            result = (
                pair(args.server, args.token) if args.command == "pair"
                else discover() if args.command == "discover"
                else scan() if args.command == "scan"
                else status() if args.command == "status"
                else preview(args.provider, args.path) if args.command == "preview"
                else connect(args.provider, args.path, args.authorize) if args.command == "connect"
                else sync(args.source_id)
            )
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
