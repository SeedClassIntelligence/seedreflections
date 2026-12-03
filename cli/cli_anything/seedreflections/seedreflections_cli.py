"""Main Click CLI and interactive REPL for cli-anything-seedreflections."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
import httpx

from cli_anything.seedreflections import __version__
from cli_anything.seedreflections.core import (
    archive as archive_core,
    artifacts as artifacts_core,
    companion as companion_core,
    continuity as continuity_core,
    review as review_core,
    seedbridge_anywhere as sb_anywhere,
    work as work_core,
)
from cli_anything.seedreflections.core.session import CLISession
from cli_anything.seedreflections.utils.repl_skin import ReplSkin
from cli_anything.seedreflections.utils.seedreflections_backend import (
    BackendError,
    SeedReflectionsBackend,
    find_repo_root,
)


@dataclass
class CLIContext:
    backend: SeedReflectionsBackend
    session: CLISession
    skin: ReplSkin
    as_json: bool = False


def _emit_json(payload: Any) -> None:
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _handle_error(ctx_obj: CLIContext, exc: BackendError) -> None:
    exit_code = 2 if exc.status_code == 409 else 1
    if ctx_obj.as_json:
        _emit_json(exc.to_dict())
    else:
        ctx_obj.skin.error(str(exc))
    sys.exit(exit_code)


def _run(ctx: click.Context, fn):
    obj: CLIContext = ctx.obj
    try:
        return fn(obj)
    except BackendError as exc:
        _handle_error(obj, exc)


@click.group(invoke_without_command=True)
@click.option("--json", "as_json", is_flag=True, help="Output machine-readable JSON for AI agents and scripts.")
@click.option("--server", "server_url", default=None, help="SeedReflections server URL (overrides session/env).")
@click.option("--token", "auth_token", default=None, help="Bearer token for hosted deployments.")
@click.option("--session-file", "session_file", default=None, help="Custom path for CLI session state JSON.")
@click.version_option(version=__version__, prog_name="cli-anything-seedreflections")
@click.pass_context
def cli(
    ctx: click.Context,
    as_json: bool,
    server_url: str | None,
    auth_token: str | None,
    session_file: str | None,
) -> None:
    """SeedReflections — Agent-Native CLI for your AI archive, SeedBridge, Review, Artifacts & Workspace."""
    sess = CLISession(path=Path(session_file)) if session_file else CLISession()
    resolved_url = server_url or os.environ.get("SEED_REFLECTIONS_URL") or sess.state.get("server_url")
    resolved_token = (
        auth_token
        if auth_token is not None
        else (os.environ.get("SEED_REFLECTIONS_TOKEN") or sess.state.get("token") or "")
    )
    existing_transport = getattr(ctx.obj, "_test_transport", None) if ctx.obj is not None else None
    backend = SeedReflectionsBackend(base_url=resolved_url, token=resolved_token, transport=existing_transport)
    skin = ReplSkin("seedreflections", version=__version__)
    ctx.obj = CLIContext(backend=backend, session=sess, skin=skin, as_json=as_json)

    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ── System & Overview Commands ─────────────────────────────────────────────


@cli.command("status")
@click.pass_context
def cmd_status(ctx: click.Context) -> None:
    """Show server health, capabilities, and active CLI session."""
    def _do(obj: CLIContext):
        health = obj.backend.get("/api/v2/health")
        caps = obj.backend.get("/api/v2/capabilities")
        payload = {"health": health, "capabilities": caps, "cli_session": obj.session.public_dict()}
        if obj.as_json:
            _emit_json(payload)
            return
        obj.skin.success(f"SeedReflections {health.get('status', 'healthy')} ({health.get('mode', 'local')})")
        obj.skin.status("Server", obj.backend.base_url)
        obj.skin.status("Runtime", str(caps.get("runtime", "fastapi_unified")))
        obj.skin.status("Companion enabled", str(bool(caps.get("companion"))))
        obj.skin.status("Active work session", str(obj.session.state.get("work_session_id") or "(new)"))
        obj.skin.status("Attached sources", str(len(obj.session.state.get("attached_conversation_ids") or [])))
    _run(ctx, _do)


@cli.command("overview")
@click.pass_context
def cmd_overview(ctx: click.Context) -> None:
    """Show workspace archive overview, pending findings, and source coverage."""
    def _do(obj: CLIContext):
        data = obj.backend.get("/api/v2/overview")
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.info("Workspace Overview")
        obj.skin.status("Conversations", str(data.get("conversations", 0)))
        obj.skin.status("Messages", str(data.get("messages", 0)))
        obj.skin.status("Pending review", str(data.get("pending_candidates", data.get("pending", 0))))
        obj.skin.status("Accepted ideas", str(data.get("accepted_candidates", data.get("seeds", 0))))
        cov = data.get("source_coverage") or []
        if cov:
            click.echo("")
            obj.skin.table(
                ["Provider", "Conversations", "Messages", "Unreadable"],
                [[c.get("provider") or c.get("source_provider") or "unknown", c.get("conversations", 0), c.get("messages", 0), c.get("unreadable", 0)] for c in cov],
            )
    _run(ctx, _do)


@cli.command("models")
@click.pass_context
def cmd_models(ctx: click.Context) -> None:
    """Inspect honest availability of 'Use SeedReflections AI' vs 'Use my own model account'."""
    def _do(obj: CLIContext):
        data = work_core.model_options(obj.backend)
        if obj.as_json:
            _emit_json(data)
            return
        plat = data.get("platform_ai") or {}
        own = data.get("own_key") or {}
        obj.skin.info(f"{plat.get('label', 'Use SeedReflections AI')} (default: {plat.get('default_provider')}:{plat.get('default_model')})")
        obj.skin.table(
            ["Provider", "Status", "Default Model", "Notes"],
            [
                [p["label"], "Ready" if p.get("available") else "Not configured", (p.get("models") or [""])[0], p.get("note", "")]
                for p in plat.get("providers") or []
            ],
        )
        click.echo("")
        obj.skin.info(str(own.get("label", "Use my own model account")))
        obj.skin.table(
            ["Provider", "Encrypted Key", "Models"],
            [
                [p["label"], "Connected" if p.get("connected") else "Not added", ", ".join((p.get("models") or [])[:2])]
                for p in own.get("providers") or []
            ],
        )
        click.echo(f"\nNote: {data.get('connection_note', '')}")
    _run(ctx, _do)


# ── Server Launcher Group ──────────────────────────────────────────────────


@cli.group("server")
def server_group() -> None:
    """Start or inspect the local unified SeedReflections server."""


@server_group.command("start")
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind host.")
@click.option("--port", default=8476, show_default=True, type=int, help="Bind port.")
@click.option("--companion/--no-companion", default=True, show_default=True, help="Enable local OpenCode/Goose companion pairing.")
@click.option("-d", "--background", is_flag=True, help="Start server in the background and return to your prompt.")
@click.pass_context
def server_start(ctx: click.Context, host: str, port: int, companion: bool, background: bool) -> None:
    """Launch the unified SeedReflections server cleanly from any folder."""
    obj: CLIContext = ctx.obj
    repo = find_repo_root()
    if not repo:
        msg = "Could not locate SeedReflections repository (scia_api/app.py)."
        if obj.as_json:
            _emit_json({"error": msg})
        else:
            obj.skin.error(msg)
        sys.exit(1)
    env = os.environ.copy()
    env["SEED_REFLECTIONS_COMPANION_ENABLED"] = "1" if companion else "0"
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "scia_api.app:app",
        "--app-dir",
        str(repo),
        "--host",
        host,
        "--port",
        str(port),
    ]
    url = f"http://{host}:{port}"
    if background:
        creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags if os.name == "nt" else 0,
            start_new_session=(os.name != "nt"),
        )
        if obj.as_json:
            _emit_json({"started": True, "background": True, "pid": proc.pid, "url": url, "companion": companion})
        else:
            obj.skin.success(f"SeedReflections started in background (PID {proc.pid}) at {url}")
            obj.skin.info("Wait ~2s, then run `status`, `models`, or open http://127.0.0.1:8476/consumer")
        return
    if obj.as_json:
        _emit_json({"starting": True, "url": url, "repo_root": str(repo), "companion": companion})
    else:
        obj.skin.info(f"Starting SeedReflections at {url} (companion={'on' if companion else 'off'})")
    raise SystemExit(subprocess.call(cmd, env=env))


# ── Archive & SeedBridge Groups ────────────────────────────────────────────


@cli.group("archive")
def archive_group() -> None:
    """Search, list, read, and import conversations and documents."""


@archive_group.command("list")
@click.option("-q", "--query", default="", help="Full-text search query.")
@click.option("--limit", default=25, show_default=True, type=int)
@click.option("--offset", default=0, show_default=True, type=int)
@click.pass_context
def archive_list(ctx: click.Context, query: str, limit: int, offset: int) -> None:
    """List or search imported conversations."""
    def _do(obj: CLIContext):
        data = archive_core.list_conversations(obj.backend, query=query, limit=limit, offset=offset)
        if obj.as_json:
            _emit_json(data)
            return
        convs = data.get("conversations") or []
        obj.skin.info(f"Conversations ({len(convs)} of {data.get('total', len(convs))})")
        obj.skin.table(
            ["ID", "Platform", "Title", "Messages"],
            [
                [
                    (c.get("conversation_id") or c.get("id") or "")[:12],
                    c.get("platform") or c.get("source_provider") or "archive",
                    c.get("title") or "Untitled",
                    c.get("message_count", 0),
                ]
                for c in convs
            ],
        )
    _run(ctx, _do)


@archive_group.command("search")
@click.argument("query")
@click.option("--limit", default=20, show_default=True, type=int)
@click.pass_context
def archive_search(ctx: click.Context, query: str, limit: int) -> None:
    """Full-text search across every imported message."""
    ctx.invoke(archive_list, query=query, limit=limit, offset=0)


@archive_group.command("show")
@click.argument("conversation_id")
@click.option("--limit", default=20, show_default=True, type=int, help="Max messages to display.")
@click.pass_context
def archive_show(ctx: click.Context, conversation_id: str, limit: int) -> None:
    """Show metadata and verbatim messages for a conversation."""
    def _do(obj: CLIContext):
        data = archive_core.get_conversation(obj.backend, conversation_id)
        if obj.as_json:
            _emit_json(data)
            return
        conv = data.get("conversation") if isinstance(data.get("conversation"), dict) else data
        msgs = (data.get("messages") or [])[:limit]
        obj.skin.info(f"{conv.get('title', 'Untitled')} ({conv.get('platform') or conv.get('source_provider') or 'archive'})")
        for m in msgs:
            click.echo(f"  [#{m.get('ordinal', 0)} {m.get('role', 'user')}] {str(m.get('content', ''))[:300]}")
    _run(ctx, _do)


@archive_group.command("import")
@click.argument("file_path", type=click.Path(exists=True, dir_okay=False))
@click.pass_context
def archive_import(ctx: click.Context, file_path: str) -> None:
    """Import a JSON conversation export or document (PDF, DOCX, XLSX, TXT, MD, CSV, ZIP)."""
    def _do(obj: CLIContext):
        data = archive_core.import_file(obj.backend, file_path)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Imported {Path(file_path).name}")
        if data.get("job_id"):
            obj.skin.status("Job ID", str(data["job_id"]))
            obj.skin.status("Status", str(data.get("status", "queued")))
    _run(ctx, _do)


def _bridge_http_client(obj: CLIContext) -> httpx.Client | None:
    if obj.backend._transport is not None:
        return httpx.Client(transport=obj.backend._transport, timeout=obj.backend.timeout)
    return None


@cli.group("seedbridge")
def seedbridge_group() -> None:
    """Discover, preview, authorize, push, and live-watch local AI folders (local OR hosted)."""


@seedbridge_group.command("status")
@click.pass_context
def sb_status(ctx: click.Context) -> None:
    """Show SeedBridge Anywhere pairing status, token protection, and authorized local folders."""
    def _do(obj: CLIContext):
        data = sb_anywhere.bridge_status()
        if obj.as_json:
            _emit_json(data)
            return
        if data["paired"]:
            obj.skin.success(f"SeedBridge Anywhere paired -> {data['server']}")
        else:
            obj.skin.warning("SeedBridge Anywhere not paired yet (run `seedbridge pair --server <url> --token sr_live_...`)")
        obj.skin.status("Token protection", str(data.get("token_storage") or "(none)"))
        obj.skin.status("Synced files tracked", str(data.get("synced_files_tracked", 0)))
        obj.skin.status("Bridge home", str(data.get("home") or ""))
        sources = data.get("sources") or []
        if sources:
            obj.skin.table(
                ["Source ID", "Provider", "Read-Only", "Root Path"],
                [[s.get("id", "")[:12], s.get("provider", ""), str(s.get("read_only", True)), s.get("root_path", "")] for s in sources],
                max_col=58,
            )
    _run(ctx, _do)


@seedbridge_group.command("create-token")
@click.option("--name", default="SeedBridge Laptop", show_default=True, help="Human label for this connection token.")
@click.option("--provider", default="codex", show_default=True, help="Primary provider label (codex, claude_code, claude_cowork, cursor, folder).")
@click.option("--pair", "auto_pair", is_flag=True, help="Immediately pair this laptop with the newly created token.")
@click.pass_context
def sb_create_token(ctx: click.Context, name: str, provider: str, auto_pair: bool) -> None:
    """Mint a scoped sr_live_ SeedBridge connection token on the active SeedReflections server."""
    def _do(obj: CLIContext):
        created = obj.backend.post("/api/v2/integrations", json_body={"name": name, "provider": provider})
        paired_info = None
        if auto_pair and created.get("token"):
            client = _bridge_http_client(obj)
            try:
                paired_info = sb_anywhere.pair(obj.backend.base_url, created["token"], client=client)
            finally:
                if client is not None:
                    client.close()
        out = {"integration": created, "paired": paired_info} if auto_pair else created
        if obj.as_json:
            _emit_json(out)
            return
        obj.skin.success(f"Created SeedBridge token for '{name}' ({provider})")
        obj.skin.status("Token (shown once)", str(created.get("token", "")))
        if paired_info:
            obj.skin.success(f"Paired automatically -> {paired_info['server']} ({paired_info['token_storage']})")
        else:
            obj.skin.info(f"Pair any machine with: seedreflections seedbridge pair --server {obj.backend.base_url} --token <token>")
    _run(ctx, _do)


@seedbridge_group.command("pair")
@click.option("--server", required=True, help="SeedReflections URL (https://seedreflections.com or http://127.0.0.1:8476).")
@click.option("--token", required=True, help="Scoped SeedReflections connection token (sr_live_...).")
@click.pass_context
def sb_pair(ctx: click.Context, server: str, token: str) -> None:
    """Pair this machine with a local or hosted SeedReflections workspace using OS-protected token storage."""
    def _do(obj: CLIContext):
        client = _bridge_http_client(obj)
        try:
            data = sb_anywhere.pair(server, token, client=client)
        except (ValueError, RuntimeError) as exc:
            raise BackendError(str(exc)) from None
        finally:
            if client is not None:
                client.close()
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Paired SeedBridge Anywhere -> {data['server']}")
        obj.skin.status("Token storage", str(data.get("token_storage", "")))
        if data.get("environment_required"):
            obj.skin.warning("OS token protection was unavailable; export SEEDBRIDGE_TOKEN before running `push` or `watch`.")
    _run(ctx, _do)


@seedbridge_group.command("unpair")
@click.pass_context
def sb_unpair(ctx: click.Context) -> None:
    """Remove local SeedBridge Anywhere pairing credentials from this machine."""
    def _do(obj: CLIContext):
        data = sb_anywhere.unpair()
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success("SeedBridge Anywhere unpaired on this machine.")
    _run(ctx, _do)


@seedbridge_group.command("manifest")
@click.pass_context
def sb_manifest(ctx: click.Context) -> None:
    """Show SeedBridge local bridge manifest and supported providers."""
    def _do(obj: CLIContext):
        data = archive_core.seedbridge_manifest(obj.backend)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"{data.get('name', 'SeedBridge')} (read-only={data.get('read_only', True)})")
        obj.skin.status("Status", str(data.get("status", "ready")))
    _run(ctx, _do)


@seedbridge_group.command("discover")
@click.option("--local", "local_only", is_flag=True, help="Scan folders directly on this computer without calling the server.")
@click.pass_context
def sb_discover(ctx: click.Context, local_only: bool) -> None:
    """Auto-discover local Codex, Claude Code, Claude Cowork, and Cursor history folders."""
    def _do(obj: CLIContext):
        source_mode = "local_cli"
        desktop_required = False
        if local_only:
            discovered = sb_anywhere.local_discover()
        else:
            try:
                data = archive_core.seedbridge_connectors(obj.backend)
                desktop_required = bool(data.get("desktop_bridge_required"))
                discovered = data.get("discovered") or []
                if desktop_required or not discovered:
                    discovered = sb_anywhere.local_discover()
                    source_mode = "local_cli_fallback"
                else:
                    source_mode = "server"
            except BackendError:
                discovered = sb_anywhere.local_discover()
                source_mode = "local_cli_offline"
        if obj.as_json:
            _emit_json({"discovered": discovered, "source": source_mode, "desktop_bridge_required": desktop_required})
            return
        rows = []
        for src in discovered:
            paths = src.get("paths") or []
            rows.append([src.get("name") or src.get("provider"), len(paths), paths[0] if paths else "(not found)"])
        obj.skin.table(["Source", "Found", "Sample Path"], rows, max_col=60)
    _run(ctx, _do)


@seedbridge_group.command("list")
@click.pass_context
def sb_list(ctx: click.Context) -> None:
    """List connected SeedBridge folders (both local bridge sources and server connectors)."""
    def _do(obj: CLIContext):
        local_sources = sb_anywhere.bridge_status().get("sources") or []
        server_conns: list[dict[str, Any]] = []
        try:
            data = archive_core.seedbridge_connectors(obj.backend)
            server_conns = data.get("seedbridge_connectors") or []
        except BackendError:
            pass
        if obj.as_json:
            _emit_json({"anywhere_sources": local_sources, "connectors": server_conns})
            return
        if local_sources:
            obj.skin.info("SeedBridge Anywhere (CLI-to-Server authorized folders)")
            obj.skin.table(
                ["Source ID", "Provider", "Mode", "Root Path"],
                [[s.get("id", "")[:12], s.get("provider", ""), "read-only", s.get("root_path", "")] for s in local_sources],
                max_col=55,
            )
        if server_conns:
            obj.skin.info("Local Server SeedBridge Connectors")
            obj.skin.table(
                ["ID", "Provider", "Status", "Root Path"],
                [[c.get("id", "")[:12], c.get("provider", ""), c.get("status", ""), c.get("root_path", "")] for c in server_conns],
                max_col=55,
            )
        if not local_sources and not server_conns:
            obj.skin.info("No SeedBridge folders connected yet. Run `seedbridge discover` then `seedbridge connect <provider> <path> --authorize`.")
    _run(ctx, _do)


@seedbridge_group.command("preview")
@click.argument("provider")
@click.argument("folder_path")
@click.option("--local", "local_only", is_flag=True, help="Preview locally on this computer (works offline or with hosted servers).")
@click.pass_context
def sb_preview(ctx: click.Context, provider: str, folder_path: str, local_only: bool) -> None:
    """Preview supported conversations in a local folder before authorizing sync."""
    def _do(obj: CLIContext):
        if local_only:
            try:
                data = sb_anywhere.local_preview(provider, folder_path)
            except ValueError as exc:
                raise BackendError(str(exc)) from None
        else:
            try:
                data = archive_core.seedbridge_preview(obj.backend, provider, folder_path)
            except BackendError:
                try:
                    data = sb_anywhere.local_preview(provider, folder_path)
                except ValueError as exc:
                    raise BackendError(str(exc)) from None
        if obj.as_json:
            _emit_json(data)
            return
        items = data.get("items") or []
        obj.skin.info(f"Found {len(items)} readable item(s), {len(data.get('unreadable') or [])} unreadable")
        obj.skin.table(
            ["Title", "Conversations", "Path"],
            [[it.get("title") or Path(it.get("path", "")).name, it.get("conversation_count", 0), it.get("path", "")] for it in items[:25]],
        )
    _run(ctx, _do)


@seedbridge_group.command("connect")
@click.argument("provider")
@click.argument("folder_path")
@click.option("--authorize", is_flag=True, help="Explicitly authorize read-only incremental sync for this folder.")
@click.pass_context
def sb_connect(ctx: click.Context, provider: str, folder_path: str, authorize: bool) -> None:
    """Authorize a local AI folder for SeedBridge Anywhere push/watch sync (preview-first by default)."""
    def _do(obj: CLIContext):
        try:
            data = sb_anywhere.authorize_source(provider, folder_path, authorize=authorize)
        except (ValueError, RuntimeError) as exc:
            raise BackendError(str(exc)) from None
        if obj.as_json:
            _emit_json(data)
            return
        if not data.get("connected"):
            obj.skin.warning(f"Preview only ({data.get('count', 0)} eligible file(s)) — nothing uploaded or authorized yet.")
            obj.skin.info(f"Re-run with --authorize to grant read-only consent: seedbridge connect {provider} \"{data['root_path']}\" --authorize")
            return
        src = data["source"]
        obj.skin.success(f"Authorized read-only SeedBridge source: {src['id'][:12]} ({src['provider']})")
        obj.skin.status("Folder", src["root_path"])
        obj.skin.info("Run `seedbridge push` to sync now or `seedbridge watch` for live continuous sync.")
    _run(ctx, _do)


@seedbridge_group.command("disconnect")
@click.argument("source_id")
@click.pass_context
def sb_disconnect(ctx: click.Context, source_id: str) -> None:
    """Disconnect an authorized SeedBridge Anywhere folder by its source ID (or unique prefix)."""
    def _do(obj: CLIContext):
        status_info = sb_anywhere.bridge_status()
        matches = [s["id"] for s in status_info.get("sources") or [] if s["id"].startswith(source_id)]
        resolved = matches[0] if len(matches) == 1 else source_id
        try:
            data = sb_anywhere.disconnect_source(resolved)
        except (KeyError, RuntimeError) as exc:
            raise BackendError(str(exc)) from None
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Disconnected SeedBridge source {resolved[:12]}")
    _run(ctx, _do)


@seedbridge_group.command("push")
@click.option("--source-id", default=None, help="Sync only a single authorized source ID (or unique prefix).")
@click.option("--dry-run", is_flag=True, help="Check which files changed without uploading anything.")
@click.pass_context
def sb_push(ctx: click.Context, source_id: str | None, dry_run: bool) -> None:
    """Incrementally push new or changed conversations from authorized local folders to your paired server."""
    def _do(obj: CLIContext):
        resolved = source_id
        if source_id:
            sources = sb_anywhere.bridge_status().get("sources") or []
            matches = [s["id"] for s in sources if s["id"].startswith(source_id)]
            if len(matches) == 1:
                resolved = matches[0]
        client = _bridge_http_client(obj)
        try:
            data = sb_anywhere.push(source_id=resolved, dry_run=dry_run, client=client)
        except (KeyError, ValueError, RuntimeError) as exc:
            raise BackendError(str(exc)) from None
        finally:
            if client is not None:
                client.close()
        if obj.as_json:
            _emit_json(data)
            return
        if dry_run:
            pending_total = sum(int(s.get("files_pending", 0)) for s in data.get("sources") or [])
            obj.skin.info(
                f"Dry run -> {pending_total} file(s) ready to push, "
                f"{data['total_unchanged']} unchanged, {data.get('total_skipped', 0)} non-chat skipped ({data['server']})"
            )
            obj.skin.table(
                ["Source", "Provider", "Pending", "Unchanged", "Skipped", "Failed"],
                [
                    [s["source_id"][:12], s["provider"], s.get("files_pending", 0), s["files_unchanged"], s.get("files_skipped", 0), s["files_failed"]]
                    for s in data.get("sources") or []
                ],
            )
        else:
            if data["total_failed"] == 0:
                obj.skin.success(
                    f"Synced {data['total_synced']} changed file(s), "
                    f"{data['total_unchanged']} unchanged, {data.get('total_skipped', 0)} skipped -> {data['server']}"
                )
            else:
                obj.skin.warning(f"Synced {data['total_synced']} file(s), {data['total_failed']} failed -> {data['server']}")
            obj.skin.table(
                ["Source", "Provider", "Synced", "Unchanged", "Skipped", "Failed"],
                [
                    [s["source_id"][:12], s["provider"], s["files_synced"], s["files_unchanged"], s.get("files_skipped", 0), s["files_failed"]]
                    for s in data.get("sources") or []
                ],
            )
            for s in data.get("sources") or []:
                for err in (s.get("errors") or [])[:3]:
                    obj.skin.warning(f"  {err.get('path')}: {err.get('error')}")
    _run(ctx, _do)


@seedbridge_group.command("watch")
@click.option("--source-id", default=None, help="Watch only a single authorized source ID.")
@click.option("--interval", default=15.0, show_default=True, type=float, help="Polling interval in seconds.")
@click.option("--once", is_flag=True, help="Run a single watch cycle and exit.")
@click.option("--max-cycles", default=None, type=int, hidden=True)
@click.pass_context
def sb_watch(ctx: click.Context, source_id: str | None, interval: float, once: bool, max_cycles: int | None) -> None:
    """Continuously watch authorized local folders and stream changed AI sessions to your paired server."""
    def _do(obj: CLIContext):
        resolved = source_id
        if source_id:
            sources = sb_anywhere.bridge_status().get("sources") or []
            matches = [s["id"] for s in sources if s["id"].startswith(source_id)]
            if len(matches) == 1:
                resolved = matches[0]
        cycles_limit = 1 if once else max_cycles
        if not obj.as_json:
            obj.skin.info(f"SeedBridge Anywhere watch started (interval={interval}s; Ctrl+C to stop)")

        def _on_cycle(cycle: int, res: dict[str, Any]) -> None:
            if obj.as_json:
                return
            synced = res.get("total_synced", 0)
            failed = res.get("total_failed", 0)
            if synced > 0:
                obj.skin.success(f"[cycle {cycle}] pushed {synced} changed file(s) -> {res.get('server')}")
            elif failed > 0:
                obj.skin.warning(f"[cycle {cycle}] {failed} file(s) failed")
            elif cycle == 1:
                obj.skin.info(f"[cycle {cycle}] up to date ({res.get('total_unchanged', 0)} unchanged)")

        client = _bridge_http_client(obj)
        try:
            summary = sb_anywhere.watch(
                source_id=resolved,
                interval=interval,
                max_cycles=cycles_limit,
                on_cycle=_on_cycle,
                client=client,
            )
        except (KeyError, ValueError, RuntimeError) as exc:
            raise BackendError(str(exc)) from None
        finally:
            if client is not None:
                client.close()
        if obj.as_json:
            _emit_json(summary)
            return
        obj.skin.info(f"Watch stopped ({summary['cycles']} cycle(s), {summary['total_synced']} file(s) synced).")
    _run(ctx, _do)


@seedbridge_group.command("sync")
@click.argument("connector_id")
@click.pass_context
def sb_sync(ctx: click.Context, connector_id: str) -> None:
    """Run an incremental read-only sync for a local server SeedBridge connector."""
    def _do(obj: CLIContext):
        data = archive_core.seedbridge_sync(obj.backend, connector_id)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Synced SeedBridge connector {connector_id}")
    _run(ctx, _do)


# ── Review Group ───────────────────────────────────────────────────────────


@cli.group("review")
def review_group() -> None:
    """Inspect and adjudicate extracted candidate findings in the human Review inbox."""


@review_group.command("list")
@click.option("--status", default="pending", type=click.Choice(["pending", "accepted", "deferred", "dismissed"]), show_default=True)
@click.option("--limit", default=25, show_default=True, type=int)
@click.pass_context
def review_list(ctx: click.Context, status: str, limit: int) -> None:
    """List candidate findings by review status."""
    def _do(obj: CLIContext):
        data = review_core.list_candidates(obj.backend, status=status, limit=limit)
        if obj.as_json:
            _emit_json(data)
            return
        items = data.get("candidates") or []
        obj.skin.table(
            ["ID", "Kind", "Status", "Title"],
            [[c.get("id", "")[:12], c.get("kind", ""), c.get("status", ""), c.get("title", "")] for c in items],
        )
    _run(ctx, _do)


@review_group.command("analyze")
@click.argument("conversation_id")
@click.pass_context
def review_analyze(ctx: click.Context, conversation_id: str) -> None:
    """Run span-verified finding extraction on a conversation."""
    def _do(obj: CLIContext):
        data = review_core.analyze_conversation(obj.backend, conversation_id)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Extracted {len(data.get('candidates') or [])} candidate finding(s)")
    _run(ctx, _do)


@review_group.command("decide")
@click.argument("candidate_id")
@click.argument("decision", type=click.Choice(["accept", "defer", "dismiss"]))
@click.option("--note", default="", help="Optional reviewer rationale note.")
@click.pass_context
def review_decide(ctx: click.Context, candidate_id: str, decision: str, note: str) -> None:
    """Record a human decision (accept / defer / dismiss) on a candidate finding."""
    def _do(obj: CLIContext):
        data = review_core.review_candidate(obj.backend, candidate_id, decision, note=note)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Recorded '{decision}' on candidate {candidate_id[:12]}")
    _run(ctx, _do)


@review_group.command("history")
@click.argument("candidate_id")
@click.pass_context
def review_history(ctx: click.Context, candidate_id: str) -> None:
    """Show the immutable review audit history for a candidate finding."""
    def _do(obj: CLIContext):
        data = review_core.candidate_history(obj.backend, candidate_id)
        if obj.as_json:
            _emit_json(data)
            return
        rows = [[h.get("action", ""), h.get("actor_id", ""), h.get("note", ""), h.get("created_at", "")] for h in data.get("history") or []]
        obj.skin.table(["Action", "Actor", "Note", "When"], rows)
    _run(ctx, _do)


# ── Artifacts Group ────────────────────────────────────────────────────────


@cli.group("artifact")
def artifact_group() -> None:
    """Create, inspect, edit, export, and sign durable versioned work artifacts."""


@artifact_group.command("list")
@click.option("--type", "artifact_type", default="", help="Filter by kind (plan, brief, report, task_set, note).")
@click.pass_context
def artifact_list(ctx: click.Context, artifact_type: str) -> None:
    """List saved work artifacts in the workspace."""
    def _do(obj: CLIContext):
        data = artifacts_core.list_artifacts(obj.backend, artifact_type=artifact_type)
        if obj.as_json:
            _emit_json(data)
            return
        arts = data.get("artifacts") or []
        obj.skin.table(
            ["ID", "Kind", "Status", "Title"],
            [[(a.get("artifact_id") or a.get("id") or "")[:12], a.get("kind") or a.get("type") or "note", a.get("status") or a.get("state") or "draft", a.get("title", "")] for a in arts],
        )
    _run(ctx, _do)


@artifact_group.command("show")
@click.argument("artifact_id")
@click.pass_context
def artifact_show(ctx: click.Context, artifact_id: str) -> None:
    """Show full Markdown content, version, and signature state of an artifact."""
    def _do(obj: CLIContext):
        data = artifacts_core.get_artifact(obj.backend, artifact_id)
        if obj.as_json:
            _emit_json(data)
            return
        art = data.get("artifact") or {}
        obj.skin.info(f"{art.get('title', 'Untitled')} (v{art.get('current_version', 1)} · {art.get('signature_state', 'unsigned')})")
        click.echo("\n" + str(art.get("content_md") or art.get("content") or ""))
    _run(ctx, _do)


@artifact_group.command("create")
@click.option("--title", required=True, help="Artifact title.")
@click.option("--kind", default="plan", type=click.Choice(["plan", "brief", "report", "task_set", "note", "code_bundle"]), show_default=True)
@click.option("--content", default="", help="Inline Markdown content.")
@click.option("--file", "content_file", type=click.Path(exists=True, dir_okay=False), default=None, help="Read Markdown content from a file.")
@click.pass_context
def artifact_create(ctx: click.Context, title: str, kind: str, content: str, content_file: str | None) -> None:
    """Create a new durable work artifact."""
    def _do(obj: CLIContext):
        body_md = Path(content_file).read_text(encoding="utf-8") if content_file else content
        if not body_md.strip():
            raise BackendError("Provide --content or --file with non-empty Markdown.")
        data = artifacts_core.create_artifact(obj.backend, title=title, content_md=body_md, kind=kind)
        aid = (data.get("artifact") or {}).get("artifact_id") or (data.get("artifact") or {}).get("id")
        if aid:
            obj.session.mutate(last_artifact_id=aid)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Created {kind} artifact '{title}' ({aid})")
    _run(ctx, _do)


@artifact_group.command("update")
@click.argument("artifact_id")
@click.option("--title", required=True, help="Updated artifact title.")
@click.option("--content", default="", help="Updated Markdown content.")
@click.option("--file", "content_file", type=click.Path(exists=True, dir_okay=False), default=None, help="Read updated Markdown from file.")
@click.pass_context
def artifact_update(ctx: click.Context, artifact_id: str, title: str, content: str, content_file: str | None) -> None:
    """Save a new version of an existing artifact."""
    def _do(obj: CLIContext):
        body_md = Path(content_file).read_text(encoding="utf-8") if content_file else content
        if not body_md.strip():
            raise BackendError("Provide --content or --file with non-empty Markdown.")
        data = artifacts_core.update_artifact(obj.backend, artifact_id, title=title, content_md=body_md)
        if obj.as_json:
            _emit_json(data)
            return
        art = data.get("artifact") or {}
        obj.skin.success(f"Updated '{art.get('title')}' to v{art.get('current_version', 1)}")
    _run(ctx, _do)


@artifact_group.command("export")
@click.argument("artifact_id")
@click.option("--out", "output_path", default=None, help="Optional destination .md file path.")
@click.pass_context
def artifact_export(ctx: click.Context, artifact_id: str, output_path: str | None) -> None:
    """Export a saved artifact as Markdown."""
    def _do(obj: CLIContext):
        data = artifacts_core.export_artifact(obj.backend, artifact_id, output_path=output_path)
        if obj.as_json:
            _emit_json(data)
            return
        if output_path:
            obj.skin.success(f"Exported Markdown to {data.get('written_to')}")
        else:
            click.echo(str(data.get("markdown") or ""))
    _run(ctx, _do)


@artifact_group.command("sign")
@click.argument("artifact_id")
@click.pass_context
def artifact_sign(ctx: click.Context, artifact_id: str) -> None:
    """Cryptographically bind an artifact's exact SHA-256 via Seed Signature digest bridge."""
    def _do(obj: CLIContext):
        data = artifacts_core.sign_artifact_bridge(obj.backend, artifact_id)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Signed artifact {artifact_id[:12]} via Seed Signature")
    _run(ctx, _do)


