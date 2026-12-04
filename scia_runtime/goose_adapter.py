"""Goose (Apache-2.0) MCP-first runtime adapter for SeedReflections.

Generates a scoped Goose profile mounting SeedReflections' MCP endpoint as the
sole archive extension. Computer/developer extensions are enabled ONLY under
explicit 'project_sandbox' opt-in and confined to the authorized project folder.
Enforces SeedReflections Agent Profiles and parses a verifiable verbatim source
quote from Goose's output before submission.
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


class GooseAdapter:
    runner_id = "goose"
    license = "Apache-2.0"

    def __init__(self, binary: str = "goose"):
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

        extensions: dict[str, Any] = {
            "seedreflections": {
                "type": "streamable_http",
                "uri": task.mcp_url,
                "enabled": True,
                "headers": {
                    "Authorization": f"Bearer {task.mcp_bearer_token}",
                },
            }
        }
        if allow_sandbox:
            extensions["developer"] = {
                "type": "builtin",
                "enabled": True,
                "allowed_root": str(task.project_dir.resolve()),
            }

        goose_profile = {
            "provider": task.model_provider,
            "model": task.model_id,
            "mode": "approve",
            "capability_scope": task.capability_scope,
            "agent_profile": profile.id,
            "extensions": extensions,
        }
        profile_path = work_dir / "goose_profile.json"
        profile_path.write_text(json.dumps(goose_profile, indent=2), encoding="utf-8")
        return {"profile_path": str(profile_path), "profile": goose_profile, "agent_profile": profile.to_public_dict()}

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
            "--no-session",
            "--text",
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
                f"Goose CLI '{self.binary}' is not installed on PATH. "
                "Install Goose (https://block.github.io/goose) to run real local Goose jobs."
            )

        approved = on_permission(
            PermissionPrompt(
                request_id=f"req_{uuid.uuid4().hex[:12]}",
                tool="read_conversation",
                target=task.conversation_id,
                summary=f"Allow Goose ({task.profile_id}/{task.capability_scope}) to read selected conversation {task.conversation_id}",
            )
        )
        if not approved:
            raise PermissionError("User denied source read permission")

        cwd = task.project_dir if (task.capability_scope == "project_sandbox" and task.project_dir) else work_dir
        env = sanitized_subprocess_env(
            {
                "GOOSE_CONFIG_DIR": str(work_dir),
                "GOOSE_PROVIDER": task.model_provider,
                "GOOSE_MODEL": task.model_id,
                "GOOSE_PROFILE_PATH": prepared["profile_path"],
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
            raise RuntimeError(f"Goose exited with status {proc.returncode}" + (f": {detail}" if detail else ""))
        return extract_verified_result(proc.stdout, runner_version="goose", is_opencode_json=False)
