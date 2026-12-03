"""Durable versioned Work Artifacts, Markdown export, and Seed Signature digest bridge."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from cli_anything.seedreflections.utils.seedreflections_backend import SeedReflectionsBackend


def list_artifacts(backend: SeedReflectionsBackend, *, artifact_type: str = "") -> dict[str, Any]:
    params = {"type": artifact_type} if artifact_type else None
    return backend.get("/api/v2/artifacts", params=params)


def get_artifact(backend: SeedReflectionsBackend, artifact_id: str) -> dict[str, Any]:
    return backend.get(f"/api/v2/artifacts/{artifact_id}")


def create_artifact(
    backend: SeedReflectionsBackend,
    *,
    title: str,
    content_md: str,
    kind: str = "plan",
    project_id: str | None = None,
    seed_id: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": kind,
        "title": title,
        "content_md": content_md,
    }
    if project_id:
        body["project_id"] = project_id
    if seed_id:
        body["seed_id"] = seed_id
    return backend.post("/api/v2/artifacts", json_body=body)


def update_artifact(
    backend: SeedReflectionsBackend,
    artifact_id: str,
    *,
    title: str,
    content_md: str,
) -> dict[str, Any]:
    return backend.put(
        f"/api/v2/artifacts/{artifact_id}",
        json_body={"title": title, "content_md": content_md},
    )


def export_artifact(
    backend: SeedReflectionsBackend,
    artifact_id: str,
    *,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    data = backend.get(f"/api/v2/artifacts/{artifact_id}/export")
    if output_path:
        dest = Path(output_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(str(data.get("markdown") or ""), encoding="utf-8")
        data["written_to"] = str(dest)
    return data


def sign_artifact_bridge(backend: SeedReflectionsBackend, artifact_id: str) -> dict[str, Any]:
    return backend.post(f"/api/v2/artifacts/{artifact_id}/signature/bridge", json_body={})
