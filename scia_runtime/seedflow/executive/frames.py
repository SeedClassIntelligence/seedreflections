"""The three frames the SeedFlow Executive Engine produces, one per phase.

Phase 1 Domain Pattern Recognition  → CognitiveFrame   (domain insights, complexity assessment)
Phase 2 Strategic Synthesis         → StrategicFrame   (approach, recommendation, supporting analysis)
Phase 3 Validation & Quality        → ValidatedFrame   (validation results, quality metrics, verdict)

Each frame is built only from the previous frames and the shared substance, carries the SF
methodologies it satisfies (`covers`), and is hashed into the run's trace.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Item:
    """One finding in a frame: its text, how well it is established, and what it rests on."""
    text: str
    status: str = "inferred"          # confirmed | inferred | unresolved
    basis: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, e) -> "Item":
        return cls(e.text, e.status, [b for b in e.basis if b.startswith(("span:", "domain:"))][:3] or [e.id])


@dataclass
class Complexity:
    domain: str                        # clear | complicated | complex | chaotic | disorder
    score: int
    reasons: list[str]
    approach: str                      # the response pattern this domain calls for


@dataclass
class CognitiveFrame:
    intent: dict[str, Any]
    domains: list[dict[str, Any]]
    complexity: Complexity
    knowns: list[Item]
    unknowns: list[Item]
    stakeholders: list[dict[str, Any]]
    strengths: list[Item]
    constraints: list[Item]
    assumptions: list[Item]
    signals: list[Item]
    covers: list[str]


@dataclass
class StrategicFrame:
    approach: str
    rationale: str
    recommendation: list[Item]
    options: list[dict[str, Any]]
    criteria: list[dict[str, Any]]
    root_causes: list[Item]
    scenarios: list[Item]
    feedback_loops: list[Item]
    sequence: list[str]
    resources: dict[str, list[Item]]
    opportunities: list[Item]
    risks: list[Item]
    covers: list[str]
    skipped: dict[str, str]           # SF id → why the complexity assessment did not call for it


@dataclass
class ValidatedFrame:
    verdict: str
    status: str                        # validated | validated_with_conditions | not_validated | not_applicable
    validations: list[dict[str, Any]]
    quality: dict[str, Any]
    critical_failures: list[Item]
    conditions: list[Item]
    covers: list[str]


def frame_digest(frame) -> str:
    return hashlib.sha256(json.dumps(asdict(frame), sort_keys=True, default=str).encode()).hexdigest()
