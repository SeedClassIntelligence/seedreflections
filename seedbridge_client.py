"""SeedBridge v2.0 desktop companion for automated, user-consented hosted synchronization.

Pure Python 3 standard library when distributed standalone (zero pip install required).
Pairing validates a scoped delivery token; `scan` discovers known local AI apps and
export archives (Antigravity, Codex, Claude Code, Gemini CLI, OpenCode, Cursor, Jan,
and Downloads AI Exports) with exact counts; `auto` lets you pick platforms or Load All
in one step without ever pasting a folder path; `sync` / `watch` deliver only changed
conversation files incrementally via SHA-256 hashing.
"""
from __future__ import annotations

import argparse, base64, ctypes, hashlib, json, os, sqlite3, sys, time, urllib.error, urllib.parse, urllib.request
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
    )
except ImportError:
    from source_formats import (
        candidate_conversation_files,
        conversation_message_count,
        eligible_file,
        iter_conversations_from_file,
        provider_catalog,
    )

VERSION = "2.0"
DEFAULT_SERVER = "https://seedreflections.com"
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
MAX_SESSION_FILE_BYTES = 250 * 1024 * 1024
PROVIDERS = provider_catalog()


def _providers():
    return provider_catalog()


def _file_limit(path):
    return MAX_FILE_BYTES if path.suffix.lower() in {".json", ".zip"} else MAX_SESSION_FILE_BYTES


def _file_sha256(path):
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


def scan(max_files_per_source=1000):
    """Discover all known local AI platforms and count exact readable conversation files & chats."""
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
    try:
        yield db
        db.commit()
    finally:
        db.close()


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
                        errors.append({"path": relative, "error": str(exc)})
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
        print(f"  [{idx}] {entry['name']:<24} {entry['conversation_count']:>5,} conversation(s)  ({entry['file_count']} file(s))")
        for p in entry["paths"]:
            print(f"      {p}")

    chosen = []
    if select_all:
        chosen = found
    else:
        choice = input("\nLoad [A]ll, enter numbers (e.g. 1,3), or [Q]uit [A]: ").strip() or "A"
        if choice.lower().startswith("q"):
            print("Cancelled.")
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
                print("No valid selection made.")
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