# ── Work Studio Group ──────────────────────────────────────────────────────


@cli.group("work")
def work_group() -> None:
    """Stream AI Workspace turns, manage persistent sessions, and resolve diff proposals."""


@work_group.command("ask")
@click.argument("prompt")
@click.option("--session", "session_id", default=None, help="Continue an existing work session ID (defaults to active CLI session).")
@click.option("--new-session", is_flag=True, help="Start a fresh work session instead of continuing the active one.")
@click.option("--attach", "attach_ids", multiple=True, help="Attach imported conversation ID(s) as explicit context.")
@click.option("--file", "attach_files", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach local document(s) or image(s) to this turn.")
@click.option("--image", "attach_images", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach local image(s) (PNG, JPEG, WebP, GIF) for multimodal vision.")
@click.option("--provider", default=None, help="Model provider (ollama, gemini, anthropic, openai).")
@click.option("--model", default=None, help="Model ID.")
@click.option("--own-key", is_flag=True, help="Use your own encrypted model account key from Settings instead of SeedReflections AI.")
@click.option("--scope", "tool_mode", default=None, type=click.Choice(["read_only", "draft_and_propose"]))
@click.pass_context
def work_ask(
    ctx: click.Context,
    prompt: str,
    session_id: str | None,
    new_session: bool,
    attach_ids: tuple[str, ...],
    attach_files: tuple[str, ...],
    attach_images: tuple[str, ...],
    provider: str | None,
    model: str | None,
    own_key: bool,
    tool_mode: str | None,
) -> None:
    """Send a prompt to the streaming Work Studio agent with tools, citations, vision, and diff proposals."""
    def _do(obj: CLIContext):
        resolved_session = None if new_session else (session_id or obj.session.state.get("work_session_id"))
        merged_convs = list(dict.fromkeys(list(obj.session.state.get("attached_conversation_ids") or []) + list(attach_ids)))
        merged_files = list(attach_files) + list(attach_images)
        resolved_provider = provider or str(obj.session.state.get("provider") or "ollama")
        resolved_model = model or str(obj.session.state.get("model") or "qwen2.5:7b")
        resolved_billed = "own_key" if own_key else str(obj.session.state.get("billed") or "platform")
        resolved_mode = tool_mode or str(obj.session.state.get("tool_mode") or "draft_and_propose")

        streamed_any = False

        def on_delta(chunk: str) -> None:
            nonlocal streamed_any
            if not obj.as_json:
                click.echo(chunk, nl=False)
                streamed_any = True

        def on_tool(kind: str, payload: dict[str, Any]) -> None:
            if not obj.as_json and kind == "call":
                obj.skin.info(f"tool: {payload.get('tool')}")

        res = work_core.ask_streaming(
            obj.backend,
            prompt=prompt,
            session_id=resolved_session,
            provider=resolved_provider,
            model=resolved_model,
            billed=resolved_billed,
            tool_mode=resolved_mode,
            attached_conversation_ids=merged_convs,
            attached_file_paths=merged_files,
            on_delta=on_delta,
            on_tool=on_tool,
        )
        if res.get("session_id"):
            obj.session.mutate(work_session_id=res["session_id"])

        if obj.as_json:
            _emit_json(res)
            if res.get("error"):
                sys.exit(1)
            return

        if streamed_any:
            click.echo("")
        if res.get("error"):
            obj.skin.error(str(res["error"]))
            sys.exit(1)
        for art in res.get("drafts") or []:
            obj.skin.success(f"Draft saved: {art.get('title')} ({art.get('artifact_id') or art.get('id')})")
        for prop in res.get("proposals") or []:
            obj.skin.warning(f"Proposal pending review: {prop.get('id')} ({prop.get('kind')})")
        if res.get("sources"):
            titles = ", ".join(str(s.get("title", "")) for s in res["sources"][:4])
            obj.skin.status("Cited sources", titles)
    _run(ctx, _do)


@work_group.command("sessions")
@click.option("--limit", default=20, show_default=True, type=int)
@click.pass_context
def work_sessions(ctx: click.Context, limit: int) -> None:
    """List persistent workspace sessions."""
    def _do(obj: CLIContext):
        data = work_core.list_sessions(obj.backend, limit=limit)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.table(
            ["Session ID", "Runtime", "Model", "Updated"],
            [[s.get("id", "")[:12], s.get("runtime_kind", ""), s.get("model_id", ""), s.get("updated_at", "")] for s in data.get("sessions") or []],
        )
    _run(ctx, _do)


@work_group.command("proposal")
@click.argument("proposal_id")
@click.argument("action", type=click.Choice(["accept", "dismiss"]))
@click.pass_context
def work_proposal(ctx: click.Context, proposal_id: str, action: str) -> None:
    """Accept or dismiss a revision diff or decision proposal (enforces 409 stale-edit protection)."""
    def _do(obj: CLIContext):
        data = work_core.resolve_proposal(obj.backend, proposal_id, action)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.success(f"Proposal {proposal_id[:12]} -> {action}")
    _run(ctx, _do)


@work_group.command("decisions")
@click.pass_context
def work_decisions(ctx: click.Context) -> None:
    """List recorded workspace decisions."""
    def _do(obj: CLIContext):
        data = work_core.list_decisions(obj.backend)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.table(
            ["ID", "Statement", "Created"],
            [[d.get("id", "")[:12], d.get("statement", ""), d.get("created_at", "")] for d in data.get("decisions") or []],
        )
    _run(ctx, _do)


# ── Cross-AI Idea Continuity Group ─────────────────────────────────────────


@cli.group("continuity")
def continuity_group() -> None:
    """Correlate, compare, and confirm continuing SEEDS across ChatGPT, Claude, Gemini, and Codex."""


@continuity_group.command("clusters")
@click.option("-q", "--query", default="", help="Optional topic filter.")
@click.option("--cross-platform", "cross_platform_only", is_flag=True, help="Only show clusters spanning 2+ AI platforms.")
@click.option("--min-score", default=0.14, show_default=True, type=float)
@click.option("--limit", default=15, show_default=True, type=int)
@click.pass_context
def continuity_clusters(ctx: click.Context, query: str, cross_platform_only: bool, min_score: float, limit: int) -> None:
    """Discover correlated conversation clusters and timeout handoffs across platforms."""
    def _do(obj: CLIContext):
        data = continuity_core.list_clusters(
            obj.backend,
            query=query,
            cross_platform_only=cross_platform_only,
            min_score=min_score,
            limit=limit,
        )
        if obj.as_json:
            _emit_json(data)
            return
        clusters = data.get("clusters") or []
        obj.skin.info(
            f"Scanned {data.get('conversations_scanned', 0)} conversation(s) -> "
            f"{len(clusters)} continuity cluster(s) ({data.get('cross_platform_clusters', 0)} cross-platform)"
        )
        obj.skin.table(
            ["Cluster", "Topic", "Platforms", "Threads", "Score", "Handoffs"],
            [
                [
                    c["cluster_id"][:14],
                    c["topic"],
                    ", ".join(c.get("platform_labels") or []),
                    c.get("conversation_count", 0),
                    c.get("similarity_score", 0),
                    len(c.get("handoffs") or []),
                ]
                for c in clusters
            ],
            max_col=42,
        )
    _run(ctx, _do)


@continuity_group.command("compare")
@click.argument("conversation_ids", nargs=-1, required=True)
@click.option("--topic", default="", help="Optional topic heading.")
@click.option("--synthesize", is_flag=True, help="Run governed AI synthesis across the correlated models.")
@click.option("--provider", default="ollama", show_default=True)
@click.option("--model", default="qwen2.5:7b", show_default=True)
@click.option("--own-key", is_flag=True, help="Use your own model account key instead of SeedReflections AI.")
@click.pass_context
def continuity_compare(
    ctx: click.Context,
    conversation_ids: tuple[str, ...],
    topic: str,
    synthesize: bool,
    provider: str,
    model: str,
    own_key: bool,
) -> None:
    """Compare how different AIs understood the same evolving idea with verbatim citations."""
    def _do(obj: CLIContext):
        data = continuity_core.compare_cluster(
            obj.backend,
            list(conversation_ids),
            topic=topic,
            synthesize=synthesize,
            provider=provider,
            model=model,
            billed="own_key" if own_key else "platform",
        )
        if obj.as_json:
            _emit_json(data)
            return
        click.echo(str(data.get("synthesis_md") or ""))
    _run(ctx, _do)


@continuity_group.command("confirm")
@click.option("--title", required=True, help="Title for the confirmed Recovered Seed brief/plan.")
@click.option("--conv", "conv_ids", multiple=True, required=True, help="Correlated conversation ID (pass 2+ times).")
@click.option("--kind", default="brief", type=click.Choice(["plan", "brief", "report", "task_set", "note"]), show_default=True)
@click.pass_context
def continuity_confirm(ctx: click.Context, title: str, conv_ids: tuple[str, ...], kind: str) -> None:
    """Human-confirm a continuity cluster into a saved Recovered Seed artifact with evidence lineage."""
    def _do(obj: CLIContext):
        data = continuity_core.confirm_seed(obj.backend, title=title, conversation_ids=list(conv_ids), kind=kind)
        if obj.as_json:
            _emit_json(data)
            return
        art = data.get("artifact") or {}
        obj.skin.success(
            f"Confirmed continuing Seed '{art.get('title', title)}' ({str(art.get('artifact_id', ''))[:12]}) "
            f"across {', '.join(data.get('platforms') or [])}"
        )
    _run(ctx, _do)


# ── Companion & Local Runtimes Group ───────────────────────────────────────


@cli.group("companion")
def companion_group() -> None:
    """Inspect pluggable local runtimes (Built-in, OpenCode [MIT], Goose [Apache-2.0]) and pair devices."""


@companion_group.command("runners")
@click.pass_context
def comp_runners(ctx: click.Context) -> None:
    """List registered execution runtimes and permitted capability scopes."""
    def _do(obj: CLIContext):
        data = companion_core.list_runners(obj.backend)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.table(
            ["ID", "Name", "License", "Scopes"],
            [
                [
                    r.get("id", ""),
                    r.get("display_name") or r.get("name") or "",
                    r.get("license", ""),
                    ", ".join(r.get("allowed_scopes") or r.get("scopes") or []),
                ]
                for r in data.get("runners") or []
            ],
        )
    _run(ctx, _do)


@companion_group.command("devices")
@click.pass_context
def comp_devices(ctx: click.Context) -> None:
    """List paired local companion devices."""
    def _do(obj: CLIContext):
        data = companion_core.list_devices(obj.backend)
        if obj.as_json:
            _emit_json(data)
            return
        obj.skin.table(
            ["Device ID", "Name", "Status"],
            [[d.get("id", "")[:12], d.get("name", ""), d.get("status", "active")] for d in data.get("devices") or []],
        )
    _run(ctx, _do)


@companion_group.command("pair")
@click.option("--name", default="workstation", show_default=True, help="Friendly device label.")
@click.pass_context
def comp_pair(ctx: click.Context, name: str) -> None:
    """Generate a one-time pairing code to connect OpenCode or Goose locally."""
    def _do(obj: CLIContext):
        data = companion_core.request_pairing(obj.backend, device_name=name)
        if obj.as_json:
            _emit_json(data)
            return
        code = data.get("pairing_code") or data.get("code") or ""
        obj.skin.success(f"Pairing code: {code}")
        click.echo(f"  Run locally: seedreflections companion worker --runner opencode --pair-code {code}")
    _run(ctx, _do)


@companion_group.command("worker")
@click.option("--runner", default="opencode", type=click.Choice(["opencode", "goose"]), show_default=True)
@click.option("--pair-code", default="", help="One-time pairing code from `seedreflections companion pair`.")
@click.option("--workspace-dir", default="", help="Optional authorized project folder for project_sandbox jobs.")
@click.pass_context
def comp_worker(ctx: click.Context, runner: str, pair_code: str, workspace_dir: str) -> None:
    """Start the outbound local companion worker wrapping OpenCode (MIT) or Goose (Apache-2.0)."""
    obj: CLIContext = ctx.obj
    repo = find_repo_root()
    if not repo:
        obj.skin.error("Could not locate SeedReflections runtime (scia_runtime/worker_cli.py).")
        sys.exit(1)
    cmd = [sys.executable, "-m", "scia_runtime.worker_cli", "--server", obj.backend.base_url, "--runner", runner]
    if pair_code:
        cmd.extend(["--pair-code", pair_code])
    if workspace_dir:
        cmd.extend(["--workspace-dir", workspace_dir])
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    raise SystemExit(subprocess.call(cmd, env=env))


# ── Stateful CLI Session Group (with Undo / Redo) ──────────────────────────


@cli.group("session")
def session_group() -> None:
    """Manage CLI session target server, attached context sources, and undo/redo history."""


@session_group.command("status")
@click.pass_context
def sess_status(ctx: click.Context) -> None:
    """Show current CLI session state."""
    obj: CLIContext = ctx.obj
    pub = obj.session.public_dict()
    if obj.as_json:
        _emit_json(pub)
        return
    for k, v in pub.items():
        obj.skin.status(k, str(v))


@session_group.command("use-server")
@click.argument("url")
@click.pass_context
def sess_use_server(ctx: click.Context, url: str) -> None:
    """Point the CLI at a local or hosted SeedReflections server URL."""
    obj: CLIContext = ctx.obj
    pub = obj.session.mutate(server_url=url.strip().rstrip("/"))
    if obj.as_json:
        _emit_json(pub)
        return
    obj.skin.success(f"Server URL set to {pub['server_url']}")


@session_group.command("set-token")
@click.argument("token")
@click.pass_context
def sess_set_token(ctx: click.Context, token: str) -> None:
    """Save a Bearer token in the local CLI session for hosted authentication."""
    obj: CLIContext = ctx.obj
    pub = obj.session.mutate(token=token.strip())
    if obj.as_json:
        _emit_json(pub)
        return
    obj.skin.success("Authentication token saved (never printed in output).")


@session_group.command("attach")
@click.argument("conversation_id")
@click.pass_context
def sess_attach(ctx: click.Context, conversation_id: str) -> None:
    """Pin an imported conversation ID as persistent context for `work ask`."""
    obj: CLIContext = ctx.obj
    pub = obj.session.attach_conversation(conversation_id)
    if obj.as_json:
        _emit_json(pub)
        return
    obj.skin.success(f"Attached conversation {conversation_id}")


@session_group.command("detach")
@click.argument("conversation_id")
@click.pass_context
def sess_detach(ctx: click.Context, conversation_id: str) -> None:
    """Remove an attached conversation ID from CLI session context."""
    obj: CLIContext = ctx.obj
    pub = obj.session.detach_conversation(conversation_id)
    if obj.as_json:
        _emit_json(pub)
        return
    obj.skin.success(f"Detached conversation {conversation_id}")


@session_group.command("undo")
@click.pass_context
def sess_undo(ctx: click.Context) -> None:
    """Undo the last CLI session state change."""
    obj: CLIContext = ctx.obj
    ok, pub = obj.session.undo()
    if obj.as_json:
        _emit_json({"undone": ok, "session": pub})
        return
    if ok:
        obj.skin.success("Undid last session change.")
    else:
        obj.skin.warning("Nothing to undo.")


@session_group.command("redo")
@click.pass_context
def sess_redo(ctx: click.Context) -> None:
    """Redo a previously undone CLI session state change."""
    obj: CLIContext = ctx.obj
    ok, pub = obj.session.redo()
    if obj.as_json:
        _emit_json({"redone": ok, "session": pub})
        return
    if ok:
        obj.skin.success("Redid session change.")
    else:
        obj.skin.warning("Nothing to redo.")


# ── Interactive Stateful REPL (Default Mode per HARNESS.md) ────────────────


REPL_COMMANDS = {
    "status": "Server health, capabilities & session",
    "overview": "Workspace archive counts & source coverage",
    "models": "Check SeedReflections AI vs own-key availability",
    "archive list|search|show|import": "Browse, search & import conversations/docs",
    "seedbridge status|discover|create-token|pair|connect|push|watch": "SeedBridge Anywhere (local & hosted sync)",
    "review list|analyze|decide|history": "Human review inbox & audit trail",
    "artifact list|show|create|update|export|sign": "Durable versioned work artifacts",
    "work ask|sessions|proposal|decisions": "Streaming AI Workspace & diff proposals",
    "continuity clusters|compare|confirm": "Cross-AI Seed correlation & divergence synthesis",
    "companion runners|devices|pair|worker": "OpenCode (MIT) & Goose (Apache-2.0) runtimes",
    "session status|use-server|attach|undo|redo": "Stateful CLI session & undo/redo stack",
    "exit / quit": "Leave interactive REPL",
}


@cli.command("repl")
@click.pass_context
def repl(ctx: click.Context) -> None:
    """Launch the interactive stateful SeedReflections REPL."""
    obj: CLIContext = ctx.obj
    obj.skin.print_banner(server_url=obj.backend.base_url)

    while True:
        try:
            prompt_label = f"seedreflections({len(obj.session.state.get('attached_conversation_ids') or [])})> "
            line = input(prompt_label).strip()
        except (EOFError, KeyboardInterrupt):
            click.echo("")
            obj.skin.print_goodbye()
            break

        if not line or line.startswith("#"):
            continue
        if line.lower() in {"exit", "quit", "q"}:
            obj.skin.print_goodbye()
            break
        if line.lower() in {"help", "?"}:
            obj.skin.help(REPL_COMMANDS)
            continue

        try:
            tokens = shlex.split(line, comments=True)
        except ValueError as exc:
            obj.skin.error(f"Invalid syntax: {exc}")
            continue

        if tokens and tokens[0].lower() in {"seedreflections", "cli-anything-seedreflections"}:
            tokens = tokens[1:]
        if not tokens:
            continue
        if tokens[0] == "repl":
            obj.skin.warning("Already inside interactive REPL.")
            continue

        try:
            cli.main(args=tokens, prog_name="seedreflections", standalone_mode=False)
        except SystemExit:
            pass
        except click.ClickException as exc:
            obj.skin.error(exc.format_message())
        except Exception as exc:
            obj.skin.error(str(exc))


def main() -> None:
    cli(prog_name="seedreflections")


if __name__ == "__main__":
    main()
