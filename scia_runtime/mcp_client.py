"""SSRF-safe Remote MCP Client, Curated Tool Catalog, and Encrypted Per-Workspace Registry.

Allows each SeedReflections workspace to connect external Streamable HTTP MCP servers
(NotebookLM, Google Colab GPU, GitHub, Notion, Canva, Figma, or any custom HTTPS MCP URL),
discover their tools live via JSON-RPC 2.0, store optional Bearer tokens encrypted via
secret_store (DPAPI on local Windows / AES-256-GCM envelope encryption in hosted mode),
and expose discovered tools directly inside the Workspace AI agent loop.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import ipaddress
import json
import re
import socket
import sqlite3
from typing import Any
from urllib.parse import urlparse
import uuid

import httpx

import archive_store
import secret_store

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TOOL_SAFE_RE = re.compile(r"[^a-zA-Z0-9_-]+")

MAX_MCP_SERVERS_PER_WORKSPACE = 20
MAX_TOOLS_PER_SERVER = 40
MAX_ACTIVE_MCP_TOOLS = 20
MAX_MCP_RESPONSE_BYTES = 512 * 1024
MAX_MCP_RESULT_CHARS = 5500

MCP_CATALOG_PRESETS: list[dict[str, Any]] = [
    {
        "id": "notebooklm",
        "name": "NotebookLM",
        "url": "https://notebook.googleapis.com/mcp",
        "category": "Research & Notes",
        "icon": "📓",
        "description": "Query your NotebookLM notebooks, research sources, and study guides directly inside Workspace.",
        "auth_hint": "Paste your NotebookLM MCP Bearer / OAuth access token (kept encrypted per workspace).",
    },
    {
        "id": "google_colab",
        "name": "Google Colab GPU",
        "url": "https://colaboratory.googleapis.com/mcp",
        "category": "Cloud GPU & AI",
        "icon": "⚡",
        "description": "Run Python notebooks, Whisper audio transcription, or open-source models on your own Google Colab GPU runtime.",
        "auth_hint": "Uses your own personal Google Colab account token — never a shared server credential.",
    },
    {
        "id": "github",
        "name": "GitHub",
        "url": "https://api.githubcopilot.com/mcp/",
        "category": "Engineering",
        "icon": "🐙",
        "description": "Search repositories, read code, inspect pull requests, and track issues alongside your SeedReflections projects.",
        "auth_hint": "Paste a GitHub Personal Access Token (PAT) with the repo scopes you want this workspace to read.",
    },
    {
        "id": "notion",
        "name": "Notion",
        "url": "https://mcp.notion.com/mcp",
        "category": "Docs & Wikis",
        "icon": "📝",
        "description": "Search and pull pages, databases, and specs from your Notion workspace into SeedReflections.",
        "auth_hint": "Paste your Notion MCP Bearer token.",
    },
    {
        "id": "canva",
        "name": "Canva",
        "url": "https://mcp.canva.com/mcp",
        "category": "Visual Design",
        "icon": "🎨",
        "description": "Inspect, resize, and create Canva visual assets directly from your project drafts.",
        "auth_hint": "Paste your Canva MCP Bearer token.",
    },
    {
        "id": "figma",
        "name": "Figma",
        "url": "https://mcp.figma.com/mcp",
        "category": "UI & Design Systems",
        "icon": "✦",
        "description": "Pull Figma frames, design tokens, and component specs into UI prototypes in Canvas.",
        "auth_hint": "Paste your Figma Personal Access Token / MCP Bearer token.",
    },
]

_PRESET_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in MCP_CATALOG_PRESETS}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@contextmanager
def _connect():
    archive_store.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(archive_store.DB_PATH)
    db.row_factory = sqlite3.Row
    try:
        yield db
        db.commit()
    finally:
        db.close()


def initialize() -> None:
    with _connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS workspace_mcp_servers(
                id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                slug TEXT NOT NULL,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                preset_id TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'Custom',
                description TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                last_status TEXT NOT NULL DEFAULT 'configured',
                last_error TEXT NOT NULL DEFAULT '',
                tools_json TEXT NOT NULL DEFAULT '[]',
                last_checked_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_ws_mcp_servers_ws ON workspace_mcp_servers(workspace_id, created_at)"
        )


def _cred_provider(server_id: str) -> str:
    return f"mcp:{server_id}"


def _make_slug(name: str, server_id: str) -> str:
    base = _SLUG_RE.sub("_", (name or "tool").lower()).strip("_")[:18] or "tool"
    return f"{base}_{server_id[:4]}"


def _is_restricted_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_mcp_url(url: str, mode: str = "local", *, check_dns: bool = True) -> str:
    """Validate an MCP endpoint URL and block SSRF targets (cloud metadata, RFC1918, loopback in hosted mode)."""
    cleaned = str(url or "").strip()
    if not cleaned or len(cleaned) > 500:
        raise ValueError("MCP server URL must be between 1 and 500 characters.")
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("MCP server URL must include a valid hostname.")
    if parsed.username or parsed.password:
        raise ValueError("MCP server URL must not embed credentials; use the Bearer token field instead.")

    is_hosted = str(mode or "local").strip().lower() != "local"
    if is_hosted:
        if scheme != "https":
            raise ValueError("Hosted workspaces require an https:// MCP server URL.")
        if host in {"localhost", "metadata.google.internal", "metadata"} or host.endswith((".local", ".internal", ".localhost")):
            raise ValueError("Internal or loopback hostnames are blocked in hosted mode.")
    else:
        if scheme not in {"http", "https"}:
            raise ValueError("MCP server URL must use https:// (or http:// for localhost in local mode).")
        if scheme == "http" and host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Plain http:// MCP URLs are only allowed for localhost/127.0.0.1 in local mode; use https:// for remote servers.")

    # Check literal IP first (catches IPv4/IPv6 literals even without DNS)
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if is_hosted and _is_restricted_ip(literal_ip):
            raise ValueError("Private, loopback, or cloud-metadata IP addresses are blocked in hosted mode.")
        return cleaned

    if is_hosted and check_dns:
        port = parsed.port or 443
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"MCP server hostname '{host}' could not be resolved.") from exc
        if not infos:
            raise ValueError(f"MCP server hostname '{host}' returned no network addresses.")
        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            resolved_ip = ipaddress.ip_address(sockaddr[0])
            if _is_restricted_ip(resolved_ip):
                raise ValueError("MCP server hostname resolves to a private or restricted IP address.")

    return cleaned


def _parse_mcp_response(resp: httpx.Response) -> dict[str, Any] | None:
    if resp.status_code == 202:
        return None
    raw = resp.content
    if not raw:
        return None
    if len(raw) > MAX_MCP_RESPONSE_BYTES:
        raise ValueError("Remote MCP server response exceeded size limit.")
    ctype = (resp.headers.get("content-type") or "").lower()
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    if "text/event-stream" in ctype or text.startswith("data:") or text.startswith("event:"):
        last_obj: dict[str, Any] | None = None
        data_buf: list[str] = []
        for line in text.splitlines() + [""]:
            if line.startswith("data:"):
                data_buf.append(line[5:].strip())
            elif line.strip() == "" and data_buf:
                blob = "\n".join(data_buf).strip()
                data_buf = []
                if not blob or blob == "[DONE]":
                    continue
                try:
                    parsed = json.loads(blob)
                    if isinstance(parsed, dict):
                        last_obj = parsed
                except ValueError:
                    continue
        if last_obj is not None:
            return last_obj
        raise ValueError("Remote MCP event stream did not contain a valid JSON-RPC payload.")
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Remote MCP server returned a non-object JSON payload.")
    return parsed


def _sanitize_tool(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()
    if not name or len(name) > 120:
        return None
    desc = str(raw.get("description") or "").strip()[:320]
    schema = raw.get("inputSchema")
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    return {
        "name": name,
        "description": desc,
        "inputSchema": schema,
    }


def _mcp_handshake(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
) -> tuple[dict[str, str], dict[str, Any] | None, dict[str, Any] | None]:
    """Perform MCP initialize + notifications/initialized handshake.

    Returns (session_headers, server_info, failure_dict_or_none).
    """
    init_req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "SeedReflections", "version": "2.0.0"},
        },
    }
    resp = client.post(url, headers=headers, json=init_req)
    if resp.status_code in {401, 403}:
        return (
            headers,
            None,
            {
                "status": "needs_auth",
                "tools": [],
                "error": f"Authentication required (HTTP {resp.status_code}). Add a valid Bearer token for this MCP server.",
            },
        )
    if resp.status_code >= 400:
        return (
            headers,
            None,
            {
                "status": "error",
                "tools": [],
                "error": f"Remote MCP server returned HTTP {resp.status_code} during initialize.",
            },
        )

    session_headers = dict(headers)
    session_id = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
    if session_id:
        session_headers["Mcp-Session-Id"] = session_id.strip()

    init_body = _parse_mcp_response(resp) or {}
    if isinstance(init_body.get("error"), dict):
        msg = str(init_body["error"].get("message") or "MCP initialize rejected")
        return session_headers, None, {"status": "error", "tools": [], "error": msg[:240]}

    server_info = (init_body.get("result") or {}).get("serverInfo") if isinstance(init_body.get("result"), dict) else None

    # Best-effort notifications/initialized
    try:
        client.post(
            url,
            headers=session_headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
    except Exception:
        pass

    return session_headers, server_info if isinstance(server_info, dict) else None, None


def discover_mcp_tools(
    url: str,
    *,
    token: str = "",
    mode: str = "local",
    timeout: float = 12.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Connect to a Streamable HTTP MCP endpoint and return its live discovered tools."""
    checked_url = validate_mcp_url(url, mode=mode, check_dns=(transport is None))
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "User-Agent": "SeedReflections-MCP-Client/2.0",
    }
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"

    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, transport=transport) as client:
            session_headers, server_info, failure = _mcp_handshake(client, checked_url, headers)
            if failure is not None:
                return failure

            list_resp = client.post(
                checked_url,
                headers=session_headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            if list_resp.status_code in {401, 403}:
                return {
                    "status": "needs_auth",
                    "tools": [],
                    "error": f"Authentication required (HTTP {list_resp.status_code}) when listing tools.",
                }
            if list_resp.status_code >= 400:
                return {
                    "status": "error",
                    "tools": [],
                    "error": f"Remote MCP server returned HTTP {list_resp.status_code} on tools/list.",
                }
            list_body = _parse_mcp_response(list_resp) or {}
            if isinstance(list_body.get("error"), dict):
                return {
                    "status": "error",
                    "tools": [],
                    "error": str(list_body["error"].get("message") or "tools/list failed")[:240],
                }
            raw_tools = (list_body.get("result") or {}).get("tools") if isinstance(list_body.get("result"), dict) else []
            tools = []
            if isinstance(raw_tools, list):
                for item in raw_tools[:MAX_TOOLS_PER_SERVER]:
                    clean = _sanitize_tool(item)
                    if clean:
                        tools.append(clean)
            return {
                "status": "connected",
                "tools": tools,
                "error": "",
                "server_info": server_info or {},
            }
    except httpx.TimeoutException:
        return {"status": "error", "tools": [], "error": "Timed out connecting to remote MCP server."}
    except httpx.RequestError as exc:
        return {"status": "error", "tools": [], "error": f"Could not reach MCP server: {str(exc)[:180]}"}
    except ValueError as exc:
        return {"status": "error", "tools": [], "error": str(exc)[:240]}


def _row_to_public(row: sqlite3.Row) -> dict[str, Any]:
    try:
        tools = json.loads(row["tools_json"] or "[]")
        if not isinstance(tools, list):
            tools = []
    except ValueError:
        tools = []
    cred = secret_store.credential_status(row["workspace_id"], _cred_provider(row["id"]))
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "url": row["url"],
        "preset_id": row["preset_id"],
        "category": row["category"],
        "description": row["description"],
        "enabled": bool(row["enabled"]),
        "status": row["last_status"],
        "last_error": row["last_error"],
        "tools": tools,
        "tool_count": len(tools),
        "has_token": bool(cred.get("credential_configured")),
        "token_hint": str(cred.get("key_hint") or ""),
        "last_checked_at": row["last_checked_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_catalog() -> list[dict[str, Any]]:
    return [dict(p) for p in MCP_CATALOG_PRESETS]


def list_servers(workspace_id: str) -> list[dict[str, Any]]:
    initialize()
    with _connect() as db:
        rows = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? ORDER BY created_at DESC",
            (workspace_id,),
        ).fetchall()
    return [_row_to_public(r) for r in rows]


def get_server(workspace_id: str, server_id: str) -> dict[str, Any] | None:
    initialize()
    with _connect() as db:
        row = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).fetchone()
    return _row_to_public(row) if row else None


