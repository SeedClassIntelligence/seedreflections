"""Base class for the 43 native methodologies.

A methodology declares its procedural operations with @op("<spec operation name>") and its
reflexive examinations with @reflex("<spec examination name>"). Both names are resolved
against the specification registry when the class is bound, so every executed operation and
every reflexive check is one the spec actually defines (tests enforce this). Operations run in
declaration order, which follows the spec's own order.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable

from scia_runtime.seedflow.native import knowledge as K
from scia_runtime.seedflow.native.substance import CONFIRMED, INFERRED, UNRESOLVED, Element, Substance
from scia_runtime.seedflow.native.text import Span
from scia_runtime.seedflow.registry import Methodology


def op(name: str) -> Callable:
    def mark(fn):
        fn._seedflow_op = name
        return fn
    return mark


def reflex(name: str) -> Callable:
    def mark(fn):
        fn._seedflow_reflex = name
        return fn
    return mark


def _short(name: str) -> str:
    return re.sub(r"\s+(examination|integrity)$", "", name.strip(), flags=re.I).lower()


def resolve(name: str, candidates: Iterable[str]) -> str | None:
    cands = list(candidates)
    for c in cands:
        if c.lower() == name.lower():
            return c
    for c in cands:
        if _short(c) == _short(name):
            return c
    return None


class NativeMethodology:
    id: str = ""

    def __init__(self, spec: Methodology):
        if spec.id != self.id:
            raise ValueError(f"{type(self).__name__} is {self.id}, bound to {spec.id}")
        self.spec = spec
        ops_spec = [o["operation"] for o in spec.operations]
        ref_spec = [r["examination"] for r in spec.reflexive_examinations]
        self.ops: list[tuple[str, Callable[[Substance], Any]]] = []
        self.reflexes: list[tuple[str, Callable[[Substance], tuple[bool, str]]]] = []
        self.unresolved_names: list[str] = []
        for attr in type(self).__dict__.values():  # definition order
            if hasattr(attr, "_seedflow_op"):
                name = resolve(attr._seedflow_op, ops_spec)
                if name is None:
                    self.unresolved_names.append(f"operation {attr._seedflow_op!r}")
                self.ops.append((name or attr._seedflow_op, attr.__get__(self)))
            if hasattr(attr, "_seedflow_reflex"):
                name = resolve(attr._seedflow_reflex, ref_spec)
                if name is None:
                    self.unresolved_names.append(f"reflexive {attr._seedflow_reflex!r}")
                self.reflexes.append((name or attr._seedflow_reflex, attr.__get__(self)))

    @property
    def name(self) -> str:
        return self.spec.name

    # ---- running --------------------------------------------------------------------
    def examine(self, s: Substance) -> dict[str, Any]:
        receipt = {"by": self.id, "name": self.name, "operations": [], "checks": []}
        for name, fn in self.ops:
            before_e, before_l = len(s.elements), len(s.links)
            fn(s)
            receipt["operations"].append({"operation": name, "elements": len(s.elements) - before_e, "links": len(s.links) - before_l})
        for name, fn in self.reflexes:
            passed, detail = fn(s)
            s.check(self.id, name, passed, detail)
            receipt["checks"].append({"examination": name, "passed": bool(passed)})
        s.receipts.append(receipt)
        return receipt

    # ---- helpers for subclasses ----------------------------------------------------------
    def add(self, s: Substance, kind: str, text: str, status: str, basis: Iterable[str] = (), **attrs) -> Element:
        return s.add(kind, text, status, self.id, basis, **attrs)

    def confirmed(self, s: Substance, kind: str, span: Span, **attrs) -> Element:
        return self.add(s, kind, span.text, CONFIRMED, [span.basis], **attrs)

    def inferred(self, s: Substance, kind: str, text: str, basis: Iterable[str], **attrs) -> Element:
        return self.add(s, kind, text, INFERRED, basis, **attrs)

    def unresolved(self, s: Substance, kind: str, text: str, basis: Iterable[str] = (), **attrs) -> Element:
        return self.add(s, kind, text, UNRESOLVED, basis, **attrs)

    @staticmethod
    def domains(s: Substance) -> list[tuple[str, dict[str, Any]]]:
        return [(k, K.PROFILES[k]) for k in s.facts.get("domains", [])]

    @staticmethod
    def undertaking(s: Substance) -> bool:
        """Planning templates apply only when the inquiry contemplates action (SF-01 decides)."""
        return s.facts.get("inquiry_type") == "undertaking" or bool(s.facts.get("domains"))

    @staticmethod
    def dbasis(key: str) -> str:
        return f"domain:{key}"

    @staticmethod
    def intent_basis(s: Substance) -> list[str]:
        return [e.id for e in s.of("intent")][:1]

    def mine(self, s: Substance, *kinds: str) -> list[Element]:
        return s.of(*kinds, by=self.id)

    # ---- rendering ------------------------------------------------------------------------
    def render(self, s: Substance, limit: int = 14) -> str:
        own = s.of(by=self.id)
        lines = []
        for status, head in ((CONFIRMED, "CONFIRMED"), (INFERRED, "INFERRED"), (UNRESOLVED, "UNRESOLVED")):
            items = [e for e in own if e.status == status]
            if items:
                lines.append(head)
                lines += [f"- {e.kind.replace('_', ' ')}: {e.text}" for e in items[:limit]]
                if len(items) > limit:
                    lines.append(f"- … {len(items) - limit} more")
        checks = [c for c in s.checks if c.by == self.id]
        if checks:
            lines.append("REFLEXIVE FINDINGS")
            lines += [f"- {c.name}: {'holds' if c.passed else 'DEFICIENCY'} — {c.detail}" for c in checks]
        return "\n".join(lines) if lines else "No substance could be established from the available information."
