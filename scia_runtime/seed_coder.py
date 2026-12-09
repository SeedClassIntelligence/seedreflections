#!/usr/bin/env python3
"""SeedCoder — First-party MIT Local Repo Coding Companion for SeedReflections.

Runs strictly inside an authorized local project folder (`project_dir`) using
Python's standard library only (zero pip installs required), so it works BOTH
as an embedded `RuntimeAdapter` inside `scia_runtime.worker_cli` AND as a
standalone 1-click downloadable companion (`seed_coder_worker.py`).

Security invariants:
  1. Every file path is resolved and confined strictly inside `project_dir`.
     Traversal (`..`), out-of-tree symlinks, and secret files (`.env`, `*.pem`,
     `*.key`, `id_rsa*`) are unconditionally blocked.
  2. Read-only inspection tools (`list_files`, `read_file`, `search_files`,
     `git_status`, `git_diff`) run inside `project_dir` and report live progress.
  3. Every mutating or shell tool (`write_file`, `edit_file`, `run_command`)
     ALWAYS pauses and sends a Permission Card (with exact file diff preview or
     exact command) to SeedReflections Workspace and waits for explicit human
     Allow/Deny before touching disk or spawning a subprocess.
  4. Spawned shell commands run with a sanitized environment stripped of host
     API keys and cloud credentials, with a hard timeout and destructive-command
     blocklist.
"""
from __future__ import annotations

import argparse
import difflib
import fnmatch
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

VERSION = "1.0.0"

# Guarded import so this file works both inside the SeedReflections repo AND
# standalone inside the downloadable companion ZIP without scia_runtime installed.
try:
    from scia_runtime.base import (
        PermissionCallback,
        PermissionPrompt,
        TaskRequest,
        TaskResult,
        sanitized_subprocess_env,
    )
except ImportError:
    SENSITIVE_ENV_PREFIXES = (
        "OPENAI_", "ANTHROPIC_", "GEMINI_", "GOOGLE_", "AWS_", "AZURE_", "STRIPE_",
        "SEED_REFLECTIONS_CREDENTIAL_", "SEED_SIGNATURE_", "SEEDBRIDGE_", "ADMIN_PASSWORD",
        "GH_TOKEN", "GITHUB_TOKEN", "OPENROUTER_",
    )

    def sanitized_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
        clean: dict[str, str] = {}
        for k, v in os.environ.items():
            upper = k.upper()
            if any(upper.startswith(p) for p in SENSITIVE_ENV_PREFIXES):
                continue
            if upper in {"PATH", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL", "PATHEXT"}:
                clean[k] = v
        if extra:
            clean.update({str(k): str(v) for k, v in extra.items()})
        return clean

    @dataclass(frozen=True)
    class PermissionPrompt:
        request_id: str
        tool: str
        target: str
        summary: str

    @dataclass(frozen=True)
    class TaskRequest:
        job_id: str
        workspace_id: str
        conversation_id: str
        prompt: str
        runner: str
        capability_scope: str
        mcp_url: str
        mcp_bearer_token: str
        model_provider: str = "server_proxy"
        model_id: str = "auto"
        model_base_url: str = ""
        project_dir: Path | None = None
        profile_id: str = "repo_engineer"
        workspace_path: str = ""
        project_id: str | None = None
        device_token: str = ""
        server_url: str = ""

    @dataclass(frozen=True)
    class TaskResult:
        draft_text: str
        source_message: int | None = None
        quote: str = ""
        tool_calls: list[dict[str, Any]] = field(default_factory=list)
        runner_version: str = f"seed_coder/{VERSION}"
        diff_text: str = ""
        changed_files: list[str] = field(default_factory=list)
        command_results: list[dict[str, Any]] = field(default_factory=list)

    PermissionCallback = Callable[[PermissionPrompt], bool]


SKIP_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build", ".next", ".turbo", "target",
})

BLOCKED_FILENAME_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*",
    "credentials.json", "service-account*.json", "*secret*key*", ".seedbridge*", ".seedcoder*",
)

DANGEROUS_CMD_PATTERNS = (
    re.compile(r"(?:^|\s|;|&|\|)rm\s+-r?f\s+(?:/|~|\$HOME|C:\\)", re.IGNORECASE),
    re.compile(r"(?:^|\s|;|&|\|)(?:format|mkfs|fdisk|diskpart|shutdown|reboot|halt)\b", re.IGNORECASE),
    re.compile(r"(?:^|\s|;|&|\|)del\s+/[sqf]+.*(?:C:\\|Windows|System32)", re.IGNORECASE),
    re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;", re.IGNORECASE),
)

MAX_READ_BYTES = 24_000
MAX_WRITE_BYTES = 250_000
MAX_AGENT_STEPS = 16
CMD_TIMEOUT_SECONDS = 60