def add_server(
    workspace_id: str,
    *,
    name: str,
    url: str,
    token: str = "",
    preset_id: str = "",
    category: str = "",
    description: str = "",
    mode: str = "local",
    test_connection: bool = True,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    initialize()
    preset = _PRESET_BY_ID.get((preset_id or "").strip(), {})
    clean_name = (name or preset.get("name") or "").strip()[:80]
    if not clean_name:
        raise ValueError("Tool server name is required.")
    checked_url = validate_mcp_url(url or preset.get("url") or "", mode=mode, check_dns=(transport is None))
    clean_cat = (category or preset.get("category") or "Custom").strip()[:40]
    clean_desc = (description or preset.get("description") or "").strip()[:240]
    clean_preset = preset.get("id", "")

    with _connect() as db:
        count_row = db.execute(
            "SELECT COUNT(*) AS c FROM workspace_mcp_servers WHERE workspace_id=?",
            (workspace_id,),
        ).fetchone()
        if count_row and int(count_row["c"]) >= MAX_MCP_SERVERS_PER_WORKSPACE:
            raise ValueError(f"Maximum of {MAX_MCP_SERVERS_PER_WORKSPACE} MCP tool servers per workspace reached.")

    server_id = f"mcp_{uuid.uuid4().hex[:12]}"
    slug = _make_slug(clean_name, server_id)
    now = _now()

    clean_token = (token or "").strip()
    if clean_token:
        secret_store.set_credential(workspace_id, _cred_provider(server_id), clean_token, deployment_mode=mode)

    status = "configured"
    last_error = ""
    tools: list[dict[str, Any]] = []
    last_checked: str | None = None

    if test_connection:
        probe = discover_mcp_tools(checked_url, token=clean_token, mode=mode, transport=transport)
        status = probe["status"]
        last_error = probe.get("error") or ""
        tools = probe.get("tools") or []
        last_checked = now

    with _connect() as db:
        db.execute(
            """INSERT INTO workspace_mcp_servers(
                id, workspace_id, slug, name, url, preset_id, category, description,
                enabled, last_status, last_error, tools_json, last_checked_at, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,1,?,?,?,?,?,?)""",
            (
                server_id,
                workspace_id,
                slug,
                clean_name,
                checked_url,
                clean_preset,
                clean_cat,
                clean_desc,
                status,
                last_error,
                json.dumps(tools, ensure_ascii=False),
                last_checked,
                now,
                now,
            ),
        )
        row = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).fetchone()
    return _row_to_public(row)


