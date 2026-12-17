"""Run the 43 native methodologies, in specification order, with no model involved.

The result is a FilteredInquiry like the other SeedFlow modes (same hash-chained trace, same
locked-intent binding, same hand-off messages), plus the full Substance: every element,
link, reflexive check and receipt the methodologies produced.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from scia_runtime.seedflow.filter import CognitiveHandoffPackage, FilteredInquiry, SeedFlowFilter
from scia_runtime.seedflow.native import prepare, reason, understand
from scia_runtime.seedflow.native.methodology import NativeMethodology
from scia_runtime.seedflow.native.substance import Substance
from scia_runtime.seedflow.registry import Registry, load_registry

CLASSES: list[type[NativeMethodology]] = understand.LAYER + reason.LAYER + prepare.LAYER


@dataclass
class NativeResult:
    filtered: FilteredInquiry
    substance: Substance
    methodologies: list[NativeMethodology]
    elapsed_ms: int

    def brief(self) -> str:
        """The few findings the answering model most needs, ahead of the full per-methodology substance."""
        s = self.substance
        pick = lambda kind, n=4: [e.text for e in s.of(kind)][:n]
        parts = []
        for label, kind, n in (("Intent", "intent_structure", 1), ("Purpose", "purpose", 2), ("Readiness", "readiness_verdict", 1),
                               ("Feasibility", "feasibility_verdict", 1), ("Critical uncertainties", "critical_uncertainty", 2),
                               ("Lead arrangement", "architecture", 1), ("Highest-criticality failure modes", "critical_failure", 3),
                               ("Conflicts", "conflict", 3), ("Bias signals", "bias_signal", 3)):
            items = pick(kind, n)
            if items:
                parts.append(f"{label}: " + " | ".join(items))
        return "\n".join(parts)

    def handoff(self, max_chars: int = 12000) -> str:
        """Every methodology's findings within one budget: each of the 43 gets an equal share, filled in order of
        weight (confirmed, then unresolved, then deficiencies, then inferred), so no layer is crowded out."""
        from scia_runtime.seedflow.native.substance import CONFIRMED, INFERRED, UNRESOLVED
        s = self.substance
        share = max(160, max_chars // 43)
        out, phase = [], 0
        for m in self.methodologies:
            if m.spec.phase != phase:
                phase = m.spec.phase
                out.append(f"\n== LAYER {phase}: {m.spec.phase_name.upper()} ==")
            own = [e for e in s.of(by=m.id) if e.kind not in ("inquiry", "intent", "statement")]  # the model already has the inquiry
            fails = [c for c in s.checks if c.by == m.id and not c.passed]
            lab = lambda e: f"{e.kind.replace('_', ' ')}: {e.text}"
            lines = list(dict.fromkeys([f"+ {lab(e)}" for e in own if e.status == CONFIRMED] + [f"? {lab(e)}" for e in own if e.status == UNRESOLVED]
                                       + [f"! {c.name}: {c.detail}" for c in fails] + [f"~ {lab(e)}" for e in own if e.status == INFERRED]))
            block, used = [f"[{m.id} {m.name}]"], 0
            for ln in lines:
                ln = ln if len(ln) <= 150 else ln[:147] + "…"
                if used + len(ln) > share:
                    block.append(f"  (+{len(lines) - len(block) + 1} more)")
                    break
                block.append("  " + ln)
                used += len(ln)
            out.append("\n".join(block))
        return "Legend: + confirmed (the inquiry's words)  ? unresolved  ! reflexive deficiency  ~ inferred\n" + "\n".join(out).strip()

    def to_dict(self) -> dict[str, Any]:
        return {"filtered": self.filtered.to_dict(), "substance": self.substance.to_dict(), "elapsed_ms": self.elapsed_ms, "brief": self.brief()}


class NativeSeedFlow:
    def __init__(self, registry: Registry | None = None):
        self.registry = registry or load_registry()
        self.methodologies = [cls(self.registry.get(cls.id)) for cls in CLASSES]
        ids = [m.id for m in self.methodologies]
        if ids != [f"SF-{n:02d}" for n in range(1, 44)]:
            raise RuntimeError(f"native methodologies out of order: {ids}")

    def steps(self, package: CognitiveHandoffPackage | str):
        """Yields ("record", StageRecord) after each methodology, then ("result", NativeResult)."""
        pkg = package if isinstance(package, CognitiveHandoffPackage) else CognitiveHandoffPackage.build(package)
        digest_at_entry = pkg.intent_digest
        s = Substance(pkg.inquiry, pkg.locked_intent)
        result = FilteredInquiry(pkg, "native", "native", "stage")
        t0 = time.monotonic()
        for m in self.methodologies:
            t = time.monotonic()
            note, status = "", "examined"
            try:
                before = len(s.elements)
                m.examine(s)
                if len(s.elements) == before:
                    kind = s.facts.get("inquiry_type", "statement")
                    s.add("limitation", f"{m.name} could establish nothing for this {kind} inquiry from the available information", "unresolved", m.id, ["rule:deterministic-participation"])
                output = m.render(s)
            except Exception as exc:  # deterministic participation: a failure is preserved, never skipped
                status, note = "limitation", f"{type(exc).__name__}: {exc}"
                output = f"Examination could not be completed: {note}"
            rec = SeedFlowFilter._append(result, m.spec, status, f"native:{m.id}:{s.digest()}", output, int((time.monotonic() - t) * 1000), note)
            SeedFlowFilter._guard(pkg, digest_at_entry)
            yield ("record", rec)
        yield ("result", NativeResult(result, s, self.methodologies, int((time.monotonic() - t0) * 1000)))

    def run(self, package: CognitiveHandoffPackage | str, on_stage: Callable | None = None) -> NativeResult:
        out = None
        for kind, item in self.steps(package):
            if kind == "record" and on_stage:
                on_stage(item)
            elif kind == "result":
                out = item
        return out