SYSTEM_PROMPT = (
    "You are SeedCoder, the SeedReflections Local Repo Coding Companion working strictly inside "
    "the user's authorized local project directory.\n"
    "Rules:\n"
    "1. Always inspect the repo structure and read target files BEFORE proposing any edit.\n"
    "2. Keep edits minimal, clean, and surgical. Prefer `edit_file` for targeted changes and `write_file` for new files.\n"
    "3. Every `write_file`, `edit_file`, and `run_command` call automatically pauses to show the user an interactive "
    "Permission Card with your diff or command, so always pass a clear, honest `summary`.\n"
    "4. After editing code, run relevant verification tests or checks with `run_command` when helpful.\n"
    "5. Never attempt to access paths outside the authorized project directory or read secret files (.env, keys).\n"
    "6. When finished, return a concise, factual Markdown summary listing: (a) what you changed, "
    "(b) exact files modified/created, and (c) exact verification commands & results."
)

SEED_CODER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files inside the authorized project directory (read-only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative directory path (default '.')"},
                    "max_depth": {"type": "integer", "description": "Max folder depth (1-5, default 3)"},
                    "glob": {"type": "string", "description": "Optional filename glob filter (e.g. '*.py')"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read lines from a file inside the authorized project directory (read-only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path inside the repo"},
                    "start_line": {"type": "integer", "description": "1-based start line (default 1)"},
                    "end_line": {"type": "integer", "description": "1-based end line inclusive (default 250)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search for a text or regex pattern across text files in the project (read-only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Substring or regex pattern to find"},
                    "path": {"type": "string", "description": "Relative subdirectory to search (default '.')"},
                    "file_glob": {"type": "string", "description": "Optional filename glob filter (default '*')"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_status",
            "description": "Show `git status --short` and current branch inside the project folder (read-only).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "Show current unstaged `git diff` inside the project folder (read-only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Optional relative file path"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact substring in an existing file. Pauses for user Permission Card approval before writing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to the existing file"},
                    "old_text": {"type": "string", "description": "Exact existing text to replace"},
                    "new_text": {"type": "string", "description": "Replacement text"},
                    "summary": {"type": "string", "description": "Short human explanation shown on the Permission Card"},
                },
                "required": ["path", "old_text", "new_text", "summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file inside the project directory. Pauses for user Permission Card approval before writing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path for the file"},
                    "content": {"type": "string", "description": "Complete file contents"},
                    "summary": {"type": "string", "description": "Short human explanation shown on the Permission Card"},
                },
                "required": ["path", "content", "summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command (e.g. pytest, npm test, git log) inside the project directory. Pauses for user Permission Card approval before running.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Exact command to run"},
                    "summary": {"type": "string", "description": "Short explanation of why this command should run"},
                },
                "required": ["command", "summary"],
            },
        },
    },
]


def _is_blocked_secret_path(rel_path: Path) -> bool:
    parts = [p.lower() for p in rel_path.parts]
    if ".git" in parts and any(p in {"config", "credentials", "hooks"} for p in parts):
        return True
    name = rel_path.name.lower()
    for pat in BLOCKED_FILENAME_PATTERNS:
        if fnmatch.fnmatch(name, pat.lower()):
            return True
    return False


