"""SeedBridge Anywhere — self-contained CLI-to-Cloud read-only sync engine.

Lets any user run `seedreflections seedbridge ...` on their own laptop (Windows,
macOS, or Linux) to pair with ANY SeedReflections server (local or hosted
https://seedreflections.com), explicitly authorize local AI history folders
(Codex, Claude Code, Claude Cowork, Cursor, or a custom folder), and
incrementally push or live-watch changed conversations without needing the
server repository installed locally.

Security & Consent Invariants:
- Never discovers and uploads silently. Every source requires explicit
  `--authorize` consent.
- Source folders are strictly read-only; source files are never mutated.
- Non-loopback remote servers strictly require HTTPS.
- Scoped `sr_live_` connection tokens are protected with Windows DPAPI on
  Windows, chmod 0600 on Unix, or fail-closed `SEEDBRIDGE_TOKEN` env fallback.
- Symlinks escaping the authorized folder root are never read.
- Incremental SHA-256 deduplication in local `state.db` ensures only new or
  changed files are transmitted.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import sqlite3
import sys
import time
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

VERSION = "2.0"
MAX_FILE_BYTES = 250 * 1024 * 1024
MAX_CANDIDATE_FILES = 10_000
ARCHIVE_SUFFIXES = {".json", ".jsonl"}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def provider_catalog() -> dict[str, dict[str, Any]]:
    """Return cross-platform discovery candidates for supported local AI apps."""
    home = Path.home()
    appdata = Path(os.environ["APPDATA"]) if os.environ.get("APPDATA") else None
    localappdata = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else None
    codex_home = Path(os.environ["CODEX_HOME"]) if os.environ.get("CODEX_HOME") else (home / ".codex")
    claude_cfg = Path(os.environ["CLAUDE_CONFIG_DIR"]) if os.environ.get("CLAUDE_CONFIG_DIR") else (home / ".claude")

    claude_cowork_paths: list[Path] = []
    if appdata:
        claude_cowork_paths.append(appdata / "Claude")
    if localappdata:
        claude_cowork_paths.append(localappdata / "AnthropicClaude")
    if sys.platform == "darwin":
        claude_cowork_paths.append(home / "Library" / "Application Support" / "Claude")
    else:
        claude_cowork_paths.append(home / ".config" / "Claude")

    cursor_paths: list[Path] = []
    if appdata:
        cursor_paths.append(appdata / "Cursor" / "User" / "workspaceStorage")
    if sys.platform == "darwin":
        cursor_paths.append(home / "Library" / "Application Support" / "Cursor" / "User" / "workspaceStorage")
    else:
        cursor_paths.append(home / ".config" / "Cursor" / "User" / "workspaceStorage")

    return {
        "codex": {
            "name": "Codex",
            "paths": [codex_home / "sessions"],
        },
        "claude_code": {
            "name": "Claude Code",
            "paths": [claude_cfg / "projects"],
        },
        "claude_cowork": {
            "name": "Claude Cowork",
            "paths": claude_cowork_paths,
        },
        "cursor": {
            "name": "Cursor",
            "paths": cursor_paths,
        },
        "folder": {
            "name": "AI or work folder",
            "paths": [],
        },
    }


def bridge_home() -> Path:
    explicit = os.environ.get("SEEDBRIDGE_HOME")
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "SeedReflections" / "SeedBridge"
    return Path.home() / ".seedreflections" / "seedbridge"


def _config_path() -> Path:
    return bridge_home() / "config.json"


def _state_path() -> Path:
    return bridge_home() / "state.db"


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


# ── OS Token Protection (Windows DPAPI / Unix 0600) ────────────────────────


if os.name == "nt":
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    def _dpapi_functions():
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        protect = crypt32.CryptProtectData
        protect.argtypes = [
            ctypes.POINTER(_Blob),
            wintypes.LPCWSTR,
            ctypes.POINTER(_Blob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_Blob),
        ]
        protect.restype = wintypes.BOOL
        unprotect = crypt32.CryptUnprotectData
        unprotect.argtypes = [
            ctypes.POINTER(_Blob),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_Blob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_Blob),
        ]
        unprotect.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        return protect, unprotect, kernel32.LocalFree

    def _windows_protect(raw: bytes) -> bytes:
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

    def _windows_unprotect(raw: bytes) -> bytes:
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
else:
    def _windows_protect(raw: bytes) -> bytes:
        raise OSError("Windows DPAPI is only available on Windows")

    def _windows_unprotect(raw: bytes) -> bytes:
        raise OSError("Windows DPAPI is only available on Windows")


def protect_token(token: str) -> str:
    raw = token.encode("utf-8")
    if os.name == "nt":
        return "dpapi:" + base64.b64encode(_windows_protect(raw)).decode("ascii")
    return "file:" + base64.b64encode(raw).decode("ascii")


def unprotect_token(value: str) -> str:
    scheme, encoded = value.split(":", 1)
    raw = base64.b64decode(encoded)
    if scheme == "dpapi":
        return _windows_unprotect(raw).decode("utf-8")
    if scheme == "file":
        return raw.decode("utf-8")
    raise ValueError("Unknown SeedBridge token protection scheme")


def load_config(required: bool = True) -> dict[str, Any]:
    path = _config_path()
    if not path.exists():
        if required:
            raise RuntimeError(
                "SeedBridge Anywhere is not paired. Pair with: "
                "`seedreflections seedbridge pair --server https://seedreflections.com --token sr_live_...`"
            )
        return {"sources": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("sources", [])
    return data


def _resolve_token(config: dict[str, Any]) -> str:
    if config.get("token"):
        return unprotect_token(str(config["token"]))
    env_name = str(config.get("token_env") or "SEEDBRIDGE_TOKEN")
    token = os.environ.get(env_name, "").strip()
    if not token:
        raise RuntimeError(
            f"Set {env_name} for this paired SeedBridge; protected OS token storage was unavailable."
        )
    return token


# ── Local Read-Only Discovery & Parsing ────────────────────────────────────


def _safe_root(value: str | Path) -> Path:
    root = Path(str(value)).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"The selected source folder does not exist: {root}")
    if root == Path(root.anchor) or root == Path.home().resolve():
        raise ValueError("Choose a specific AI application data folder, not an entire drive or home folder")
    return root


def _candidate_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in ARCHIVE_SUFFIXES:
            continue
        try:
            inside = root in path.resolve().parents
        except OSError:
            inside = False
        if not inside:
            continue
        files.append(path)
        if len(files) >= MAX_CANDIDATE_FILES:
            break
    files.sort(key=lambda p: p.as_posix())
    return files


def _extract_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [_extract_text(item.get("text") if isinstance(item, dict) else item) for item in value]
        return "\n".join(p for p in parts if p)
    if isinstance(value, dict):
        return _extract_text(value.get("content") or value.get("text") or "")
    return ""


def parse_jsonl_conversation(path: Path, root: Path, provider: str) -> dict[str, Any] | None:
    """Parse Codex, Claude Code, and generic JSONL session transcripts."""
    messages: list[dict[str, Any]] = []
    session_id: str | None = None
    title: str | None = None
    cwd: str | None = None
    with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
        for line_number, raw_line in enumerate(stream):
            line = raw_line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            session_id = session_id or record.get("sessionId") or record.get("session_id")
            cwd = cwd or record.get("cwd")
            payload = record.get("payload") if isinstance(record.get("payload"), dict) else None
            if payload and (payload.get("type") == "session_meta" or record.get("type") == "session_meta"):
                session_id = session_id or payload.get("id")
                cwd = cwd or payload.get("cwd")
            message = (
                record["message"]
                if isinstance(record.get("message"), dict)
                else (payload if payload and payload.get("type") == "message" else record)
            )
            role = message.get("role") or record.get("type") or "unknown"
            if role == "human":
                role = "user"
            if role not in {"user", "assistant", "system", "tool"}:
                continue
            content = _extract_text(message.get("content") or record.get("content"))
            if not content.strip():
                continue
            messages.append(
                {
                    "id": record.get("uuid") or record.get("id") or f"line-{line_number + 1}",
                    "parent_id": record.get("parentUuid") or record.get("parent_id"),
                    "role": role,
                    "content": content,
                    "created_at": record.get("timestamp") or record.get("created_at"),
                }
            )
            if not title and role == "user":
                title = " ".join(content.split())[:100]
    if not messages:
        return None
    relative = path.relative_to(root).as_posix()
    return {
        "id": str(session_id or f"{provider}:{relative}"),
        "title": title or path.stem,
        "source_platform": provider,
        "source_path": relative,
        "project_path": cwd,
        "messages": messages,
        "updated_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
    }


class _NonConversationFile(ValueError):
    """Raised when a JSON/JSONL file contains only metadata or zero chat messages."""


def _build_import_payload(path: Path, root: Path, provider: str) -> dict[str, Any]:
    if path.suffix.lower() == ".jsonl":
        conv = parse_jsonl_conversation(path, root, provider)
        if not conv:
            raise _NonConversationFile("No conversation messages found")
        return {"conversation": conv}
    data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    if isinstance(data, list):
        if not data:
            raise _NonConversationFile("Empty conversation list")
        return {"conversations": data}
    if isinstance(data, dict) and any(k in data for k in ("conversations", "conversation", "messages")):
        return data
    raise _NonConversationFile("JSON does not contain conversations, conversation, or messages")


@contextmanager
def _state_db():
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE IF NOT EXISTS files("
        "source_id TEXT, path TEXT, sha256 TEXT, synced_at TEXT, "
        "PRIMARY KEY(source_id, path))"
    )
    try:
        yield db
        db.commit()
    finally:
        db.close()


# ── HTTP Transport ─────────────────────────────────────────────────────────


def _post_integration(
    server: str,
    path: str,
    token: str,
    payload: dict[str, Any] | None = None,
    *,
    client: httpx.Client | None = None,
    timeout: float = 45.0,
) -> tuple[int, dict[str, Any]]:
    url = server.rstrip("/") + path
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": f"SeedBridge-Anywhere/{VERSION}",
    }
    body = payload if payload is not None else {}

    def _do(c: httpx.Client) -> tuple[int, dict[str, Any]]:
        resp = c.post(url, json=body, headers=headers, timeout=timeout)
        try:
            data = resp.json()
        except Exception:
            data = {"error": resp.text or f"HTTP {resp.status_code}"}
        if not isinstance(data, dict):
            data = {"data": data}
        return resp.status_code, data

    if client is not None:
        return _do(client)
    with httpx.Client() as owned:
        return _do(owned)


# ── Public Lifecycle Operations ────────────────────────────────────────────


def local_discover() -> list[dict[str, Any]]:
    """Discover local AI application history folders directly on this computer."""
    results: list[dict[str, Any]] = []
    for provider, definition in provider_catalog().items():
        if provider == "folder":
            continue
        paths: list[str] = []
        seen: set[str] = set()
        for candidate in definition["paths"]:
            try:
                if not candidate.is_absolute():
                    continue
                if candidate.is_dir():
                    resolved = str(candidate.resolve())
                    if resolved not in seen:
                        seen.add(resolved)
                        paths.append(resolved)
            except OSError:
                continue
        results.append(
            {
                "provider": provider,
                "name": definition["name"],
                "detected": bool(paths),
                "paths": paths,
            }
        )
    return results


def local_preview(provider: str, folder_path: str | Path) -> dict[str, Any]:
    """Read-only scan of eligible conversation files inside a local folder."""
    catalog = provider_catalog()
    if provider not in catalog:
        raise ValueError(f"Unsupported SeedBridge provider '{provider}'. Choose from: {', '.join(catalog)}")
    root = _safe_root(folder_path)
    items: list[dict[str, Any]] = []
    unreadable: list[str] = []
    total_bytes = 0
    for path in _candidate_files(root):
        relative = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
            total_bytes += stat.st_size
            if stat.st_size > MAX_FILE_BYTES:
                unreadable.append(relative)
                continue
            title = path.stem
            conv_count = 1
            msg_count: int | None = None
            if path.suffix.lower() == ".jsonl":
                conv = parse_jsonl_conversation(path, root, provider)
                if not conv:
                    unreadable.append(relative)
                    continue
                title = conv["title"]
                msg_count = len(conv["messages"])
            else:
                data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
                if isinstance(data, list):
                    conv_count = len(data)
                elif isinstance(data, dict) and any(k in data for k in ("conversations", "conversation", "messages")):
                    convs = data.get("conversations")
                    conv_count = len(convs) if isinstance(convs, list) else 1
                else:
                    unreadable.append(relative)
                    continue
                if conv_count <= 0:
                    unreadable.append(relative)
                    continue
            items.append(
                {
                    "path": relative,
                    "title": title,
                    "conversation_count": conv_count,
                    "message_count": msg_count,
                    "bytes": stat.st_size,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                }
            )
        except Exception:
            unreadable.append(relative)
    return {
        "provider": provider,
        "root_path": str(root),
        "items": items,
        "unreadable": unreadable,
        "count": len(items),
        "total_bytes": total_bytes,
    }


def pair(server: str, token: str, *, client: httpx.Client | None = None) -> dict[str, Any]:
    """Validate and pair this machine with a local or hosted SeedReflections server."""
    parsed = urllib.parse.urlparse(server.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("SeedBridge server must be an http(s) URL (e.g. https://seedreflections.com)")
    if parsed.scheme != "https" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Remote SeedBridge pairing requires HTTPS")
    clean_token = str(token or "").strip()
    if not clean_token.startswith("sr_live_"):
        raise ValueError("A scoped SeedReflections connection token (`sr_live_...`) is required")

    status_code, result = _post_integration(server, "/api/v2/integrations/ping", clean_token, client=client)
    if status_code != 200:
        raise RuntimeError(result.get("error") or result.get("detail") or f"SeedBridge pairing failed (HTTP {status_code})")

    current = load_config(required=False)
    try:
        protected = protect_token(clean_token)
        token_settings: dict[str, Any] = {
            "token": protected,
            "token_storage": "windows_dpapi" if os.name == "nt" else "restricted_file",
        }
    except OSError:
        token_settings = {
            "token_env": "SEEDBRIDGE_TOKEN",
            "token_storage": "environment_required",
        }
    current.pop("token", None)
    current.pop("token_env", None)
    current.update(
        {
            "server": server.strip().rstrip("/"),
            "paired_at": _now(),
            "integration": result,
            **token_settings,
        }
    )
    _atomic_json(_config_path(), current)
    return {
        "status": "paired",
        "server": current["server"],
        "integration": result,
        "token_storage": current["token_storage"],
        "environment_required": current["token_storage"] == "environment_required",
    }


def unpair() -> dict[str, Any]:
    """Remove local SeedBridge pairing credentials (keeps authorized source list cleared)."""
    cfg = _config_path()
    had = cfg.exists()
    if had:
        cfg.unlink()
    return {"status": "unpaired", "removed_config": had, "home": str(bridge_home())}


def authorize_source(provider: str, folder_path: str | Path, *, authorize: bool = False) -> dict[str, Any]:
    """Preview a local folder and, only with authorize=True, persist read-only sync consent."""
    preview = local_preview(provider, folder_path)
    if not authorize:
        return {**preview, "connected": False, "authorization_required": True}
    config = load_config(required=True)
    source = {
        "id": hashlib.sha256((provider + "\0" + preview["root_path"]).encode("utf-8")).hexdigest()[:24],
        "provider": provider,
        "root_path": preview["root_path"],
        "authorized_at": _now(),
        "read_only": True,
    }
    config["sources"] = [item for item in config["sources"] if item.get("id") != source["id"]] + [source]
    _atomic_json(_config_path(), config)
    return {**preview, "connected": True, "source": source}


def disconnect_source(source_id: str) -> dict[str, Any]:
    """Remove an authorized local source and clear its file hashes."""
    config = load_config(required=True)
    before = len(config["sources"])
    config["sources"] = [item for item in config["sources"] if item.get("id") != source_id]
    if len(config["sources"]) == before:
        raise KeyError(f"Authorized SeedBridge source not found: {source_id}")
    _atomic_json(_config_path(), config)
    with _state_db() as db:
        db.execute("DELETE FROM files WHERE source_id=?", (source_id,))
    return {"status": "disconnected", "source_id": source_id}


def bridge_status() -> dict[str, Any]:
    """Report pairing state, token protection, authorized sources, and synced file count."""
    config = load_config(required=False)
    synced_files = 0
    if _state_path().exists():
        with _state_db() as db:
            row = db.execute("SELECT COUNT(*) FROM files").fetchone()
            synced_files = int(row[0]) if row else 0
    return {
        "name": "SeedBridge Anywhere",
        "version": VERSION,
        "paired": bool(config.get("server") and (config.get("token") or config.get("token_env"))),
        "server": config.get("server"),
        "paired_at": config.get("paired_at"),
        "token_storage": config.get("token_storage"),
        "integration": config.get("integration"),
        "sources": config.get("sources", []),
        "synced_files_tracked": synced_files,
        "home": str(bridge_home()),
    }


def push(
    source_id: str | None = None,
    *,
    dry_run: bool = False,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Incrementally push new or changed authorized conversations to the paired server."""
    config = load_config(required=True)
    token = "" if dry_run else _resolve_token(config)
    sources = [item for item in config["sources"] if source_id in {None, item.get("id")}]
    if source_id and not sources:
        raise KeyError(f"Authorized SeedBridge source not found: {source_id}")

    outcomes: list[dict[str, Any]] = []
    total_synced = 0
    total_unchanged = 0
    total_skipped = 0
    total_failed = 0

    with _state_db() as db:
        for source in sources:
            root = _safe_root(source["root_path"])
            changed = unchanged = skipped = failed = pending = conversations_imported = 0
            errors: list[dict[str, str]] = []
            for path in _candidate_files(root):
                if path.stat().st_size > MAX_FILE_BYTES:
                    skipped += 1
                    continue
                relative = path.relative_to(root).as_posix()
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                prior = db.execute(
                    "SELECT sha256 FROM files WHERE source_id=? AND path=?",
                    (source["id"], relative),
                ).fetchone()
                if prior and prior[0] == digest:
                    unchanged += 1
                    continue
                if dry_run:
                    try:
                        _build_import_payload(path, root, source["provider"])
                        pending += 1
                    except _NonConversationFile:
                        skipped += 1
                    except Exception as exc:
                        failed += 1
                        if len(errors) < 20:
                            errors.append({"path": relative, "error": str(exc)})
                    continue
                try:
                    payload = _build_import_payload(path, root, source["provider"])
                except _NonConversationFile:
                    skipped += 1
                    continue
                except Exception as exc:
                    failed += 1
                    if len(errors) < 20:
                        errors.append({"path": relative, "error": str(exc)})
                    continue
                try:
                    status_code, result = _post_integration(
                        config["server"],
                        "/api/v2/integrations/import",
                        token,
                        payload,
                        client=client,
                    )
                    if status_code not in {200, 201, 202}:
                        raise RuntimeError(result.get("error") or result.get("detail") or f"Delivery failed (HTTP {status_code})")
                    db.execute(
                        "INSERT OR REPLACE INTO files VALUES(?,?,?,?)",
                        (source["id"], relative, digest, _now()),
                    )
                    changed += 1
                    conversations_imported += int(result.get("conversation_count") or 1)
                except Exception as exc:
                    failed += 1
                    if len(errors) < 20:
                        errors.append({"path": relative, "error": str(exc)})
            total_synced += changed
            total_unchanged += unchanged
            total_skipped += skipped
            total_failed += failed
            outcomes.append(
                {
                    "source_id": source["id"],
                    "provider": source["provider"],
                    "root_path": source["root_path"],
                    "files_synced": changed,
                    "files_pending": pending,
                    "files_unchanged": unchanged,
                    "files_skipped": skipped,
                    "files_failed": failed,
                    "conversations_imported": conversations_imported,
                    "errors": errors,
                }
            )

    return {
        "status": "dry_run" if dry_run else ("complete" if total_failed == 0 else "attention"),
        "server": config["server"],
        "dry_run": dry_run,
        "total_synced": total_synced,
        "total_unchanged": total_unchanged,
        "total_skipped": total_skipped,
        "total_failed": total_failed,
        "sources": outcomes,
        "synced_at": _now(),
    }


