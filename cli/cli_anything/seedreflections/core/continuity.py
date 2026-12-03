"""Cross-AI Idea Continuity CLI helpers (clusters, compare, confirm)."""
from __future__ import annotations

from typing import Any

from cli_anything.seedreflections.utils.seedreflections_backend import SeedReflectionsBackend


def list_clusters(
    backend: SeedReflectionsBackend,
    *,
    query: str = "",
    cross_platform_only: bool = False,
    min_score: float = 0.14,
    limit: int = 15,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "cross_platform_only": "true" if cross_platform_only else "false",
        "min_score": min_score,
        "limit": limit,
    }
    if query.strip():
        params["q"] = query.strip()
    return backend.get("/api/v2/continuity/clusters", params=params)


def compare_cluster(
    backend: SeedReflectionsBackend,
    conversation_ids: list[str],
    *,
    topic: str = "",
    synthesize: bool = False,
    provider: str = "ollama",
    model: str = "qwen2.5:7b",
    billed: str = "platform",
) -> dict[str, Any]:
    return backend.post(
        "/api/v2/continuity/compare",
        json_body={
            "conversation_ids": conversation_ids,
            "topic": topic,
            "synthesize": synthesize,
            "provider": provider,
            "model": model,
            "billed": billed,
        },
    )


def confirm_seed(
    backend: SeedReflectionsBackend,
    *,
    title: str,
    conversation_ids: list[str],
    content_md: str = "",
    kind: str = "brief",
) -> dict[str, Any]:
    return backend.post(
        "/api/v2/continuity/confirm",
        json_body={
            "title": title,
            "conversation_ids": conversation_ids,
            "content_md": content_md,
            "kind": kind,
        },
    )