def safe_repo_path(repo_root: Path, raw_path: str, *, allow_root: bool = False) -> tuple[Path, str]:
    """Resolve `raw_path` strictly inside `repo_root`, blocking traversal, escaping symlinks, and secrets."""
    root = repo_root.resolve()
    raw = str(raw_path or "").strip()
    if not raw or raw in {".", "./"}:
        if allow_root:
            return root, "."
        raise ValueError("A relative file path inside the project folder is required.")
    candidate = Path(raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (root / candidate).resolve()
    try:
        common = os.path.commonpath([str(root), str(resolved)])
    except ValueError:
        raise ValueError(f"Path '{raw}' is outside the authorized project directory.") from None
    if common != str(root):
        raise ValueError(f"Path '{raw}' escapes the authorized project directory.")
    rel = resolved.relative_to(root)
    if str(rel) == "." and not allow_root:
        raise ValueError("Target path must point to a file inside the project directory.")
    if str(rel) != "." and _is_blocked_secret_path(rel):
        raise ValueError(f"Access to sensitive file '{rel.as_posix()}' is blocked by SeedCoder sandbox policy.")
    return resolved, rel.as_posix() if str(rel) != "." else "."


def _check_safe_command(command: str) -> str:
    cmd = str(command or "").strip()
    if not cmd or len(cmd) > 1000:
        raise ValueError("Command must be between 1 and 1000 characters.")
    for pat in DANGEROUS_CMD_PATTERNS:
        if pat.search(cmd):
            raise ValueError("Command matched SeedCoder's destructive-command safety blocklist.")
    return cmd


def _make_unified_diff(rel_path: str, before: str, after: str, max_chars: int = 2400) -> str:
    diff_lines = list(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            n=3,
        )
    )
    text = "".join(diff_lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... [diff truncated for preview]"
    return text


def _http_json(
    method: str,
    url: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 90.0,
) -> tuple[int, dict[str, Any]]:
    req_headers = {"Accept": "application/json", "User-Agent": f"SeedCoder/{VERSION}"}
    if headers:
        req_headers.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    is_loopback = any(h in url.lower() for h in ("://127.0.0.1", "://localhost", "://[::1]"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if is_loopback else urllib.request.build_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"detail": raw[:400]}
        return err.code, parsed


class SeedCoderAdapter:
    """First-party sandboxed local repo coding agent with mandatory Permission Cards."""

    runner_id = "seed_coder"
    license = "MIT"

    def __init__(
        self,
        *,
        llm_caller: Callable[[list[dict[str, Any]], list[dict[str, Any]], TaskRequest], dict[str, Any]] | None = None,
        max_steps: int = MAX_AGENT_STEPS,
    ):
        self._llm_caller = llm_caller
        self.max_steps = max(2, min(int(max_steps), 32))

    def prepare_workspace(self, task: TaskRequest, work_dir: Path) -> dict[str, Any]:
        repo_root = self._resolve_repo_root(task)
        return {"project_dir": str(repo_root), "capability_scope": task.capability_scope}

    def build_command(self, task: TaskRequest, work_dir: Path) -> list[str]:
        return [sys.executable, str(Path(__file__).resolve())]

    def _resolve_repo_root(self, task: TaskRequest) -> Path:
        base = task.project_dir.resolve() if task.project_dir else None
        requested = (task.workspace_path or "").strip()
        if requested:
            req_path = Path(requested).expanduser()
            if base is not None:
                # If a base project_dir was locked by the user's CLI/config, any requested
                # workspace_path MUST resolve inside that base directory!
                target = (base / req_path).resolve() if not req_path.is_absolute() else req_path.resolve()
                try:
                    common = os.path.commonpath([str(base), str(target)])
                except ValueError:
                    raise ValueError(f"Requested folder '{requested}' is outside authorized root '{base}'.") from None
                if common != str(base):
                    raise ValueError(f"Requested folder '{requested}' is outside authorized root '{base}'.")
                if not target.is_dir():
                    raise ValueError(f"Requested project folder does not exist: {target}")
                return target
            target = req_path.resolve()
            if not target.is_dir():
                raise ValueError(f"Authorized project folder does not exist: {target}")
            return target
        if base is not None:
            if not base.is_dir():
                raise ValueError(f"Authorized project folder does not exist: {base}")
            return base
        raise ValueError(
            "No local project folder is configured. Pass --project-dir when starting SeedCoder "
            "or set an authorized project folder in Workspace."
        )

    def _call_llm(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        task: TaskRequest,
    ) -> dict[str, Any]:
        if self._llm_caller is not None:
            return self._llm_caller(messages, tools, task)

        # Mode A: Local Ollama / OpenAI-compatible endpoint if explicitly requested
        if task.model_provider in {"ollama", "openai_compat"} and task.model_base_url:
            url = task.model_base_url.rstrip("/") + "/chat/completions"
            status, data = _http_json(
                "POST",
                url,
                body={
                    "model": task.model_id or "qwen2.5:7b",
                    "messages": messages,
                    "tools": tools,
                    "stream": False,
                },
                timeout=120.0,
            )
            if status != 200:
                raise RuntimeError(f"Local LLM call failed ({status}): {data}")
            choice = ((data.get("choices") or [{}])[0]).get("message") or {}
            raw_tcs = choice.get("tool_calls") or []
            parsed_tcs: list[dict[str, Any]] = []
            for idx, tc in enumerate(raw_tcs):
                fn = tc.get("function") or {}
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                parsed_tcs.append({
                    "id": str(tc.get("id") or f"call_{idx}"),
                    "name": str(fn.get("name") or ""),
                    "arguments": args if isinstance(args, dict) else {},
                })
            return {
                "content": str(choice.get("content") or ""),
                "tool_calls": parsed_tcs,
                "model": str(data.get("model") or task.model_id),
            }

        # Mode B (Default): SeedReflections workspace LLM proxy (uses user's OpenRouter ZDR credits!)
        if not task.server_url or not task.device_token:
            raise RuntimeError("SeedCoder requires either server_url+device_token or --ollama-url.")
        proxy_url = f"{task.server_url.rstrip('/')}/api/v2/companion/device/jobs/{task.job_id}/llm"
        status, data = _http_json(
            "POST",
            proxy_url,
            headers={"Authorization": f"Bearer {task.device_token}"},
            body={
                "messages": messages,
                "tools": tools,
                "model": task.model_id if task.model_id and task.model_id != "qwen2.5:7b" else "auto",
            },
            timeout=120.0,
        )
        if status != 200:
            raise RuntimeError(f"SeedReflections AI proxy returned {status}: {data.get('detail') or data}")
        return data

    def _emit_progress(
        self,
        on_event: Callable[[str, dict[str, Any]], None] | None,
        step: str,
        *,
        tool: str = "",
        target: str = "",
        status: str = "done",
        detail: str = "",
    ) -> None:
        if on_event:
            try:
                on_event(
                    "progress",
                    {
                        "step": step[:160],
                        "tool": tool[:80],
                        "target": target[:240],
                        "status": status[:40],
                        "detail": detail[:400],
                    },
                )
            except Exception:
                pass

    def _run_tool(
        self,
        name: str,
        args: dict[str, Any],
        repo_root: Path,
        *,
        on_permission: PermissionCallback,
        on_event: Callable[[str, dict[str, Any]], None] | None,
        changed_files: list[str],
        file_diffs: dict[str, str],
        command_results: list[dict[str, Any]],
    ) -> str:
        if name == "list_files":
            rel_dir = str(args.get("path") or ".")
            max_depth = max(1, min(int(args.get("max_depth") or 3), 5))
            glob_pat = str(args.get("glob") or "*").strip() or "*"
            target_dir, norm_dir = safe_repo_path(repo_root, rel_dir, allow_root=True)
            if not target_dir.is_dir():
                return json.dumps({"ok": False, "error": f"Not a directory: {norm_dir}"})
            results: list[str] = []
            base_depth = len(target_dir.parts)
            for cur_root, dirs, files in os.walk(target_dir):
                cur_path = Path(cur_root)
                depth = len(cur_path.parts) - base_depth
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                if depth >= max_depth:
                    dirs[:] = []
                for fname in sorted(files):
                    fpath = cur_path / fname
                    rel = fpath.relative_to(repo_root)
                    if _is_blocked_secret_path(rel):
                        continue
                    if glob_pat != "*" and not fnmatch.fnmatch(fname, glob_pat):
                        continue
                    results.append(rel.as_posix())
                    if len(results) >= 250:
                        break
                if len(results) >= 250:
                    break
            self._emit_progress(on_event, f"Listed {len(results)} files in {norm_dir}", tool="list_files", target=norm_dir)
            return json.dumps({"ok": True, "directory": norm_dir, "count": len(results), "files": results})

        if name == "read_file":
            rel_path = str(args.get("path") or "")
            start_line = max(1, int(args.get("start_line") or 1))
            end_line = max(start_line, min(int(args.get("end_line") or (start_line + 249)), start_line + 400))
            fpath, norm = safe_repo_path(repo_root, rel_path)
            if not fpath.is_file():
                return json.dumps({"ok": False, "error": f"File not found: {norm}"})
            raw = fpath.read_bytes()
            if b"\x00" in raw[:4096]:
                return json.dumps({"ok": False, "error": f"Binary file cannot be read as text: {norm}"})
            lines = raw.decode("utf-8", errors="replace").splitlines()
            slice_lines = lines[start_line - 1 : end_line]
            numbered = "\n".join(f"{start_line + idx}: {ln}" for idx, ln in enumerate(slice_lines))
            if len(numbered) > MAX_READ_BYTES:
                numbered = numbered[:MAX_READ_BYTES] + "\n... [truncated]"
            self._emit_progress(on_event, f"Read {norm} (L{start_line}-L{min(end_line, len(lines))})", tool="read_file", target=norm)
            return json.dumps({
                "ok": True,
                "path": norm,
                "total_lines": len(lines),
                "start_line": start_line,
                "end_line": min(end_line, len(lines)),
                "content": numbered,
            })

        if name == "search_files":
            query = str(args.get("query") or "").strip()
            if not query:
                return json.dumps({"ok": False, "error": "Search query is required."})
            rel_dir = str(args.get("path") or ".")
            file_glob = str(args.get("file_glob") or "*").strip() or "*"
            target_dir, norm_dir = safe_repo_path(repo_root, rel_dir, allow_root=True)
            try:
                pattern = re.compile(query, re.IGNORECASE)
            except re.error:
                pattern = re.compile(re.escape(query), re.IGNORECASE)
            matches: list[dict[str, Any]] = []
            for cur_root, dirs, files in os.walk(target_dir):
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
                for fname in sorted(files):
                    if file_glob != "*" and not fnmatch.fnmatch(fname, file_glob):
                        continue
                    fpath = Path(cur_root) / fname
                    rel = fpath.relative_to(repo_root)
                    if _is_blocked_secret_path(rel):
                        continue
                    try:
                        if fpath.stat().st_size > 512_000:
                            continue
                        raw = fpath.read_bytes()
                        if b"\x00" in raw[:1024]:
                            continue
                        text = raw.decode("utf-8", errors="replace")
                    except OSError:
                        continue
                    for lno, line in enumerate(text.splitlines(), start=1):
                        if pattern.search(line):
                            matches.append({"path": rel.as_posix(), "line": lno, "text": line[:200]})
                            if len(matches) >= 50:
                                break
                    if len(matches) >= 50:
                        break
                if len(matches) >= 50:
                    break
            self._emit_progress(on_event, f"Searched '{query}' ({len(matches)} matches)", tool="search_files", target=query)
            return json.dumps({"ok": True, "query": query, "count": len(matches), "matches": matches})

        if name == "git_status":
            if not (repo_root / ".git").exists():
                return json.dumps({"ok": True, "is_git_repo": False, "status": "Not a git repository"})
            proc = subprocess.run(
                ["git", "status", "--short", "--branch"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=15,
                env=sanitized_subprocess_env(),
            )
            self._emit_progress(on_event, "Checked git status", tool="git_status", target=".")
            return json.dumps({"ok": proc.returncode == 0, "is_git_repo": True, "output": (proc.stdout or proc.stderr)[:4000]})

        if name == "git_diff":
            if not (repo_root / ".git").exists():
                return json.dumps({"ok": True, "is_git_repo": False, "diff": ""})
            cmd = ["git", "diff"]
            if args.get("path"):
                _, norm = safe_repo_path(repo_root, str(args["path"]))
                cmd.extend(["--", norm])
            proc = subprocess.run(
                cmd,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=15,
                env=sanitized_subprocess_env(),
            )
            self._emit_progress(on_event, "Inspected git diff", tool="git_diff", target=str(args.get("path") or "."))
            return json.dumps({"ok": proc.returncode == 0, "diff": (proc.stdout or "")[:12000]})

        if name == "edit_file":
            rel_path = str(args.get("path") or "")
            old_text = str(args.get("old_text") or "")
            new_text = str(args.get("new_text") or "")
            summary = str(args.get("summary") or f"Edit {rel_path}").strip()
            fpath, norm = safe_repo_path(repo_root, rel_path)
            if not fpath.is_file():
                return json.dumps({"ok": False, "error": f"Cannot edit missing file: {norm}"})
            before = fpath.read_text(encoding="utf-8", errors="replace")
            if not old_text or old_text not in before:
                return json.dumps({"ok": False, "error": f"old_text was not found verbatim in {norm}. Read the file first."})
            after = before.replace(old_text, new_text, 1)
            if len(after.encode("utf-8")) > MAX_WRITE_BYTES:
                return json.dumps({"ok": False, "error": f"Resulting file exceeds {MAX_WRITE_BYTES} bytes limit."})
            preview = _make_unified_diff(norm, before, after, max_chars=420)
            prompt_summary = f"{summary}\n{preview}"[:590]
            allowed = on_permission(
                PermissionPrompt(
                    request_id=f"perm-{uuid.uuid4().hex[:12]}",
                    tool="edit_file",
                    target=norm,
                    summary=prompt_summary,
                )
            )
            if not allowed:
                raise PermissionError(f"User denied edit_file on {norm}")
            fpath.write_text(after, encoding="utf-8")
            if norm not in changed_files:
                changed_files.append(norm)
            file_diffs[norm] = _make_unified_diff(norm, before, after, max_chars=16000)
            self._emit_progress(on_event, f"Edited {norm}", tool="edit_file", target=norm, detail=summary)
            return json.dumps({"ok": True, "path": norm, "diff": file_diffs[norm][:4000]})

        if name == "write_file":
            rel_path = str(args.get("path") or "")
            content = str(args.get("content") or "")
            summary = str(args.get("summary") or f"Write {rel_path}").strip()
            if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
                return json.dumps({"ok": False, "error": f"Content exceeds {MAX_WRITE_BYTES} bytes limit."})
            fpath, norm = safe_repo_path(repo_root, rel_path)
            before = fpath.read_text(encoding="utf-8", errors="replace") if fpath.is_file() else ""
            preview = _make_unified_diff(norm, before, content, max_chars=420)
            action_label = "Overwrite" if fpath.is_file() else "Create"
            prompt_summary = f"{action_label} {norm}: {summary}\n{preview}"[:590]
            allowed = on_permission(
                PermissionPrompt(
                    request_id=f"perm-{uuid.uuid4().hex[:12]}",
                    tool="write_file",
                    target=norm,
                    summary=prompt_summary,
                )
            )
            if not allowed:
                raise PermissionError(f"User denied write_file on {norm}")
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_text(content, encoding="utf-8")
            if norm not in changed_files:
                changed_files.append(norm)
            file_diffs[norm] = _make_unified_diff(norm, before, content, max_chars=16000)
            self._emit_progress(on_event, f"Wrote {norm}", tool="write_file", target=norm, detail=summary)
            return json.dumps({"ok": True, "path": norm, "bytes": len(content.encode("utf-8"))})

        if name == "run_command":
            command = _check_safe_command(str(args.get("command") or ""))
            summary = str(args.get("summary") or f"Run `{command}`").strip()
            allowed = on_permission(
                PermissionPrompt(
                    request_id=f"perm-{uuid.uuid4().hex[:12]}",
                    tool="run_command",
                    target=command[:280],
                    summary=summary[:580],
                )
            )
            if not allowed:
                raise PermissionError(f"User denied run_command: {command}")
            try:
                proc = subprocess.run(
                    command,
                    shell=True,
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    timeout=CMD_TIMEOUT_SECONDS,
                    env=sanitized_subprocess_env(),
                )
                rec = {
                    "command": command,
                    "exit_code": proc.returncode,
                    "stdout": (proc.stdout or "")[:6000],
                    "stderr": (proc.stderr or "")[:4000],
                }
            except subprocess.TimeoutExpired:
                rec = {
                    "command": command,
                    "exit_code": -1,
                    "stdout": "",
                    "stderr": f"Timed out after {CMD_TIMEOUT_SECONDS}s",
                }
            command_results.append(rec)
            self._emit_progress(
                on_event,
                f"Ran `{command[:60]}` (exit {rec['exit_code']})",
                tool="run_command",
                target=command[:180],
                status="done" if rec["exit_code"] == 0 else "error",
            )
            return json.dumps({"ok": rec["exit_code"] == 0, **rec})

        return json.dumps({"ok": False, "error": f"Unknown tool: {name}"})

    def _collect_final_diff(self, repo_root: Path, file_diffs: dict[str, str]) -> str:
        if (repo_root / ".git").exists():
            try:
                proc = subprocess.run(
                    ["git", "diff"],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    timeout=15,
                    env=sanitized_subprocess_env(),
                )
                git_out = (proc.stdout or "").strip()
                # Also append diffs for newly created untracked files recorded in file_diffs
                extra = [d for p, d in file_diffs.items() if f"b/{p}" not in git_out and d.strip()]
                combined = "\n".join(part for part in [git_out, *extra] if part).strip()
                if combined:
                    return combined[:100_000]
            except Exception:
                pass
        return "\n".join(d for d in file_diffs.values() if d.strip())[:100_000]

    def execute(
        self,
        task: TaskRequest,
        work_dir: Path,
        *,
        on_permission: PermissionCallback,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> TaskResult:
        if task.capability_scope != "project_sandbox":
            raise ValueError(f"SeedCoderAdapter expects capability_scope='project_sandbox', got '{task.capability_scope}'")
        repo_root = self._resolve_repo_root(task)
        self._emit_progress(on_event, f"Opened sandbox in {repo_root.name}", tool="sandbox", target=str(repo_root))

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Authorized local project folder: `{repo_root.name}`\n"
                    f"Task:\n{task.prompt}"
                ),
            },
        ]
        tool_trace: list[dict[str, Any]] = []
        changed_files: list[str] = []
        file_diffs: dict[str, str] = {}
        command_results: list[dict[str, Any]] = []
        final_text = ""
        used_model = task.model_id

        for step_idx in range(self.max_steps):
            reply = self._call_llm(messages, SEED_CODER_TOOLS, task)
            used_model = str(reply.get("model") or used_model)
            content = str(reply.get("content") or "").strip()
            tool_calls = reply.get("tool_calls") or []

            if not tool_calls:
                final_text = content or "Completed local repository task."
                break

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": content,
                "tool_calls": [
                    {
                        "id": str(tc.get("id") or f"call_{step_idx}_{i}"),
                        "type": "function",
                        "function": {
                            "name": str(tc.get("name") or ""),
                            "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                        },
                    }
                    for i, tc in enumerate(tool_calls)
                ],
            }
            messages.append(assistant_msg)

            for i, tc in enumerate(tool_calls):
                tc_id = str(tc.get("id") or f"call_{step_idx}_{i}")
                tc_name = str(tc.get("name") or "")
                tc_args = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
                try:
                    output_json = self._run_tool(
                        tc_name,
                        tc_args,
                        repo_root,
                        on_permission=on_permission,
                        on_event=on_event,
                        changed_files=changed_files,
                        file_diffs=file_diffs,
                        command_results=command_results,
                    )
                except PermissionError:
                    raise
                except Exception as exc:
                    output_json = json.dumps({"ok": False, "error": str(exc)})
                tool_trace.append({"tool": tc_name, "args": tc_args, "result_preview": output_json[:300]})
                messages.append({"role": "tool", "tool_call_id": tc_id, "name": tc_name, "content": output_json})
        else:
            final_text = final_text or (
                f"Reached maximum step limit ({self.max_steps}). "
                f"Modified files: {', '.join(changed_files) or 'none'}."
            )

        full_diff = self._collect_final_diff(repo_root, file_diffs)
        return TaskResult(
            draft_text=final_text[:20000],
            source_message=None,
            quote="",
            tool_calls=tool_trace,
            runner_version=f"seed_coder/{VERSION} ({used_model})",
            diff_text=full_diff,
            changed_files=changed_files,
            command_results=command_results,
        )


# ---- Standalone Zero-Dependency Consumer Runner (for /api/v2/companion/download) ----

def _config_path() -> Path:
    return Path.home() / ".seedreflections" / "seedcoder.json"


def _load_config() -> dict[str, Any]:
    path = _config_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_config(cfg: dict[str, Any]) -> None:
    path = _config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class StandaloneSeedCoderClient:
    """Zero-dependency polling loop for the downloadable SeedCoder ZIP."""

    def __init__(
        self,
        server_url: str,
        device_token: str,
        *,
        project_dir: Path,
        model_provider: str = "server_proxy",
        model_id: str = "auto",
        model_base_url: str = "",
        poll_interval: float = 1.5,
        permission_timeout: float = 300.0,
    ):
        self.server_url = server_url.rstrip("/")
        self.device_token = device_token
        self.project_dir = project_dir.resolve()
        self.model_provider = model_provider
        self.model_id = model_id
        self.model_base_url = model_base_url
        self.poll_interval = poll_interval
        self.permission_timeout = permission_timeout
        self.adapter = SeedCoderAdapter()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.device_token}"}

    def _request_permission(self, job_id: str, prompt: PermissionPrompt) -> bool:
        print(f"  [permission] Pausing for user approval: {prompt.tool} -> {prompt.target}")
        status, data = _http_json(
            "POST",
            f"{self.server_url}/api/v2/companion/device/jobs/{job_id}/permission-request",
            headers=self._headers(),
            body={
                "request_id": prompt.request_id,
                "tool": prompt.tool,
                "target": prompt.target,
                "summary": prompt.summary,
            },
        )
        if status != 200:
            raise RuntimeError(f"Permission request rejected ({status}): {data}")

        deadline = time.monotonic() + self.permission_timeout
        while time.monotonic() < deadline:
            st, poll = _http_json(
                "GET",
                f"{self.server_url}/api/v2/companion/device/jobs/{job_id}",
                headers=self._headers(),
            )
            if st != 200:
                return False
            job_state = (poll.get("job") or {}).get("state")
            if job_state == "running":
                for ev in reversed(poll.get("events") or []):
                    if ev.get("kind") == "permission_decision" and (ev.get("payload") or {}).get("request_id") == prompt.request_id:
                        allowed = (ev.get("payload") or {}).get("behavior") == "allow"
                        print(f"  [permission] Decision received: {'ALLOW' if allowed else 'DENY'}")
                        return allowed
                return False
            if job_state in {"cancelled", "failed", "expired", "completed"}:
                print(f"  [permission] Job ended with state: {job_state}")
                return False
            time.sleep(min(self.poll_interval, 1.0))
        return False

    def _send_progress(self, job_id: str, _kind: str, payload: dict[str, Any]) -> None:
        print(f"  [step] {payload.get('step') or payload.get('tool')}")
        _http_json(
            "POST",
            f"{self.server_url}/api/v2/companion/device/jobs/{job_id}/progress",
            headers=self._headers(),
            body=payload,
            timeout=15.0,
        )

    def poll_once(self) -> dict[str, Any] | None:
        status, nxt = _http_json(
            "GET",
            f"{self.server_url}/api/v2/companion/device/next",
            headers=self._headers(),
            timeout=20.0,
        )
        if status == 401:
            raise PermissionError("Paired device token was revoked or expired. Re-pair in SeedReflections.")
        if status != 200:
            return None
        job = nxt.get("job")
        if not job:
            return None

        job_id = job["id"]
        print(f"\n[job {job_id[:8]}] Claiming task: {str(job.get('prompt') or '')[:90]}")
        st, claim = _http_json(
            "POST",
            f"{self.server_url}/api/v2/companion/device/jobs/{job_id}/claim",
            headers=self._headers(),
            body={},
            timeout=20.0,
        )
        if st != 200:
            return {"job_id": job_id, "status": "claim_skipped", "code": st}

        running_job = claim["job"]
        task = TaskRequest(
            job_id=job_id,
            workspace_id=running_job["workspace_id"],
            conversation_id=running_job.get("conversation_id") or "",
            prompt=running_job["prompt"],
            runner=running_job.get("runner") or "seed_coder",
            capability_scope=running_job.get("capability_scope") or "project_sandbox",
            mcp_url=f"{self.server_url}/mcp",
            mcp_bearer_token=claim.get("source_grant_token") or "",
            model_provider=self.model_provider,
            model_id=self.model_id,
            model_base_url=self.model_base_url,
            project_dir=self.project_dir,
            profile_id=running_job.get("profile_id") or "repo_engineer",
            workspace_path=running_job.get("workspace_path") or "",
            project_id=running_job.get("project_id"),
            device_token=self.device_token,
            server_url=self.server_url,
        )

        try:
            result = self.adapter.execute(
                task,
                self.project_dir,
                on_permission=lambda p: self._request_permission(job_id, p),
                on_event=lambda k, pl: self._send_progress(job_id, k, pl),
            )
        except PermissionError as exc:
            print(f"[job {job_id[:8]}] Stopped (denied by user): {exc}")
            return {"job_id": job_id, "status": "denied"}
        except Exception as exc:
            print(f"[job {job_id[:8]}] Failed: {exc}")
            _http_json(
                "POST",
                f"{self.server_url}/api/v2/companion/device/jobs/{job_id}/fail",
                headers=self._headers(),
                body={"error": str(exc)[:200]},
            )
            return {"job_id": job_id, "status": "failed", "error": str(exc)}

        st, done = _http_json(
            "POST",
            f"{self.server_url}/api/v2/companion/device/jobs/{job_id}/complete",
            headers=self._headers(),
            body={
                "draft_text": result.draft_text,
                "diff_text": result.diff_text,
                "changed_files": result.changed_files,
                "command_results": result.command_results,
            },
            timeout=30.0,
        )
        print(f"[job {job_id[:8]}] Completed (HTTP {st}, {len(result.changed_files)} file(s) changed).")
        return {"job_id": job_id, "status": "completed" if st == 200 else "rejected", "code": st, "body": done}


