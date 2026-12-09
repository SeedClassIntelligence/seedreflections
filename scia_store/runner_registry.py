"""Pluggable agent runner registry and capability scopes for SeedReflections.

Separates model inference from execution runtimes so SeedReflections can drive
built-in streaming sessions, permissive local companions (OpenCode, Goose,
OpenMausBot), and future hosted isolated sandboxes over one job/permission bus.
"""
from __future__ import annotations

from dataclasses import dataclass
import shutil


CAPABILITY_SCOPES = frozenset({
    "archive_read_draft",   # Scoped MCP source read + reviewed draft/proposal return
    "project_sandbox",      # Reserved: requires OS/container isolation + interactive tool-approval relay (disabled for local companions)
    "external_tools",       # Explicit OAuth/MCP external service tools (Drive, GitHub, Gmail)
})


@dataclass(frozen=True)
class RunnerSpec:
    id: str
    display_name: str
    license: str
    execution_location: str        # "server" | "local_companion" | "hosted_sandbox"
    allowed_scopes: frozenset[str]
    supports_streaming: bool
    requires_device_pairing: bool
    default_scope: str = "archive_read_draft"
    binary_name: str = ""
    verified_version: str = ""

    def to_public_dict(self) -> dict:
        if self.execution_location == "server":
            installed = True
            binary_path = "builtin"
        elif self.id == "seed_coder":
            installed = True
            binary_path = "builtin-python"
        elif self.binary_name:
            found = shutil.which(self.binary_name)
            installed = bool(found)
            binary_path = found or ""
        else:
            installed = False
            binary_path = ""
        return {
            "id": self.id,
            "display_name": self.display_name,
            "license": self.license,
            "execution_location": self.execution_location,
            "allowed_scopes": sorted(self.allowed_scopes),
            "default_scope": self.default_scope,
            "supports_streaming": self.supports_streaming,
            "requires_device_pairing": self.requires_device_pairing,
            "installed": installed,
            "binary_path": binary_path,
            "verified_version": self.verified_version,
        }


RUNNERS: dict[str, RunnerSpec] = {
    "builtin": RunnerSpec(
        id="builtin",
        display_name="SeedReflections Built-in Workspace Agent",
        license="First-party",
        execution_location="server",
        allowed_scopes=frozenset({"archive_read_draft", "external_tools"}),
        supports_streaming=True,
        requires_device_pairing=False,
    ),
    "seed_coder": RunnerSpec(
        id="seed_coder",
        display_name="SeedCoder Local Repo Companion",
        license="MIT",
        execution_location="local_companion",
        allowed_scopes=frozenset({"project_sandbox", "archive_read_draft"}),
        default_scope="project_sandbox",
        supports_streaming=True,
        requires_device_pairing=True,
        verified_version="1.0.0",
    ),
    "opencode": RunnerSpec(
        id="opencode",
        display_name="OpenCode Local Companion",
        license="MIT",
        execution_location="local_companion",
        # project_sandbox stays disabled until real OS/container isolation and tool-level approval relay are implemented.
        allowed_scopes=frozenset({"archive_read_draft"}),
        supports_streaming=True,
        requires_device_pairing=True,
        binary_name="opencode",
        verified_version="1.19.6",
    ),
    "goose": RunnerSpec(
        id="goose",
        display_name="Goose MCP Agent Companion",
        license="Apache-2.0",
        execution_location="local_companion",
        # project_sandbox stays disabled until real OS/container isolation and tool-level approval relay are implemented.
        allowed_scopes=frozenset({"archive_read_draft"}),
        supports_streaming=True,
        requires_device_pairing=True,
        binary_name="goose",
    ),
    "openmausbot": RunnerSpec(
        id="openmausbot",
        display_name="OpenMausBot Experimental Companion",
        license="MIT",
        execution_location="local_companion",
        allowed_scopes=frozenset({"archive_read_draft"}),
        supports_streaming=False,
        requires_device_pairing=True,
    ),
    "hosted_sandbox": RunnerSpec(
        id="hosted_sandbox",
        display_name="SeedReflections Isolated Cloud Sandbox",
        license="MIT / Apache-2.0",
        execution_location="hosted_sandbox",
        allowed_scopes=frozenset({"archive_read_draft"}),
        supports_streaming=True,
        requires_device_pairing=False,
    ),
}


def get_runner(runner_id: str) -> RunnerSpec | None:
    return RUNNERS.get(str(runner_id or "").strip().lower())


def validate_runner_and_scope(runner_id: str, scope: str = "archive_read_draft") -> tuple[str, str]:
    spec = get_runner(runner_id)
    if spec is None:
        raise ValueError(f"Unsupported runner: {runner_id}")
    normalized_scope = str(scope or spec.default_scope).strip().lower()
    if normalized_scope not in CAPABILITY_SCOPES:
        raise ValueError(f"Unsupported capability scope: {normalized_scope}")
    if normalized_scope not in spec.allowed_scopes:
        raise ValueError(f"Runner '{spec.id}' does not permit scope '{normalized_scope}'")
    return spec.id, normalized_scope


def list_runners() -> list[dict]:
    return [spec.to_public_dict() for spec in RUNNERS.values()]
