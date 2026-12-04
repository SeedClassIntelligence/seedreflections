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
from scia_runtime.profiles import build_governed_prompt, extract_verified_result, get_profile
from scia_store.runner_registry import validate_runner_and_scope


class OpenCodeAdapter:
    runner_id = "opencode"
    license = "MIT"

    def __init__(self, binary: str = "opencode"):
        self.binary = binary

    def is_available(self) -> bool:
        return bool(shutil.which(self.binary))

    def prepare_workspace(self, task: TaskRequest, work_dir: Path) -> dict[str, Any]:
        validate_runner_and_scope(self.runner_id, task.capability_scope)
        profile = get_profile(task.profile_id)
        work_dir.mkdir(parents=True, exist_ok=True)

        allow_sandbox = task.capability_scope == "project_sandbox"
        if allow_sandbox and task.project_dir is None:
            raise ValueError("capability_scope='project_sandbox' requires an explicitly authorized project_dir")

        # Documented OpenCode permission format (https://opencode.ai/docs/permissions):
        # `edit` covers edit/write/apply_patch; last-match-wins; explicit `external_directory` & `.env` guards.
        if allow_sandbox:
            permissions: dict[str, Any] = {
                "*": "ask",
                "read": {
                    "*": "allow",
                    "*.env": "deny",
                    "*.env.*": "deny",
                    "*.env.example": "allow",
                },
                "edit": "ask",
                "bash": {
                    "*": "ask",
                    "rm -rf*": "deny",
                },
                "external_directory": "deny",
                "webfetch": "deny",
                "seedreflections_*": "allow",
            }
        else:
            permissions = {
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
        profile = get_profile(task.profile_id)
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
        if not shutil.which(self.binary):
            raise RuntimeError(
                f"OpenCode CLI '{self.binary}' is not installed on PATH. "
                "Install OpenCode (https://opencode.ai) to run real local OpenCode jobs."
            )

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

        cwd = task.project_dir if (task.capability_scope == "project_sandbox" and task.project_dir) else work_dir
        env = sanitized_subprocess_env(
            {
                "OPENCODE_CONFIG": prepared["config_path"],
                "OPENAI_BASE_URL": task.model_base_url,
                "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost",
            }
        )
        cmd = self.build_command(task, work_dir)
        if on_event:
            on_event("runner.started", {"runner": self.runner_id, "scope": task.capability_scope, "profile": task.profile_id})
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
        return extract_verified_result(proc.stdout, runner_version="opencode", is_opencode_json=True)
