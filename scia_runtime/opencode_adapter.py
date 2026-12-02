"""OpenCode (MIT) headless runtime adapter for SeedReflections.

Generates a strictly scoped opencode.json inside a disposable work directory:
  - Always mounts SeedReflections' scoped MCP endpoint via bearer token
  - Under capability_scope='archive_read_draft': disables bash, file edits, and
    external writes completely
  - Under capability_scope='project_sandbox': confines execution strictly to the
    explicitly authorized project_dir with approval required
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
from scia_store.runner_registry import validate_runner_and_scope


class OpenCodeAdapter:
    runner_id = "opencode"
    license = "MIT"

    def __init__(self, binary: str = "opencode"):
        self.binary = binary

    def prepare_workspace(self, task: TaskRequest, work_dir: Path) -> dict[str, Any]:
        validate_runner_and_scope(self.runner_id, task.capability_scope)
        work_dir.mkdir(parents=True, exist_ok=True)

        allow_sandbox = task.capability_scope == "project_sandbox"
        if allow_sandbox and task.project_dir is None:
            raise ValueError("capability_scope='project_sandbox' requires an explicitly authorized project_dir")

        permissions = (
            {"read": "allow", "edit": "ask", "write": "ask", "bash": "ask"}
            if allow_sandbox
            else {"read": "deny", "edit": "deny", "write": "deny", "bash": "deny"}
        )

        config = {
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
        config_path = work_dir / "opencode.json"
        config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
        return {"config_path": str(config_path), "config": config}

    def build_command(self, task: TaskRequest, work_dir: Path) -> list[str]:
        validate_runner_and_scope(self.runner_id, task.capability_scope)
        return [
            self.binary,
            "run",
            "--format",
            "json",
            "--model",
            f"{task.model_provider}/{task.model_id}",
            task.prompt,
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
            raise RuntimeError(f"OpenCode CLI '{self.binary}' is not installed on PATH")

        approved = on_permission(
            PermissionPrompt(
                request_id=f"req_{uuid.uuid4().hex[:12]}",
                tool="read_conversation",
                target=task.conversation_id,
                summary=f"Allow OpenCode ({task.capability_scope}) to read selected conversation {task.conversation_id}",
            )
        )
        if not approved:
            raise PermissionError("User denied source read permission")

        cwd = task.project_dir if (task.capability_scope == "project_sandbox" and task.project_dir) else work_dir
        env = sanitized_subprocess_env({
            "OPENCODE_CONFIG": prepared["config_path"],
            "OPENAI_BASE_URL": task.model_base_url,
        })
        cmd = self.build_command(task, work_dir)
        if on_event:
            on_event("runner.started", {"runner": self.runner_id, "scope": task.capability_scope})
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(f"OpenCode exited with status {proc.returncode}")
        output = proc.stdout.strip()
        return TaskResult(draft_text=output, source_message=0, quote="", runner_version="opencode")
