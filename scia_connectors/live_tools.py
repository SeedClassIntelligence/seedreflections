"""Read-only live external tools for connected Workspace OAuth/PAT connectors.

Every tool in this module is strictly read-only, scoped to the authenticated
workspace's encrypted credential in secret_store, and returns sanitized JSON
payloads for Workspace Agent tool calls or REST inspection endpoints.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import re
import urllib.parse
from typing import Any, Callable

import httpx

import secret_store
from scia_connectors.providers import (
    _google_calendar_client_id,
    _google_calendar_client_secret,
    _google_drive_client_id,
    _google_drive_client_secret,
)

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
HttpGetFn = Callable[[str, dict[str, str], dict[str, Any] | None], tuple[int, Any]]


def _default_http_get(url: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> tuple[int, Any]:
    with httpx.Client(timeout=20.0) as client:
        resp = client.get(url, headers=headers, params=params)
    try:
        body: Any = resp.json() if resp.content else {}
    except Exception:
        body = {"text": resp.text[:1000]}
    return resp.status_code, body


def get_connector_bundle(workspace_id: str, provider_id: str) -> dict[str, Any] | None:
    raw = secret_store.get_credential(workspace_id, f"oauth:{provider_id}")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and str(parsed.get("access_token") or "").strip():
            return parsed
    except Exception:
        return None
    return None


def _refresh_google_token(workspace_id: str, provider_id: str, bundle: dict[str, Any], *, deployment_mode: str = "local") -> str | None:
    refresh_token = str(bundle.get("refresh_token") or "").strip()
    if not refresh_token:
        return None
    if provider_id == "google_calendar":
        cid, csec = _google_calendar_client_id(), _google_calendar_client_secret()
    else:
        cid, csec = _google_drive_client_id(), _google_drive_client_secret()
    if not cid or not csec:
        return None
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": cid,
                    "client_secret": csec,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
                headers={"Accept": "application/json"},
            )
        if resp.status_code >= 400:
            return None
        payload = resp.json()
        new_token = str(payload.get("access_token") or "").strip()
        if not new_token:
            return None
        updated = dict(bundle)
        updated["access_token"] = new_token
        secret_store.set_credential(
            workspace_id,
            f"oauth:{provider_id}",
            json.dumps(updated, separators=(",", ":")),
            deployment_mode=deployment_mode,
        )
        return new_token
    except Exception:
        return None


def _github_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "SeedReflections-Workspace/2.0",
    }


def github_list_repos(
    workspace_id: str,
    *,
    query: str = "",
    limit: int = 20,
    http_get: HttpGetFn | None = None,
) -> dict[str, Any]:
    bundle = get_connector_bundle(workspace_id, "github")
    if not bundle:
        return {"error": "GitHub is not connected in this workspace. Connect it under Workspace Tools first."}
    getter = http_get or _default_http_get
    safe_limit = min(30, max(1, int(limit or 20)))
    status, data = getter(
        "https://api.github.com/user/repos",
        _github_headers(str(bundle["access_token"])),
        {"sort": "updated", "per_page": 50, "affiliation": "owner,collaborator,organization_member"},
    )
    if status >= 400 or not isinstance(data, list):
        return {"error": f"GitHub repository lookup failed (HTTP {status})."}
    q = (query or "").strip().lower()
    repos = []
    for item in data:
        if not isinstance(item, dict):
            continue
        full_name = str(item.get("full_name") or "")
        desc = str(item.get("description") or "")
        lang = str(item.get("language") or "")
        if q and q not in full_name.lower() and q not in desc.lower() and q not in lang.lower():
            continue
        repos.append(
            {
                "full_name": full_name,
                "private": bool(item.get("private")),
                "description": desc[:200],
                "language": lang,
                "default_branch": str(item.get("default_branch") or "main"),
                "open_issues_count": int(item.get("open_issues_count") or 0),
                "updated_at": str(item.get("updated_at") or "")[:19],
                "html_url": str(item.get("html_url") or ""),
            }
        )
        if len(repos) >= safe_limit:
            break
    return {
        "provider": "github",
        "query": query,
        "count": len(repos),
        "repositories": repos,
    }


def github_read_file(
    workspace_id: str,
    *,
    repo: str,
    path: str = "",
    ref: str = "",
    max_chars: int = 24000,
    http_get: HttpGetFn | None = None,
) -> dict[str, Any]:
    bundle = get_connector_bundle(workspace_id, "github")
    if not bundle:
        return {"error": "GitHub is not connected in this workspace. Connect it under Workspace Tools first."}
    clean_repo = (repo or "").strip().strip("/")
    if not REPO_RE.match(clean_repo):
        return {"error": "Invalid repository format. Expected 'owner/repo'."}
    clean_path = (path or "").strip().lstrip("/")
    if ".." in clean_path.split("/"):
        return {"error": "Path traversal ('..') is not allowed."}
    encoded_path = "/".join(urllib.parse.quote(seg, safe="") for seg in clean_path.split("/") if seg)
    url = f"https://api.github.com/repos/{clean_repo}/contents" + (f"/{encoded_path}" if encoded_path else "")
    params = {"ref": ref.strip()} if (ref or "").strip() else None
    getter = http_get or _default_http_get
    status, data = getter(url, _github_headers(str(bundle["access_token"])), params)
    if status == 404:
        return {"error": f"Path '{clean_path or '/'}' was not found in {clean_repo}."}
    if status >= 400:
        return {"error": f"GitHub read failed (HTTP {status})."}
    if isinstance(data, list):
        entries = [
            {
                "name": str(entry.get("name") or ""),
                "path": str(entry.get("path") or ""),
                "type": str(entry.get("type") or "file"),
                "size": int(entry.get("size") or 0),
            }
            for entry in data[:80]
            if isinstance(entry, dict)
        ]
        return {
            "provider": "github",
            "repo": clean_repo,
            "path": clean_path or "/",
            "kind": "directory",
            "count": len(entries),
            "entries": entries,
        }
    if not isinstance(data, dict):
        return {"error": "Unexpected response from GitHub contents API."}
    encoding = str(data.get("encoding") or "").lower()
    raw_content = str(data.get("content") or "")
    if encoding != "base64":
        return {
            "provider": "github",
            "repo": clean_repo,
            "path": clean_path,
            "kind": "file",
            "size": int(data.get("size") or 0),
            "error": "File is too large or not returned as base64 text by the GitHub Contents API.",
        }
    try:
        decoded_bytes = base64.b64decode(raw_content)
    except Exception:
        return {"error": "Could not decode file content from GitHub."}
    if b"\x00" in decoded_bytes[:4096]:
        return {
            "provider": "github",
            "repo": clean_repo,
            "path": clean_path,
            "kind": "binary",
            "size": len(decoded_bytes),
            "error": "Binary file skipped (text files only).",
        }
    text = decoded_bytes.decode("utf-8", errors="replace")
    safe_max = min(32000, max(500, int(max_chars or 24000)))
    truncated = len(text) > safe_max
    return {
        "provider": "github",
        "repo": clean_repo,
        "path": str(data.get("path") or clean_path),
        "kind": "file",
        "sha": str(data.get("sha") or "")[:12],
        "size": int(data.get("size") or len(decoded_bytes)),
        "truncated": truncated,
        "html_url": str(data.get("html_url") or ""),
        "content": text[:safe_max],
    }


def github_list_issues(
    workspace_id: str,
    *,
    repo: str,
    state: str = "open",
    limit: int = 20,
    http_get: HttpGetFn | None = None,
) -> dict[str, Any]:
    bundle = get_connector_bundle(workspace_id, "github")
    if not bundle:
        return {"error": "GitHub is not connected in this workspace. Connect it under Workspace Tools first."}
    clean_repo = (repo or "").strip().strip("/")
    if not REPO_RE.match(clean_repo):
        return {"error": "Invalid repository format. Expected 'owner/repo'."}
    clean_state = state if state in {"open", "closed", "all"} else "open"
    safe_limit = min(30, max(1, int(limit or 20)))
    getter = http_get or _default_http_get
    status, data = getter(
        f"https://api.github.com/repos/{clean_repo}/issues",
        _github_headers(str(bundle["access_token"])),
        {"state": clean_state, "per_page": safe_limit},
    )
    if status >= 400 or not isinstance(data, list):
        return {"error": f"GitHub issues lookup failed (HTTP {status})."}
    items = []
    for item in data[:safe_limit]:
        if not isinstance(item, dict):
            continue
        labels = [str(lb.get("name") or "") for lb in (item.get("labels") or []) if isinstance(lb, dict) and lb.get("name")]
        items.append(
            {
                "number": int(item.get("number") or 0),
                "title": str(item.get("title") or ""),
                "state": str(item.get("state") or clean_state),
                "is_pull_request": bool(item.get("pull_request")),
                "author": str((item.get("user") or {}).get("login") or ""),
                "labels": labels,
                "updated_at": str(item.get("updated_at") or "")[:19],
                "html_url": str(item.get("html_url") or ""),
                "body_preview": str(item.get("body") or "").strip()[:360],
            }
        )
    return {
        "provider": "github",
        "repo": clean_repo,
        "state": clean_state,
        "count": len(items),
        "items": items,
    }


def _google_get_with_refresh(
    workspace_id: str,
    provider_id: str,
    url: str,
    params: dict[str, Any],
    *,
    deployment_mode: str = "local",
    http_get: HttpGetFn | None = None,
) -> tuple[int, Any] | dict[str, str]:
    bundle = get_connector_bundle(workspace_id, provider_id)
    if not bundle:
        label = "Google Calendar" if provider_id == "google_calendar" else "Google Drive"
        return {"error": f"{label} is not connected in this workspace. Connect it under Workspace Tools first."}
    getter = http_get or _default_http_get
    token = str(bundle["access_token"])
    status, data = getter(url, {"Authorization": f"Bearer {token}", "Accept": "application/json"}, params)
    if status == 401 and http_get is None:
        refreshed = _refresh_google_token(workspace_id, provider_id, bundle, deployment_mode=deployment_mode)
        if refreshed:
            status, data = getter(url, {"Authorization": f"Bearer {refreshed}", "Accept": "application/json"}, params)
    return status, data


def calendar_list_events(
    workspace_id: str,
    *,
    days_back: int = 7,
    days_ahead: int = 14,
    query: str = "",
    limit: int = 25,
    deployment_mode: str = "local",
    http_get: HttpGetFn | None = None,
) -> dict[str, Any]:
    back = min(90, max(0, int(days_back if days_back is not None else 7)))
    ahead = min(180, max(1, int(days_ahead if days_ahead is not None else 14)))
    safe_limit = min(50, max(1, int(limit or 25)))
    now = dt.datetime.now(dt.timezone.utc)
    params: dict[str, Any] = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "timeMin": (now - dt.timedelta(days=back)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "timeMax": (now + dt.timedelta(days=ahead)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "maxResults": safe_limit,
    }
    if (query or "").strip():
        params["q"] = query.strip()
    res = _google_get_with_refresh(
        workspace_id,
        "google_calendar",
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        params,
        deployment_mode=deployment_mode,
        http_get=http_get,
    )
    if isinstance(res, dict):
        return res
    status, data = res
    if status >= 400 or not isinstance(data, dict):
        return {"error": f"Google Calendar lookup failed (HTTP {status})."}
    events = []
    for ev in (data.get("items") or [])[:safe_limit]:
        if not isinstance(ev, dict):
            continue
        start_obj = ev.get("start") or {}
        end_obj = ev.get("end") or {}
        events.append(
            {
                "id": str(ev.get("id") or ""),
                "summary": str(ev.get("summary") or "(No title)"),
                "start": str(start_obj.get("dateTime") or start_obj.get("date") or ""),
                "end": str(end_obj.get("dateTime") or end_obj.get("date") or ""),
                "location": str(ev.get("location") or ""),
                "organizer": str((ev.get("organizer") or {}).get("email") or ""),
                "attendee_count": len(ev.get("attendees") or []),
                "status": str(ev.get("status") or ""),
                "html_link": str(ev.get("htmlLink") or ""),
                "description_preview": str(ev.get("description") or "").strip()[:280],
            }
        )
    return {
        "provider": "google_calendar",
        "window": {"days_back": back, "days_ahead": ahead},
        "query": query,
        "count": len(events),
        "events": events,
    }


def drive_search_files(
    workspace_id: str,
    *,
    query: str = "",
    limit: int = 20,
    deployment_mode: str = "local",
    http_get: HttpGetFn | None = None,
) -> dict[str, Any]:
    safe_limit = min(30, max(1, int(limit or 20)))
    q_parts = ["trashed = false"]
    cleaned = (query or "").strip()
    if cleaned:
        escaped = cleaned.replace("\\", "\\\\").replace("'", "\\'")
        q_parts.append(f"name contains '{escaped}'")
    params = {
        "q": " and ".join(q_parts),
        "orderBy": "modifiedTime desc",
        "pageSize": safe_limit,
        "fields": "files(id,name,mimeType,modifiedTime,size,webViewLink)",
    }
    res = _google_get_with_refresh(
        workspace_id,
        "google_drive",
        "https://www.googleapis.com/drive/v3/files",
        params,
        deployment_mode=deployment_mode,
        http_get=http_get,
    )
    if isinstance(res, dict):
        return res
    status, data = res
    if status >= 400 or not isinstance(data, dict):
        return {"error": f"Google Drive lookup failed (HTTP {status})."}
    files = []
    for f in (data.get("files") or [])[:safe_limit]:
        if not isinstance(f, dict):
            continue
        files.append(
            {
                "id": str(f.get("id") or ""),
                "name": str(f.get("name") or ""),
                "mime_type": str(f.get("mimeType") or ""),
                "modified_time": str(f.get("modifiedTime") or ""),
                "size": int(f.get("size") or 0) if str(f.get("size") or "").isdigit() else None,
                "web_view_link": str(f.get("webViewLink") or ""),
            }
        )
    return {
        "provider": "google_drive",
        "query": query,
        "count": len(files),
        "files": files,
    }


GITHUB_TOOL_SPECS = [
    {
        "name": "github_list_repos",
        "description": "List the user's connected GitHub repositories (read-only), optionally filtered by name, language, or description.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional substring filter on repo name, language, or description."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 20},
            },
        },
    },
    {
        "name": "github_read_file",
        "description": "Read a text file or list a directory inside a connected GitHub repository (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository in 'owner/repo' format."},
                "path": {"type": "string", "description": "File or directory path inside the repo (empty string lists repo root).", "default": ""},
                "ref": {"type": "string", "description": "Optional branch, tag, or commit SHA."},
            },
            "required": ["repo"],
        },
    },
    {
        "name": "github_list_issues",
        "description": "List issues and pull requests for a connected GitHub repository (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository in 'owner/repo' format."},
                "state": {"type": "string", "enum": ["open", "closed", "all"], "default": "open"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 20},
            },
            "required": ["repo"],
        },
    },
]

CALENDAR_TOOL_SPECS = [
    {
        "name": "calendar_list_events",
        "description": "List events from the user's connected Google Calendar (read-only) within a date window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days_back": {"type": "integer", "minimum": 0, "maximum": 90, "default": 7},
                "days_ahead": {"type": "integer", "minimum": 1, "maximum": 180, "default": 14},
                "query": {"type": "string", "description": "Optional search keyword for event titles or descriptions."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 25},
            },
        },
    },
]

DRIVE_TOOL_SPECS = [
    {
        "name": "drive_search_files",
        "description": "Search recently modified files in the user's connected Google Drive (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Optional filename keyword filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30, "default": 20},
            },
        },
    },
]


def build_workspace_connector_tools(
    runtime: Any,
    workspace_id: str,
    *,
    http_get: HttpGetFn | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Callable[[dict[str, Any]], dict[str, Any]]], list[str]]:
    """Return active read-only tool specs and dispatchers for connected external providers."""
    specs: list[dict[str, Any]] = []
    dispatch: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}
    connected_names: list[str] = []
    connectors = getattr(runtime, "connectors", None) or {}
    state_store = getattr(runtime, "oauth_state_store", None)
    mode = getattr(runtime, "mode", "local")
    if not state_store:
        return specs, dispatch, connected_names

    gh = connectors.get("github")
    if gh and gh.probe(state_store, workspace_id).status == "connected":
        connected_names.append("GitHub (read-only)")
        specs.extend(GITHUB_TOOL_SPECS)
        dispatch["github_list_repos"] = lambda a: github_list_repos(
            workspace_id, query=str(a.get("query") or ""), limit=int(a.get("limit") or 20), http_get=http_get
        )
        dispatch["github_read_file"] = lambda a: github_read_file(
            workspace_id,
            repo=str(a.get("repo") or ""),
            path=str(a.get("path") or ""),
            ref=str(a.get("ref") or ""),
            http_get=http_get,
        )
        dispatch["github_list_issues"] = lambda a: github_list_issues(
            workspace_id,
            repo=str(a.get("repo") or ""),
            state=str(a.get("state") or "open"),
            limit=int(a.get("limit") or 20),
            http_get=http_get,
        )

    cal = connectors.get("google_calendar")
    if cal and cal.probe(state_store, workspace_id).status == "connected":
        connected_names.append("Google Calendar (read-only)")
        specs.extend(CALENDAR_TOOL_SPECS)
        dispatch["calendar_list_events"] = lambda a: calendar_list_events(
            workspace_id,
            days_back=int(a["days_back"]) if a.get("days_back") is not None else 7,
            days_ahead=int(a["days_ahead"]) if a.get("days_ahead") is not None else 14,
            query=str(a.get("query") or ""),
            limit=int(a.get("limit") or 25),
            deployment_mode=mode,
            http_get=http_get,
        )

    drv = connectors.get("google_drive")
    if drv and drv.probe(state_store, workspace_id).status == "connected":
        connected_names.append("Google Drive (read-only)")
        specs.extend(DRIVE_TOOL_SPECS)
        dispatch["drive_search_files"] = lambda a: drive_search_files(
            workspace_id,
            query=str(a.get("query") or ""),
            limit=int(a.get("limit") or 20),
            deployment_mode=mode,
            http_get=http_get,
        )

    return specs, dispatch, connected_names
