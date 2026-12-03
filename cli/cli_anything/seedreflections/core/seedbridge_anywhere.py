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
from .source_formats import (
    conversation_message_count,
    eligible_file,
    iter_conversations_from_file,
    parse_jsonl_conversation as shared_parse_jsonl_conversation,
    provider_catalog as shared_provider_catalog,
)

VERSION = "2.0"
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_SESSION_FILE_BYTES = 250 * 1024 * 1024
MAX_CANDIDATE_FILES = 10_000
BATCH_CONVERSATIONS = 50
BATCH_BYTES = 2 * 1024 * 1024


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def provider_catalog() -> dict[str, dict[str, Any]]:
    """Return cross-platform discovery candidates for supported local AI apps."""
    return shared_provider_catalog()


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


def _candidate_files(root: Path, provider: str = "folder") -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or not eligible_file(path, provider):
            continue
        try:
            inside = root in path.resolve().parents
        except OSError:
            inside = False
        if not inside:
            continue
        files.append(path)
        if len(files) > MAX_CANDIDATE_FILES:
            raise ValueError("This folder has more than 10,000 conversation files; choose a narrower source folder")
    files.sort(key=lambda p: p.as_posix())
    return files


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _file_limit(path: Path) -> int:
    return MAX_FILE_BYTES if path.suffix.lower() == ".json" else MAX_SESSION_FILE_BYTES


def parse_jsonl_conversation(path: Path, root: Path, provider: str) -> dict[str, Any] | None:
    """Parse Codex, Claude Code, and generic JSONL session transcripts."""
    return shared_parse_jsonl_conversation(path, root, provider)


class _NonConversationFile(ValueError):
    """Raised when a JSON/JSONL file contains only metadata or zero chat messages."""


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
        if not definition["paths"]:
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
    unreadable_reasons: dict[str, str] = {}
    total_bytes = 0
    for path in _candidate_files(root, provider):
        relative = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
            total_bytes += stat.st_size
            if stat.st_size > _file_limit(path):
                unreadable.append(relative)
                unreadable_reasons[relative] = "File exceeds the configured size limit"
                continue
            conv_count = 0
            msg_count: int | None = 0
            title = path.stem
            for conversation in iter_conversations_from_file(path, root, provider):
                if conv_count == 0:
                    title = str(conversation.get("title") or path.stem)
                conv_count += 1
                counted = conversation_message_count(conversation)
                msg_count = None if counted is None or msg_count is None else msg_count + counted
            if not conv_count:
                unreadable.append(relative)
                unreadable_reasons[relative] = "No readable conversations found"
                continue
            items.append(
                {
                    "path": relative,
                    "title": title,
                    "conversation_count": conv_count,
                    "message_count": msg_count,
                    "bytes": stat.st_size,
                    "sha256": _file_sha256(path),
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                }
            )
        except Exception as exc:
            unreadable.append(relative)
            unreadable_reasons[relative] = str(exc)
    return {
        "provider": provider,
        "root_path": str(root),
        "items": items,
        "unreadable": unreadable,
        "unreadable_reasons": unreadable_reasons,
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
            for path in _candidate_files(root, source["provider"]):
                if path.stat().st_size > _file_limit(path):
                    skipped += 1
                    continue
                relative = path.relative_to(root).as_posix()
                digest = _file_sha256(path)
                prior = db.execute(
                    "SELECT sha256 FROM files WHERE source_id=? AND path=?",
                    (source["id"], relative),
                ).fetchone()
                if prior and prior[0] == digest:
                    unchanged += 1
                    continue
                if dry_run:
                    try:
                        if not sum(1 for _ in iter_conversations_from_file(path, root, source["provider"])):
                            raise _NonConversationFile("No readable conversation messages found")
                        if _file_sha256(path) != digest:
                            raise ValueError("Source changed during scan; retry after it settles")
                        pending += 1
                    except _NonConversationFile:
                        skipped += 1
                    except Exception as exc:
                        failed += 1
                        if len(errors) < 20:
                            errors.append({"path": relative, "error": str(exc)})
                    continue
                try:
                    batch: list[dict[str, Any]] = []
                    batch_bytes = 0
                    file_imported = 0
                    def send_batch() -> None:
                        nonlocal batch, batch_bytes, file_imported
                        if not batch:
                            return
                        status_code, result = _post_integration(
                            config["server"], "/api/v2/integrations/import", token,
                            {"conversations": batch}, client=client,
                        )
                        if status_code not in {200, 201, 202}:
                            raise RuntimeError(result.get("error") or result.get("detail") or f"Delivery failed (HTTP {status_code})")
                        file_imported += int(result.get("conversation_count") or len(batch))
                        batch, batch_bytes = [], 0

                    for conversation in iter_conversations_from_file(path, root, source["provider"]):
                        item_bytes = len(json.dumps(conversation, ensure_ascii=False).encode("utf-8"))
                        if batch and (len(batch) >= BATCH_CONVERSATIONS or batch_bytes + item_bytes > BATCH_BYTES):
                            send_batch()
                        batch.append(conversation)
                        batch_bytes += item_bytes
                    send_batch()
                    if not file_imported:
                        skipped += 1
                        continue
                    if _file_sha256(path) != digest:
                        raise ValueError("Source changed during sync; retry after it settles")
                    db.execute(
                        "INSERT OR REPLACE INTO files VALUES(?,?,?,?)",
                        (source["id"], relative, digest, _now()),
                    )
                    changed += 1
                    conversations_imported += file_imported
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
