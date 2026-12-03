"""Archive conversations, full-text search, multi-format import, and SeedBridge local connectors."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from cli_anything.seedreflections.utils.seedreflections_backend import SeedReflectionsBackend


def list_conversations(
    backend: SeedReflectionsBackend,
    *,
    query: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if query.strip():
        params["q"] = query.strip()
    return backend.get("/api/v2/conversations", params=params)


def get_conversation(backend: SeedReflectionsBackend, conversation_id: str) -> dict[str, Any]:
    return backend.get(f"/api/v2/conversations/{conversation_id}")


def import_file(backend: SeedReflectionsBackend, file_path: str | Path) -> dict[str, Any]:
    target = Path(file_path).expanduser().resolve()
    if target.suffix.lower() == ".json":
        return backend.upload_file("/api/v2/imports/json", target)
    return backend.upload_file("/api/v2/imports/upload", target)


def list_import_jobs(backend: SeedReflectionsBackend, limit: int = 20) -> dict[str, Any]:
    return backend.get("/api/v2/imports/jobs", params={"limit": limit})


def get_import_job(backend: SeedReflectionsBackend, job_id: str) -> dict[str, Any]:
    return backend.get(f"/api/v2/imports/jobs/{job_id}")


def seedbridge_manifest(backend: SeedReflectionsBackend) -> dict[str, Any]:
    return backend.get("/api/v2/seedbridge")


def seedbridge_connectors(backend: SeedReflectionsBackend) -> dict[str, Any]:
    return backend.get("/api/v2/connectors")


def seedbridge_preview(backend: SeedReflectionsBackend, provider: str, root_path: str) -> dict[str, Any]:
    return backend.post(
        "/api/v2/connectors/preview",
        json_body={"provider": provider, "root_path": root_path},
    )


def seedbridge_sync(backend: SeedReflectionsBackend, connector_id: str) -> dict[str, Any]:
    return backend.post(f"/api/v2/connectors/{connector_id}/sync", json_body={})