def refresh_server(
    workspace_id: str,
    server_id: str,
    *,
    mode: str = "local",
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any] | None:
    initialize()
    with _connect() as db:
        row = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).fetchone()
    if not row:
        return None
    token = secret_store.get_credential(workspace_id, _cred_provider(server_id))
    probe = discover_mcp_tools(row["url"], token=token, mode=mode, transport=transport)
    now = _now()
    with _connect() as db:
        db.execute(
            """UPDATE workspace_mcp_servers
               SET last_status=?, last_error=?, tools_json=?, last_checked_at=?, updated_at=?
               WHERE workspace_id=? AND id=?""",
            (
                probe["status"],
                probe.get("error") or "",
                json.dumps(probe.get("tools") or [], ensure_ascii=False),
                now,
                now,
                workspace_id,
                server_id,
            ),
        )
        updated = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).fetchone()
    return _row_to_public(updated) if updated else None


def update_server(
    workspace_id: str,
    server_id: str,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    token: str | None = None,
    clear_token: bool = False,
    mode: str = "local",
) -> dict[str, Any] | None:
    initialize()
    with _connect() as db:
        row = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).fetchone()
        if not row:
            return None
        new_name = row["name"]
        if name is not None:
            cleaned = name.strip()[:80]
            if not cleaned:
                raise ValueError("Tool server name cannot be empty.")
            new_name = cleaned
        new_enabled = row["enabled"] if enabled is None else (1 if enabled else 0)
        if clear_token:
            secret_store.delete_credential(workspace_id, _cred_provider(server_id))
        elif token is not None and token.strip():
            secret_store.set_credential(workspace_id, _cred_provider(server_id), token.strip(), deployment_mode=mode)
        db.execute(
            """UPDATE workspace_mcp_servers
               SET name=?, enabled=?, updated_at=?
               WHERE workspace_id=? AND id=?""",
            (new_name, new_enabled, _now(), workspace_id, server_id),
        )
        updated = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).fetchone()
    return _row_to_public(updated) if updated else None