def _bootstrap_pair_if_present(script_dir: Path, cli_server: str, cli_code: str, cli_name: str, cli_project_dir: str) -> dict[str, Any]:
    cfg = _load_config()
    bootstrap_file = script_dir / "pair_bootstrap.json"
    boot: dict[str, Any] = {}
    if bootstrap_file.is_file():
        try:
            boot = json.loads(bootstrap_file.read_text(encoding="utf-8"))
        except Exception:
            boot = {}

    server = (cli_server or boot.get("server") or cfg.get("server") or "https://seedreflections.com").strip().rstrip("/")
    code = (cli_code or boot.get("code") or "").strip()
    device_name = (cli_name or boot.get("device_name") or f"{socket.gethostname()}-SeedCoder").strip()
    project_dir = (cli_project_dir or boot.get("workspace_path") or cfg.get("project_dir") or "").strip()

    if code:
        print(f"Pairing SeedCoder with {server} as '{device_name}'...")
        st, claimed = _http_json("POST", f"{server}/api/v2/companion/pair/claim", body={"code": code, "name": device_name})
        if st != 201 or not claimed.get("token"):
            raise SystemExit(f"Pairing failed ({st}): {claimed.get('detail') or claimed}")
        cfg["server"] = server
        cfg["device_id"] = claimed["device_id"]
        cfg["device_name"] = device_name
        cfg["token"] = claimed["token"]
        if bootstrap_file.is_file():
            try:
                bootstrap_file.unlink()
            except OSError:
                pass
        print(f"Paired successfully! Device ID: {claimed['device_id']}")

    if not cfg.get("token"):
        raise SystemExit(
            "SeedCoder is not paired yet. Generate a pairing download inside SeedReflections Workspace "
            "or pass --server <url> --pair-code <srpair_...>."
        )

    if not project_dir:
        try:
            entered = input("Enter the local project folder path SeedCoder is allowed to work inside [current folder]: ").strip()
        except EOFError:
            entered = ""
        project_dir = entered or str(Path.cwd())

    resolved_dir = Path(project_dir).expanduser().resolve()
    if not resolved_dir.is_dir():
        raise SystemExit(f"Authorized project folder does not exist: {resolved_dir}")

    cfg["server"] = server
    cfg["project_dir"] = str(resolved_dir)
    _save_config(cfg)
    return cfg


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=f"SeedCoder v{VERSION} — Local Repo Coding Companion for SeedReflections")
    parser.add_argument("--server", default="", help="SeedReflections server URL (e.g. https://seedreflections.com)")
    parser.add_argument("--pair-code", default="", help="One-time pairing code (srpair_...)")
    parser.add_argument("--name", default="", help="Device label shown in SeedReflections")
    parser.add_argument("--project-dir", default="", help="Authorized local project/repo folder")
    parser.add_argument("--ollama-url", default="", help="Optional local Ollama OpenAI URL (e.g. http://127.0.0.1:11434/v1)")
    parser.add_argument("--model", default="auto", help="Model ID (default: auto via SeedReflections OpenRouter ZDR)")
    parser.add_argument("--once", action="store_true", help="Poll once and exit")
    args = parser.parse_args(argv)

    script_dir = Path(__file__).resolve().parent
    cfg = _bootstrap_pair_if_present(script_dir, args.server, args.pair_code, args.name, args.project_dir)

    client = StandaloneSeedCoderClient(
        cfg["server"],
        cfg["token"],
        project_dir=Path(cfg["project_dir"]),
        model_provider="ollama" if args.ollama_url else "server_proxy",
        model_id=args.model,
        model_base_url=args.ollama_url,
    )

    print(f"\n=== SeedCoder v{VERSION} Ready ===")
    print(f"Server:           {cfg['server']}")
    print(f"Device:           {cfg.get('device_name') or cfg.get('device_id')}")
    print(f"Authorized root:  {cfg['project_dir']}")
    print(f"Model backend:    {'Local Ollama (' + args.ollama_url + ')' if args.ollama_url else 'SeedReflections OpenRouter ZDR Proxy'}")
    print("Waiting for tasks from SeedReflections Workspace... (Press Ctrl+C to stop)\n")

    if args.once:
        res = client.poll_once()
        print(json.dumps(res or {"status": "idle"}))
        return

    try:
        while True:
            try:
                client.poll_once()
            except PermissionError as exc:
                print(f"\n[auth] {exc}")
                raise SystemExit(1)
            except Exception as exc:
                print(f"[warn] Poll error: {exc}")
            time.sleep(client.poll_interval)
    except KeyboardInterrupt:
        print("\nSeedCoder stopped.")


if __name__ == "__main__":
    main()
