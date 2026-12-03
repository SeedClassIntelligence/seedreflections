"""Local companion runtimes (Built-in, OpenCode [MIT], Goose [Apache-2.0]) and pairing."""
from __future__ import annotations

from typing import Any

from cli_anything.seedreflections.utils.seedreflections_backend import SeedReflectionsBackend


def list_runners(backend: SeedReflectionsBackend) -> dict[str, Any]:
    return backend.get("/api/v2/runners")


def list_devices(backend: SeedReflectionsBackend) -> dict[str, Any]:
    return backend.get("/api/v2/companion/devices")


def request_pairing(backend: SeedReflectionsBackend, device_name: str = "workstation") -> dict[str, Any]:
    return backend.post("/api/v2/companion/pair/request", json_body={"device_name": device_name})


def list_jobs(backend: SeedReflectionsBackend) -> dict[str, Any]:
    return backend.get("/api/v2/companion/jobs")
