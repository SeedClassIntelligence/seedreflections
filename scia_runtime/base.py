"""Pluggable agent runtime adapter contract for SeedReflections.

Every open-source runtime (OpenCode [MIT], Goose [Apache-2.0], future hosted
sandboxes) implements the same RuntimeAdapter interface so SeedReflections
remains the single authority for workspace scope, human permissions, and
source-verified outputs.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol


# Environment variables stripped from spawned agent subprocesses so runners
# never inherit host cloud/provider/account secrets silently.
SENSITIVE_ENV_PREFIXES = (
    "OPENAI_", "ANTHROPIC_", "GEMINI_", "GOOGLE_", "AWS_", "AZURE_", "STRIPE_",
    "SEED_REFLECTIONS_CREDENTIAL_", "SEED_SIGNATURE_", "SEEDBRIDGE_", "ADMIN_PASSWORD",
    "GH_TOKEN", "GITHUB_TOKEN",
)


def sanitized_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment free of host provider/account credentials."""
    clean: dict[str, str] = {}
    for k, v in os.environ.items():
        upper = k.upper()
        if any(upper.startswith(p) for p in SENSITIVE_ENV_PREFIXES):
            continue
        if upper in {"PATH", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL"}:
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
    model_provider: str = "ollama"
    model_id: str = "qwen2.5:7b"
    model_base_url: str = "http://127.0.0.1:11434/v1"
    project_dir: Path | None = None
    profile_id: str = "archive_analyst"
    workspace_path: str = ""
    project_id: str | None = None
    device_token: str = ""
    server_url: str = ""


@dataclass(frozen=True)
class TaskResult:
    draft_text: str
    source_message: int | None = 0
    quote: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    runner_version: str = ""
    diff_text: str = ""
    changed_files: list[str] = field(default_factory=list)
    command_results: list[dict[str, Any]] = field(default_factory=list)


PermissionCallback = Callable[[PermissionPrompt], bool]
EventCallback = Callable[[str, dict[str, Any]], None]


class RuntimeAdapter(Protocol):
    runner_id: str
    license: str

    def prepare_workspace(self, task: TaskRequest, work_dir: Path) -> dict[str, Any]: ...
    def build_command(self, task: TaskRequest, work_dir: Path) -> list[str]: ...
    def execute(
        self,
        task: TaskRequest,
        work_dir: Path,
        *,
        on_permission: PermissionCallback,
        on_event: EventCallback | None = None,
    ) -> TaskResult: ...
