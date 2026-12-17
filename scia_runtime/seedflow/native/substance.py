"""The cumulative intellectual substance that the 43 native methodologies build, in order.

Every element records what it is (kind), how well it is established (status), which
methodology produced it (by), and what it rests on (basis: spans of the inquiry text or
ids of earlier elements). Nothing is ever removed or overwritten: later methodologies add
qualifications, links and new elements, so the whole derivation stays reconstructable.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

CONFIRMED = "confirmed"      # stated in the inquiry (has a span)
INFERRED = "inferred"        # derived from confirmed elements or from encoded domain knowledge
UNRESOLVED = "unresolved"    # required for the undertaking but not established
STATUSES = (CONFIRMED, INFERRED, UNRESOLVED)


@dataclass
class Element:
    id: str
    kind: str
    text: str
    status: str
    by: str
    basis: list[str] = field(default_factory=list)       # element ids, "span:a-b" or "domain:<profile>"
    attrs: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "text": self.text, "status": self.status, "by": self.by,
                "basis": list(self.basis), "attrs": self.attrs}


@dataclass
class Link:
    src: str
    rel: str
    dst: str
    by: str
    attrs: dict[str, Any] = field(default_factory=dict)


@dataclass
class Check:
    """One reflexive examination: what was examined, whether it held, and why."""
    by: str
    name: str
    passed: bool
    detail: str


class Substance:
    def __init__(self, inquiry: str, locked_intent: str):
        self.inquiry = inquiry
        self.locked_intent = locked_intent
        self.elements: dict[str, Element] = {}
        self.links: list[Link] = []
        self.checks: list[Check] = []
        self.receipts: list[dict[str, Any]] = []
        self.facts: dict[str, Any] = {}      # shared computed results (graphs, scores, domain profiles)
        self._counter = 0

    # ---- writing ------------------------------------------------------------------
    def add(self, kind: str, text: str, status: str, by: str, basis: Iterable[str] = (), **attrs) -> Element:
        if status not in STATUSES:
            raise ValueError(status)
        text = " ".join(str(text).split())
        for e in self.elements.values():   # the same finding by the same methodology is one element
            if e.kind == kind and e.by == by and e.text.lower() == text.lower():
                for b in basis:
                    if b not in e.basis:
                        e.basis.append(b)
                return e
        self._counter += 1
        el = Element(f"E{self._counter:04d}", kind, text, status, by, list(dict.fromkeys(basis)), dict(attrs))
        self.elements[el.id] = el
        return el

    def link(self, src: Element | str, rel: str, dst: Element | str, by: str, **attrs) -> None:
        s = src.id if isinstance(src, Element) else src
        d = dst.id if isinstance(dst, Element) else dst
        if not any(l.src == s and l.rel == rel and l.dst == d for l in self.links):
            self.links.append(Link(s, rel, d, by, dict(attrs)))

    def check(self, by: str, name: str, passed: bool, detail: str) -> Check:
        c = Check(by, name, bool(passed), detail)
        self.checks.append(c)
        return c

    # ---- reading ------------------------------------------------------------------
    def of(self, *kinds: str, status: str | None = None, by: str | None = None) -> list[Element]:
        return [e for e in self.elements.values()
                if (not kinds or e.kind in kinds) and (status is None or e.status == status) and (by is None or e.by == by)]

    def get(self, eid: str) -> Element:
        return self.elements[eid]

    def linked(self, el: Element | str, rel: str | None = None, reverse: bool = False) -> list[Element]:
        i = el.id if isinstance(el, Element) else el
        out = []
        for l in self.links:
            if (rel is None or l.rel == rel) and (l.dst == i if reverse else l.src == i):
                out.append(self.elements[l.src if reverse else l.dst])
        return out

    def span_text(self, basis: str) -> str:
        a, b = (int(x) for x in basis[5:].split("-"))
        return self.inquiry[a:b]

    def roots(self, el: Element, _seen: set[str] | None = None) -> set[str]:
        """Every inquiry span or domain source an element ultimately rests on."""
        seen = _seen if _seen is not None else set()
        out: set[str] = set()
        if el.id in seen:
            return out
        seen.add(el.id)
        for b in el.basis:
            if b.startswith(("span:", "domain:", "rule:")):
                out.add(b)
            elif b in self.elements:
                out |= self.roots(self.elements[b], seen)
        return out

    def digest(self) -> str:
        data = {"e": [e.to_dict() for e in self.elements.values()],
                "l": [(l.src, l.rel, l.dst, l.by) for l in self.links],
                "c": [(c.by, c.name, c.passed, c.detail) for c in self.checks]}
        return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {"inquiry": self.inquiry, "locked_intent": self.locked_intent,
                "elements": [e.to_dict() for e in self.elements.values()],
                "links": [{"src": l.src, "rel": l.rel, "dst": l.dst, "by": l.by, **({"attrs": l.attrs} if l.attrs else {})} for l in self.links],
                "checks": [c.__dict__ for c in self.checks], "receipts": self.receipts,
                "facts": {k: v for k, v in self.facts.items() if _jsonable(v)}, "digest": self.digest()}


def _jsonable(v: Any) -> bool:
    try:
        json.dumps(v)
        return True
    except TypeError:
        return False
