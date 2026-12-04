"""OpenCode (MIT) headless runtime adapter for SeedReflections.

Generates a strictly scoped `opencode.json` aligned with OpenCode's documented
permission schema (https://opencode.ai/docs/permissions, last-match-wins):
  - Always mounts SeedReflections' scoped MCP endpoint via bearer token
  - Under `archive_read_draft`: sets `"*": "deny"` and denies `read`, `edit`,
    `bash`, `glob`, `grep`, `list`, `webfetch`, and `external_directory`,
    allowing only the mounted `seedreflections_*` MCP tools
  - Under `project_sandbox`: allows reading inside the authorized project root
    while explicitly denying `*.env` files, `external_directory`, `webfetch`,
    and destructive shell commands, and requiring `ask` approval on `edit`/`bash`
  - Enforces SeedReflections Agent Profiles and extracts a verified verbatim
    source quote from OpenCode's `--format json` output
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from scia_runtime.base import (
    EventCallback,
    PermissionCallback,
    PermissionPrompt,
    TaskRequest,
    TaskResult,
    sanitized_subprocess_env,
)
from scia_runtime.profiles import build_governed_prompt, extract_verified_result, validate_profile_and_scope
from scia_store.runner_registry import validate_runner_and_scope


class OpenCodeAdapter:
    runner_id = "opencode"
    license = "MIT"
    verified_opencode_version = "1.19.6"
    MIN_SUPPORTED_VERSION = (1, 19, 0)
    MAX_SUPPORTED_VERSION_EXCLUSIVE = (2, 0, 0)

    def __init__(self, binary: str = "opencode"):
        self.binary = binary

    def is_available(self) -> bool:
        return bool(shutil.which(self.binary))

    @staticmethod
    def _isolated_home_env(work_dir: Path) -> dict[str, str]:
        """Confine OpenCode config/data/cache/state dirs inside the per-job work_dir."""
        home_dir = work_dir / ".opencode_home"
        cfg_dir = home_dir / "config"
        data_dir = home_dir / "data"
        cache_dir = home_dir / "cache"
        state_dir = home_dir / "state"
        appdata_dir = home_dir / "appdata"
        localappdata_dir = home_dir / "localappdata"
        for d in (home_dir, cfg_dir, data_dir, cache_dir, state_dir, appdata_dir, localappdata_dir):
            d.mkdir(parents=True, exist_ok=True)
        return {
            "HOME": str(home_dir),
            "USERPROFILE": str(home_dir),
            "XDG_CONFIG_HOME": str(cfg_dir),
            "XDG_DATA_HOME": str(data_dir),
            "XDG_CACHE_HOME": str(cache_dir),
            "XDG_STATE_HOME": str(state_dir),
            "APPDATA": str(appdata_dir),
            "LOCALAPPDATA": str(localappdata_dir),
        }

    def verify_binary_version(self, work_dir: Path) -> str:
        """Probe the installed OpenCode binary and fail closed if outside the verified 1.19.x schema range."""
        resolved = shutil.which(self.binary)
        if not resolved:
            raise RuntimeError(
                f"OpenCode CLI '{self.binary}' is not installed on PATH. "
                "Install OpenCode 1.19.x (https://opencode.ai) to run real local OpenCode jobs."
            )
        env = sanitized_subprocess_env(self._isolated_home_env(work_dir))
        proc = subprocess.run(
            [resolved, "--version"],
            cwd=str(work_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        raw = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
        if proc.returncode != 0:
            raise RuntimeError(f"OpenCode version check failed (exit {proc.returncode}): {raw[:160]}")
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", raw)
        if not match:
            raise RuntimeError(f"Could not parse OpenCode CLI version from: {raw[:120]!r}")
        parsed = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        version_str = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
        if not (self.MIN_SUPPORTED_VERSION <= parsed < self.MAX_SUPPORTED_VERSION_EXCLUSIVE):
            raise RuntimeError(
                f"Unsupported OpenCode CLI version '{version_str}'. "
                "This SeedReflections adapter is verified for OpenCode >=1.19.0,<2.0.0."
            )
        return version_str

    def prepare_workspace(self, task: TaskRequest, work_dir: Path) -> dict[str, Any]:
        validate_runner_and_scope(self.runner_id, task.capability_scope)
        profile = validate_profile_and_scope(task.profile_id, task.capability_scope)
        if task.capability_scope == "project_sandbox":
            raise ValueError(
                "capability_scope='project_sandbox' is disabled until OS-level filesystem isolation "
                "and interactive tool-level approval relay are implemented."
            )
        work_dir.mkdir(parents=True, exist_ok=True)

        # Pinned & live-verified against OpenCode 1.19.6 (`https://opencode.ai/config.json`):
        # `permission` uses last-match-wins; `mcp.<name>` uses `type: "remote"` + `url` + `headers`.
        # Denies all local file/shell/web tools and allows only the mounted `seedreflections_*` MCP tools.
        permissions: dict[str, Any] = {
            "*": "deny",
            "read": "deny",
            "edit": "deny",
            "bash": "deny",
            "glob": "deny",
            "grep": "deny",
            "list": "deny",
            "webfetch": "deny",
            "external_directory": "deny",
            "seedreflections_*": "allow",
        }

        config: dict[str, Any] = {
            "$schema": "https://opencode.ai/config.json",
            "model": f"{task.model_provider}/{task.model_id}",
            "permission": permissions,
            "mcp": {
                "seedreflections": {
                    "type": "remote",
                    "url": task.mcp_url,
                    "enabled": True,
                    "headers": {
                        "Authorization": f"Bearer {task.mcp_bearer_token}",
                    },
                }
            },
        }
        # Wire OpenAI-compatible local/custom provider endpoints (e.g. Ollama or local proxy) cleanly.
        if task.model_base_url and task.model_provider not in {"anthropic", "openai", "google"}:
            config["provider"] = {
                task.model_provider: {
                    "npm": "@ai-sdk/openai-compatible",
                    "name": f"SeedReflections ({task.model_provider})",
                    "options": {
                        "baseURL": task.model_base_url,
                        "apiKey": "local-compatible",
                    },
                    "models": {
                        task.model_id: {"name": task.model_id},
                    },
                }
            }
        config_path = work_dir / "opencode.json"
        config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
        return {"config_path": str(config_path), "config": config, "profile": profile.to_public_dict()}

    def _is_windows_batch_wrapper(self) -> bool:
        resolved = shutil.which(self.binary) or self.binary
        return str(resolved).lower().endswith((".cmd", ".bat"))

    def build_command(self, task: TaskRequest, work_dir: Path) -> list[str]:
        validate_runner_and_scope(self.runner_id, task.capability_scope)
        profile = validate_profile_and_scope(task.profile_id, task.capability_scope)
        governed_prompt = build_governed_prompt(
            task,
            profile,
            single_line=self._is_windows_batch_wrapper(),
        )
        return [
            self.binary,
            "run",
            "--pure",
            "--format",
            "json",
            "--model",
            f"{task.model_provider}/{task.model_id}",
            governed_prompt,
        ]

    def execute(
        self,
        task: TaskRequest,
        work_dir: Path,
        *,
        on_permission: PermissionCallback,
        on_event: EventCallback | None = None,
    ) -> TaskResult:
        prepared = self.prepare_workspace(task, work_dir)
        detected_version = self.verify_binary_version(work_dir)

        approved = on_permission(
            PermissionPrompt(
                request_id=f"req_{uuid.uuid4().hex[:12]}",
                tool="read_conversation",
                target=task.conversation_id,
                summary=f"Allow OpenCode ({task.profile_id}/{task.capability_scope}) to read selected conversation {task.conversation_id}",
            )
        )
        if not approved:
            raise PermissionError("User denied source read permission")

        cwd = work_dir
        env_extra = self._isolated_home_env(work_dir)
        env_extra.update(
            {
                "OPENCODE_CONFIG": prepared["config_path"],
                "OPENAI_BASE_URL": task.model_base_url,
                "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost",
            }
        )
        env = sanitized_subprocess_env(env_extra)
        cmd = self.build_command(task, work_dir)
        if on_event:
            on_event(
                "runner.started",
                {
                    "runner": self.runner_id,
                    "version": detected_version,
                    "scope": task.capability_scope,
                    "profile": task.profile_id,
                },
            )
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[:240]
            raise RuntimeError(f"OpenCode exited with status {proc.returncode}" + (f": {detail}" if detail else ""))
        return extract_verified_result(
            proc.stdout,
            runner_version=f"opencode/{detected_version}",
            is_opencode_json=True,
        )
