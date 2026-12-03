"""Candidate finding analysis, human Review inbox decisions, and audit history."""
from __future__ import annotations

from typing import Any

from cli_anything.seedreflections.utils.seedreflections_backend import SeedReflectionsBackend


def list_candidates(
    backend: SeedReflectionsBackend,
    *,
    status: str = "pending",
    limit: int = 50,
) -> dict[str, Any]:
    return backend.get("/api/v2/candidates", params={"status": status, "limit": limit})


def analyze_conversation(backend: SeedReflectionsBackend, conversation_id: str) -> dict[str, Any]:
    return backend.post("/api/v2/candidates/analyze", json_body={"conversation_id": conversation_id})


def review_candidate(
    backend: SeedReflectionsBackend,
    candidate_id: str,
    decision: str,
    *,
    note: str = "",
) -> dict[str, Any]:
    return backend.post(
        f"/api/v2/candidates/{candidate_id}/review",
        json_body={"decision": decision, "note": note},
    )


def candidate_history(backend: SeedReflectionsBackend, candidate_id: str) -> dict[str, Any]:
    return backend.get(f"/api/v2/candidates/{candidate_id}/history")