def delete_server(workspace_id: str, server_id: str) -> bool:
    initialize()
    with _connect() as db:
        changed = db.execute(
            "DELETE FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).rowcount
    if changed:
        secret_store.delete_credential(workspace_id, _cred_provider(server_id))
    return bool(changed)


def build_workspace_mcp_tools(
    workspace_id: str,
    *,
    max_tools: int = MAX_ACTIVE_MCP_TOOLS,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]], list[str]]:
    """Return (tools_spec, dispatch_map, active_server_names) for enabled connected MCP servers."""
    servers = list_servers(workspace_id)
    specs: list[dict[str, Any]] = []
    dispatch: dict[str, dict[str, str]] = {}
    server_names: list[str] = []

    for srv in servers:
        if not srv["enabled"] or not srv["tools"]:
            continue
        added_for_server = False
        slug = _TOOL_SAFE_RE.sub("_", srv["slug"]).strip("_")[:20] or "mcp"
        for tool in srv["tools"]:
            if len(specs) >= max_tools:
                break
            raw_tool_name = str(tool.get("name") or "").strip()
            if not raw_tool_name:
                continue
            safe_tool = _TOOL_SAFE_RE.sub("_", raw_tool_name).strip("_")[:34] or "tool"
            namespaced = f"mcp__{slug}__{safe_tool}"[:64]
            if namespaced in dispatch:
                continue
            specs.append(
                {
                    "name": namespaced,
                    "description": f"[{srv['name']}] {tool.get('description') or raw_tool_name}"[:350],
                    "inputSchema": tool.get("inputSchema") or {"type": "object", "properties": {}},
                }
            )
            dispatch[namespaced] = {
                "server_id": srv["id"],
                "server_name": srv["name"],
                "remote_tool_name": raw_tool_name,
            }
            added_for_server = True
        if added_for_server:
            server_names.append(srv["name"])
        if len(specs) >= max_tools:
            break

    return specs, dispatch, server_names


