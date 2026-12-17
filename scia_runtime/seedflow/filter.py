"""SeedFlow — the pre-model cognitive filter.

SeedFlow sits between the point where an inquiry enters and the model that will answer it.
It is model-agnostic: it never calls a model itself. An inquiry passes through three
filter layers, in order, with no methodology skipped:

    Layer 1  Understand  SF-01..SF-13  establish understanding
    Layer 2  Reason      SF-14..SF-30  transform understanding into validated reasoning
    Layer 3  Prepare     SF-31..SF-43  prepare that reasoning for accountable action

Two ways to use it:

compile(package)
    Deterministic, no model involved. Returns a FilteredInquiry whose messages carry the
    inquiry, its locked intent and the three-layer protocol, ready for any chat model.

run(package, examiner)
    The examiner is any callable that takes a prompt and returns text: a hosted model, a
    local model, a rules engine or a person. Each methodology (or each layer, with
    granularity="phase") is examined in order; its output becomes substance for the next.
    The result hands the downstream model the inquiry plus everything the filter
    established, separated into confirmed, inferred and unresolved understanding.

Guarantees the code enforces, taken from the specification:
  * Locked intent: the package is immutable; every stage record carries the intent digest
    and the run fails if it ever differs.
  * Deterministic participation: all 43 run in sequence. A stage that yields nothing, or
    whose examiner raises, is recorded as a preserved limitation, never skipped.
  * Traceability: each record is hash-chained to the one before it and cites the exact
    spec lines it came from; FilteredInquiry.verify() re-checks the chain.
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Iterator, Mapping

from scia_runtime.seedflow.registry import Methodology, Phase, Registry, load_registry

Examiner = Callable[[str], str]
DEPTHS = ("lean", "standard", "full")
GRANULARITIES = ("stage", "phase")
GENESIS = "0" * 64


def _digest(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()


@dataclass(frozen=True)
class CognitiveHandoffPackage:
    """What enters SeedFlow. Immutable: the filter deepens understanding of the intent, never changes it."""
    inquiry: str
    locked_intent: str = ""
    constraints: tuple[str, ...] = ()
    context: tuple[tuple[str, str], ...] = ()
    origin: str = ""

    def __post_init__(self):
        if not self.inquiry or not self.inquiry.strip():
            raise ValueError("a CognitiveHandoffPackage needs an inquiry")
        if not self.locked_intent:
            object.__setattr__(self, "locked_intent", self.inquiry.strip())
        object.__setattr__(self, "constraints", tuple(str(c) for c in self.constraints))
        object.__setattr__(self, "context", tuple((str(k), str(v)) for k, v in self.context))

    @classmethod
    def build(cls, inquiry: str, *, locked_intent: str = "", constraints: Iterable[str] = (),
              context: Mapping[str, Any] | None = None, origin: str = "") -> "CognitiveHandoffPackage":
        return cls(inquiry, locked_intent, tuple(constraints), tuple((context or {}).items()), origin)

    @property
    def intent_digest(self) -> str:
        return _digest(self.inquiry, self.locked_intent, *self.constraints, *(f"{k}={v}" for k, v in self.context))

    def render(self) -> str:
        lines = [f"ORIGINATING INQUIRY:\n{self.inquiry.strip()}", f"\nLOCKED INTENT (preserve; do not alter, substitute or reinterpret):\n{self.locked_intent.strip()}"]
        if self.constraints:
            lines.append("\nSTATED CONSTRAINTS:\n" + "\n".join(f"- {c}" for c in self.constraints))
        if self.context:
            lines.append("\nSUPPLIED CONTEXT:\n" + "\n".join(f"- {k}: {v}" for k, v in self.context))
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"inquiry": self.inquiry, "locked_intent": self.locked_intent, "constraints": list(self.constraints),
                "context": dict(self.context), "origin": self.origin, "intent_digest": self.intent_digest}


@dataclass(frozen=True)
class StageFrame:
    """What one methodology asks of the inquiry, rendered from the registry."""
    methodology: Methodology

    def render(self, depth: str = "full") -> str:
        m = self.methodology
        out = [f"{m.id} — {m.name} ({m.number:02d} of 43, Layer {m.phase}: {m.phase_name})",
               f"Responsibility: {m.responsibility}"]
        if depth == "lean":
            return "\n".join(out)
        if depth == "standard":
            out.append("Operations: " + "; ".join(o["operation"] for o in m.operations))
            out.append("Reflexive checks: " + "; ".join(r["examination"] for r in m.reflexive_examinations))
            return "\n".join(out)
        out.append("Operations (perform in order):")
        out += [f"  {i:02d}. {o['operation']} — {o['work']} → {o['result']}" for i, o in enumerate(m.operations, 1)]
        out.append("Reflexive examination (state any deficiency found):")
        out += [f"  - {r['examination']}: {r['deficiency']}" for r in m.reflexive_examinations]
        return "\n".join(out)


@dataclass
class StageRecord:
    id: str
    name: str
    phase: int
    status: str                 # "examined" | "limitation" | "compiled"
    output: str
    intent_digest: str
    prompt_digest: str
    output_digest: str
    previous: str
    digest: str
    source: str
    elapsed_ms: int = 0
    note: str = ""


@dataclass
class FilteredInquiry:
    package: CognitiveHandoffPackage
    mode: str                   # "compiled" | "examined"
    depth: str
    granularity: str
    records: list[StageRecord] = field(default_factory=list)
    protocol: str = ""

    @property
    def complete(self) -> bool:
        return len({r.id for r in self.records}) == 43 and all(r.status in ("examined", "compiled") for r in self.records)

    @property
    def limitations(self) -> list[StageRecord]:
        return [r for r in self.records if r.status == "limitation"]

    @property
    def head(self) -> str:
        return self.records[-1].digest if self.records else GENESIS

    def verify(self) -> bool:
        prev = GENESIS
        for r in self.records:
            if r.previous != prev or r.intent_digest != self.package.intent_digest:
                return False
            if r.output_digest != _digest(r.output):
                return False
            if r.digest != _digest(prev, r.id, r.status, r.intent_digest, r.prompt_digest, r.output_digest):
                return False
            prev = r.digest
        return True

    def substance(self, max_chars: int | None = None) -> str:
        """What the filter established, grouped by layer. Over max_chars, the newest findings stay
        whole and older ones are shortened, as when substance is carried between stages."""
        if max_chars is not None and sum(len(r.output) + 40 for r in self.records) > max_chars:
            return SeedFlowFilter._carry(self, max_chars)
        out, phase = [], None
        for r in self.records:
            if r.phase != phase:
                phase = r.phase
                out.append(f"\n=== LAYER {phase} ===")
            tag = " [LIMITATION]" if r.status == "limitation" else ""
            out.append(f"\n[{r.id} {r.name}]{tag}\n{r.output.strip()}")
        return "\n".join(out).strip()

    def to_messages(self) -> list[dict[str, str]]:
        """Chat messages for any downstream model (OpenAI-, Anthropic-, Ollama-style role/content)."""
        if self.mode == "compiled":
            return [{"role": "system", "content": self.protocol}, {"role": "user", "content": self.package.render()}]
        system = (
            "The inquiry below has passed through the SeedFlow filter: three layers (Understand, Reason, Prepare) "
            "and 43 methodologies, in order. Answer from that substance. Preserve the locked intent exactly. "
            "Keep confirmed, inferred and unresolved understanding distinct; do not present an inference as "
            "established. Where the filter preserved a limitation, carry it forward rather than resolve it by assumption."
        )
        if self.limitations:
            system += "\nLimitations preserved: " + ", ".join(f"{r.id} {r.name}" for r in self.limitations)
        user = f"{self.package.render()}\n\nSEEDFLOW SUBSTANCE:\n{self.substance()}"
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def to_prompt(self) -> str:
        return "\n\n".join(f"[{m['role'].upper()}]\n{m['content']}" for m in self.to_messages())

    def to_dict(self) -> dict[str, Any]:
        return {"package": self.package.to_dict(), "mode": self.mode, "depth": self.depth, "granularity": self.granularity,
                "complete": self.complete, "verified": self.verify(), "head": self.head,
                "limitations": [r.id for r in self.limitations], "records": [asdict(r) for r in self.records],
                "messages": self.to_messages()}


class SeedFlowFilter:
    def __init__(self, registry: Registry | None = None):
        self.registry = registry or load_registry()

    @property
    def layers(self) -> tuple[Phase, ...]:
        return self.registry.phases

    # ---- protocol text -------------------------------------------------------------
    def protocol(self, depth: str = "lean") -> str:
        if depth not in DEPTHS:
            raise ValueError(f"depth must be one of {DEPTHS}")
        out = [
            "SEEDFLOW FILTER — the inquiry is to be carried through three cognitive layers before any answer is formed.",
            "Rules: (1) preserve the locked intent; never substitute your own objective for it. (2) Pass through every "
            "methodology in order; none may be skipped because the inquiry looks simple. (3) Keep confirmed, inferred and "
            "unresolved understanding distinct. (4) Where nothing can be established, state the limitation instead of assuming. "
            "(5) Each methodology adds substance; it does not solve the inquiry on its own.",
        ]
        for phase in self.layers:
            out.append(f"\n## LAYER {phase.number} — {phase.name.upper()}: {phase.responsibility}")
            out += [StageFrame(m).render(depth) for m in phase.methodologies]
        out.append("\nAfter Layer 3, give the answer, then list what remains unresolved.")
        return "\n".join(out)

    # ---- deterministic, model-free -------------------------------------------------
    def compile(self, package: CognitiveHandoffPackage | str, depth: str = "lean") -> FilteredInquiry:
        pkg = package if isinstance(package, CognitiveHandoffPackage) else CognitiveHandoffPackage.build(package)
        protocol = self.protocol(depth)
        result = FilteredInquiry(pkg, "compiled", depth, "protocol", protocol=protocol)
        for m in self.registry:
            frame = StageFrame(m).render(depth)
            self._append(result, m, "compiled", frame, frame)
        return result

    # ---- examined by any model or person -------------------------------------------
    def stage_prompt(self, package: CognitiveHandoffPackage, m: Methodology, carried: str) -> str:
        return "\n".join([
            f"SEEDFLOW — Layer {m.phase}: {m.phase_name} · {m.id} {m.name} ({m.number:02d} of 43)",
            "", package.render(), "",
            "SUBSTANCE ESTABLISHED BY PRECEDING METHODOLOGIES:", carried or "(none: this is the first methodology)", "",
            StageFrame(m).render("full"), "",
            "RETURN: only the intellectual substance this methodology adds, under the headings CONFIRMED, INFERRED and "
            "UNRESOLVED, then REFLEXIVE FINDINGS. Do not answer or solve the inquiry. If nothing can be established, "
            "say so and name the limitation.",
        ])

    def phase_prompt(self, package: CognitiveHandoffPackage, phase: Phase, carried: str) -> str:
        frames = "\n\n".join(StageFrame(m).render("standard") for m in phase.methodologies)
        ids = ", ".join(m.id for m in phase.methodologies)
        return "\n".join([
            f"SEEDFLOW — Layer {phase.number}: {phase.name} ({ids})", f"Layer responsibility: {phase.responsibility}",
            "", package.render(), "",
            "SUBSTANCE ESTABLISHED BY PRECEDING LAYERS:", carried or "(none: this is the first layer)", "",
            frames, "",
            "RETURN: one section per methodology, each starting with its id on its own line in the form "
            "'### SF-NN', under the headings CONFIRMED, INFERRED, UNRESOLVED and REFLEXIVE FINDINGS. Cover every methodology "
            "listed; none may be skipped. Do not answer or solve the inquiry.",
        ])

    def run(self, package: CognitiveHandoffPackage | str, examiner: Examiner, *, granularity: str = "stage",
            carry_chars: int = 24000, on_stage: Callable[[StageRecord], None] | None = None, preface: str = "") -> FilteredInquiry:
        result: FilteredInquiry | None = None
        for kind, item in self.steps(package, examiner, granularity=granularity, carry_chars=carry_chars, preface=preface):
            if kind == "record" and on_stage:
                on_stage(item)
            elif kind == "result":
                result = item
        assert result is not None
        return result

    def steps(self, package: CognitiveHandoffPackage | str, examiner: Examiner, *, granularity: str = "stage",
              carry_chars: int = 24000, preface: str = "") -> Iterator[tuple[str, Any]]:
        """run() as a stream, for callers that report progress while examining. Yields
        ("start", Methodology | Phase) before each examination, ("record", StageRecord) after it,
        and finally ("result", FilteredInquiry)."""
        if granularity not in GRANULARITIES:
            raise ValueError(f"granularity must be one of {GRANULARITIES}")
        pkg = package if isinstance(package, CognitiveHandoffPackage) else CognitiveHandoffPackage.build(package)
        digest_at_entry = pkg.intent_digest
        result = FilteredInquiry(pkg, "examined", "full" if granularity == "stage" else "standard", granularity)
        # A preface (e.g. substance the native methodologies computed) precedes whatever the examiner establishes.
        carry = lambda: "\n\n".join(x for x in (preface.strip(), self._carry(result, carry_chars)) if x)

        if granularity == "stage":
            for m in self.registry:
                yield ("start", m)
                prompt = self.stage_prompt(pkg, m, carry())
                output, status, note, ms = self._examine(examiner, prompt)
                rec = self._append(result, m, status, prompt, output, ms, note)
                self._guard(pkg, digest_at_entry)
                yield ("record", rec)
        else:
            for phase in self.layers:
                yield ("start", phase)
                prompt = self.phase_prompt(pkg, phase, carry())
                output, status, note, ms = self._examine(examiner, prompt)
                parts = _split_by_id(output) if status == "examined" else {}
                for m in phase.methodologies:
                    text = parts.get(m.id, "").strip()
                    st, nt = (status, note) if status == "limitation" else (("examined", "") if text else ("limitation", "examiner returned no section for this methodology"))
                    rec = self._append(result, m, st, prompt, text or nt, ms if m is phase.methodologies[0] else 0, nt)
                    yield ("record", rec)
                self._guard(pkg, digest_at_entry)
        yield ("result", result)

    # ---- internals ----------------------------------------------------------------
    @staticmethod
    def _examine(examiner: Examiner, prompt: str) -> tuple[str, str, str, int]:
        t0 = time.monotonic()
        try:
            out = examiner(prompt)
        except Exception as exc:  # preserved as a limitation: participation is deterministic, not optional
            return f"Examination could not be performed: {type(exc).__name__}: {exc}", "limitation", "examiner raised", int((time.monotonic() - t0) * 1000)
        ms = int((time.monotonic() - t0) * 1000)
        out = "" if out is None else str(out)
        if not out.strip():
            return "No substance could be established; this limitation is preserved.", "limitation", "empty examination", ms
        return out, "examined", "", ms

    @staticmethod
    def _guard(pkg: CognitiveHandoffPackage, digest_at_entry: str) -> None:
        if pkg.intent_digest != digest_at_entry:
            raise RuntimeError("SeedFlow locked intent changed during filtering")

    @staticmethod
    def _append(result: FilteredInquiry, m: Methodology, status: str, prompt: str, output: str,
                ms: int = 0, note: str = "") -> StageRecord:
        prev = result.head
        intent = result.package.intent_digest
        p_d, o_d = _digest(prompt), _digest(output)
        rec = StageRecord(m.id, m.name, m.phase, status, output, intent, p_d, o_d, prev,
                          _digest(prev, m.id, status, intent, p_d, o_d), m.cite(), ms, note)
        result.records.append(rec)
        return rec

    @staticmethod
    def _carry(result: FilteredInquiry, budget: int) -> str:
        """Prior substance for the next stage: newest in full, older ones shortened, within budget."""
        blocks, used = [], 0
        for r in reversed(result.records):
            block = f"[{r.id} {r.name}]{' [LIMITATION]' if r.status == 'limitation' else ''}\n{r.output.strip()}"
            if used + len(block) > budget:
                block = block[: max(0, min(600, budget - used))].rstrip() + " …"
            if used >= budget:
                blocks.append(f"[{r.id} {r.name}] (carried in earlier layers; omitted for length)")
                continue
            blocks.append(block)
            used += len(block)
        return "\n\n".join(reversed(blocks))


def _split_by_id(text: str) -> dict[str, str]:
    parts: dict[str, str] = {}
    matches = list(re.finditer(r"^\s*#*\s*\**\s*(SF-\d{2})\b.*$", text, re.M))
    for i, mt in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        parts.setdefault(mt.group(1), text[mt.end():end])
    return parts


def filter_inquiry(inquiry: str, examiner: Examiner | None = None, **kw) -> FilteredInquiry:
    """One-call entry: compile when no examiner is given, otherwise run."""
    f = SeedFlowFilter()
    if examiner is None:
        return f.compile(inquiry, depth=kw.get("depth", "lean"))
    return f.run(inquiry, examiner, **kw)


__all__ = ["CognitiveHandoffPackage", "Examiner", "FilteredInquiry", "SeedFlowFilter", "StageFrame",
           "StageRecord", "filter_inquiry"]
