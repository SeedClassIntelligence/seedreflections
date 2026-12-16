"""Read-only access to the codified SeedFlow registry (built from docs/seedflow/ by
scripts/build_seedflow_registry.py)."""
from __future__ import annotations

import functools
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REGISTRY_PATH = Path(__file__).with_name("registry.json")


@dataclass(frozen=True)
class Methodology:
    """One SeedFlow methodology, exactly as the specification states it."""
    raw: dict[str, Any]

    @property
    def id(self) -> str:
        return self.raw["id"]

    @property
    def number(self) -> int:
        return self.raw["number"]

    @property
    def name(self) -> str:
        return self.raw["name"]

    @property
    def phase(self) -> int:
        return self.raw["phase"]

    @property
    def phase_name(self) -> str:
        return self.raw["phase_name"]

    @property
    def responsibility(self) -> str:
        return self.raw["methodological_responsibility"]

    @property
    def core_identity(self) -> str:
        return self.raw["core_identity"]

    @property
    def operations(self) -> list[dict[str, str]]:
        return self.raw["operations"]

    @property
    def reflexive_examinations(self) -> list[dict[str, str]]:
        return self.raw["reflexive_examinations"]

    @property
    def reasoning_mechanisms(self) -> list[dict[str, str]]:
        return self.raw["reasoning_mechanisms"]

    @property
    def source(self) -> dict[str, Any]:
        return self.raw["source"]

    def cite(self) -> str:
        s = self.source
        return f"{s['file']}:{s['lines'][0]}-{s['lines'][1]}"

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id, "number": self.number, "name": self.name, "phase": self.phase,
            "phase_name": self.phase_name, "responsibility": self.responsibility,
            "core_identity": self.core_identity, "operations": len(self.operations),
            "reflexive_examinations": len(self.reflexive_examinations),
            "reasoning_mechanisms": len(self.reasoning_mechanisms),
            "ontology_objects": len(self.raw["ontology_objects"]), "source": self.cite(),
        }


@dataclass(frozen=True)
class Phase:
    number: int
    key: str
    name: str
    responsibility: str
    methodologies: tuple[Methodology, ...]


class Registry:
    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.methodologies: tuple[Methodology, ...] = tuple(Methodology(m) for m in data["methodologies"])
        self._by_id = {m.id: m for m in self.methodologies}
        self.phases: tuple[Phase, ...] = tuple(
            Phase(p["number"], p["key"], p["name"], p["responsibility"],
                  tuple(self._by_id[i] for i in p["methodologies"]))
            for p in data["phases"]
        )
        if [m.number for m in self.methodologies] != list(range(1, 44)):
            raise ValueError("SeedFlow registry must hold SF-01..SF-43 in order")

    def get(self, ref: str | int) -> Methodology:
        key = f"SF-{int(ref):02d}" if isinstance(ref, int) or str(ref).isdigit() else str(ref).upper()
        if key not in self._by_id:
            raise KeyError(f"unknown SeedFlow methodology: {ref}")
        return self._by_id[key]

    def __iter__(self):
        return iter(self.methodologies)

    def __len__(self) -> int:
        return len(self.methodologies)


@functools.lru_cache(maxsize=1)
def load_registry(path: str | None = None) -> Registry:
    p = Path(path) if path else REGISTRY_PATH
    return Registry(json.loads(p.read_text(encoding="utf-8")))