def call_mcp_tool(
    workspace_id: str,
    server_id: str,
    remote_tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    mode: str = "local",
    timeout: float = 20.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Execute a tool on an enabled workspace-owned remote MCP server."""
    initialize()
    with _connect() as db:
        row = db.execute(
            "SELECT * FROM workspace_mcp_servers WHERE workspace_id=? AND id=?",
            (workspace_id, server_id),
        ).fetchone()
    if not row:
        return {"error": "MCP tool server not found in this workspace."}
    if not row["enabled"]:
        return {"error": f"MCP tool server '{row['name']}' is paused."}

    try:
        checked_url = validate_mcp_url(row["url"], mode=mode, check_dns=(transport is None))
    except ValueError as exc:
        return {"error": str(exc)}

    token = secret_store.get_credential(workspace_id, _cred_provider(server_id))
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "User-Agent": "SeedReflections-MCP-Client/2.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, transport=transport) as client:
            session_headers, _info, failure = _mcp_handshake(client, checked_url, headers)
            if failure is not None:
                return {"error": failure.get("error") or "MCP handshake failed"}

            call_resp = client.post(
                checked_url,
                headers=session_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": remote_tool_name,
                        "arguments": arguments if isinstance(arguments, dict) else {},
                    },
                },
            )
            if call_resp.status_code in {401, 403}:
                return {"error": f"MCP server '{row['name']}' rejected credentials (HTTP {call_resp.status_code})."}
            if call_resp.status_code >= 400:
                return {"error": f"MCP server '{row['name']}' returned HTTP {call_resp.status_code}."}
            body = _parse_mcp_response(call_resp) or {}
            if isinstance(body.get("error"), dict):
                return {"error": str(body["error"].get("message") or "Remote MCP tool error")[:300]}
            result = body.get("result")
            if not isinstance(result, dict):
                return {"server": row["name"], "tool": remote_tool_name, "content": str(result)[:MAX_MCP_RESULT_CHARS]}
            blocks = result.get("content")
            rendered_parts: list[str] = []
            if isinstance(blocks, list):
                for b in blocks:
                    if isinstance(b, dict) and b.get("type") == "text":
                        rendered_parts.append(str(b.get("text") or ""))
                    elif isinstance(b, dict):
                        rendered_parts.append(json.dumps(b, ensure_ascii=False))
                    else:
                        rendered_parts.append(str(b))
            text_out = "\n".join(rendered_parts).strip() if rendered_parts else json.dumps(result, ensure_ascii=False)
            text_out = text_out[:MAX_MCP_RESULT_CHARS]
            if result.get("isError"):
                return {"error": text_out or f"Tool '{remote_tool_name}' reported an error."}
            return {
                "server": row["name"],
                "tool": remote_tool_name,
                "content": text_out,
            }
    except httpx.TimeoutException:
        return {"error": f"MCP tool '{remote_tool_name}' on '{row['name']}' timed out."}
    except httpx.RequestError as exc:
        return {"error": f"Network error calling '{row['name']}': {str(exc)[:180]}"}
    except ValueError as exc:
        return {"error": str(exc)[:240]}