def watch(
    source_id: str | None = None,
    *,
    interval: float = 15.0,
    max_cycles: int | None = None,
    on_cycle: Callable[[int, dict[str, Any]], None] | None = None,
    client: httpx.Client | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Continuously poll authorized folders and incrementally push only changed files."""
    if interval < 0.1:
        raise ValueError("Watch interval must be at least 0.1 seconds")
    # Fail fast before entering loop if unpaired or source_id invalid.
    config = load_config(required=True)
    if source_id and not any(item.get("id") == source_id for item in config["sources"]):
        raise KeyError(f"Authorized SeedBridge source not found: {source_id}")

    cycles = 0
    total_synced = 0
    total_failed = 0
    last_result: dict[str, Any] | None = None
    stopped_by = "completed"

    try:
        while True:
            cycles += 1
            res = push(source_id=source_id, dry_run=False, client=client)
            last_result = res
            total_synced += int(res.get("total_synced") or 0)
            total_failed += int(res.get("total_failed") or 0)
            if on_cycle is not None:
                on_cycle(cycles, res)
            if max_cycles is not None and cycles >= max_cycles:
                break
            sleep_fn(interval)
    except KeyboardInterrupt:
        stopped_by = "interrupt"

    return {
        "status": "stopped",
        "stopped_by": stopped_by,
        "server": config.get("server"),
        "cycles": cycles,
        "total_synced": total_synced,
        "total_failed": total_failed,
        "last_cycle": last_result,
    }
