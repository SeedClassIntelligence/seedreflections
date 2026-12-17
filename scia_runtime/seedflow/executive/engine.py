"""SeedFlow Executive Engine: the core cognitive processing pipeline.

Three phases, each producing a typed frame for the next:

1. Domain Pattern Recognition → CognitiveFrame
   Pattern recognition, domain classification, complexity analysis (Cynefin).
2. Strategic Synthesis → StrategicFrame
   Approach formulation follows the complexity domain; synthesis runs only as deep as it calls for.
3. Validation & Quality Assessment → ValidatedFrame
   Validation frameworks, risk analysis, quality metrics and a verdict.

The engine is model-agnostic and calls no model. Its operations are the native SF methodologies
(scia_runtime.seedflow.native), selected per phase and per complexity domain; the 43-methodology
specification is kept as a coverage map, not as 43 mandatory stages.
"""
from __future__ import annotations

import hashlib
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from scia_runtime.seedflow.executive.frames import (
    CognitiveFrame, Complexity, Item, StrategicFrame, ValidatedFrame, frame_digest,
)
from scia_runtime.seedflow.filter import CognitiveHandoffPackage
from scia_runtime.seedflow.native import knowledge as K
from scia_runtime.seedflow.native.engine import NativeSeedFlow
from scia_runtime.seedflow.native.substance import CONFIRMED, INFERRED, UNRESOLVED, Substance
from scia_runtime.seedflow.registry import Registry, load_registry

# Operations each phase runs (native methodologies), in specification order.
PHASE1 = ["SF-01", "SF-02", "SF-03", "SF-04", "SF-05", "SF-07", "SF-08", "SF-09", "SF-10", "SF-11", "SF-13"]
PHASE2_BY_DOMAIN = {
    "clear": ["SF-15", "SF-16", "SF-21", "SF-22", "SF-23", "SF-24", "SF-25", "SF-26", "SF-28", "SF-29"],
    "complicated": ["SF-15", "SF-16", "SF-17", "SF-21", "SF-22", "SF-23", "SF-24", "SF-25", "SF-26", "SF-28", "SF-29"],
    "complex": ["SF-14", "SF-15", "SF-16", "SF-17", "SF-19", "SF-20", "SF-21", "SF-22", "SF-23", "SF-24", "SF-25", "SF-26", "SF-27", "SF-28", "SF-29"],
    "chaotic": ["SF-16", "SF-24", "SF-28", "SF-29"],
    "disorder": [],
}
PHASE3 = ["SF-30", "SF-31", "SF-32", "SF-34", "SF-36", "SF-37", "SF-38", "SF-39", "SF-42", "SF-43"]
WHY_SKIPPED = {
    "SF-14": "scenario exploration is for complex situations, where cause and effect are only clear in hindsight",
    "SF-17": "opportunity search adds little where established practice applies",
    "SF-19": "system dynamics are for complex situations with feedback",
    "SF-20": "feedback loops are for complex situations",
    "SF-27": "novel approaches are for complex situations; ordered ones call for known practice",
    "SF-15": "in a crisis, stabilize before diagnosing", "SF-21": "in a crisis, act on the most direct option first",
    "SF-22": "in a crisis, there is no time to weigh criteria", "SF-23": "in a crisis, evaluation follows action",
    "SF-25": "in a crisis, optimization waits", "SF-26": "in a crisis, synthesis waits",
}
APPROACH = {
    "clear": ("Sense, categorize, respond: apply established practice.",
              "Cause and effect are evident; the right answer is known practice, applied carefully."),
    "complicated": ("Sense, analyze, respond: compare options against criteria with the relevant expertise.",
                    "Cause and effect can be worked out by analysis; there may be several good answers."),
    "complex": ("Probe, sense, respond: run small safe-to-fail pilots, amplify what works, dampen what does not.",
                "Outcomes depend on people and feedback; cause and effect are only clear in hindsight, so learn by acting."),
    "chaotic": ("Act, sense, respond: stabilize the situation first, then reassess.",
                "No stable cause and effect yet; the priority is to establish order."),
    "task": ("Do the task directly and completely, grounded in the material at hand; say plainly what could not be found or done.",
             "The request is addressed to the assistant; the deliverable is the answer itself."),
    "disorder": ("Clarify first: break the inquiry into parts before choosing an approach.",
                 "The inquiry does not yet establish enough to tell which kind of situation it is."),
}
CRISIS_RE = re.compile(r"\b(urgent|urgently|emergency|crisis|immediately|asap|right now|outage|is down|collapsed|eviction notice|shut off|evicted|danger|unsafe|threatened)\b", re.I)
SIGNAL_RE = re.compile(r"\b(frustrated|worried|afraid|scared|stuck|overwhelmed|exhausted|tired|struggling|desperate|angry|hopeful|hope|excited|proud|ashamed|lost|confused|anxious|grieving|burned out|burnt out)\b", re.I)
CAPITAL = "aspirational, navigational, social, familial, linguistic and resistant"
# A request addressed to the assistant itself ("summarize this", "trace X", "draft a plan"): the deliverable is the answer.
TASK_RE = re.compile(r"^\s*(?:please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?|i\s+need\s+you\s+to\s+|help\s+me\s+)?"
                     r"(read|summari[sz]e|trace|find|list|compare|explain|show|search|compile|draft|write|review|check|extract|translate|fix|debug|"
                     r"audit|analy[sz]e|outline|rewrite|edit|proofread|format|convert|calculate|describe|tell|give|map|organi[sz]e|sort|rank|"
                     r"correlate|recall|remind|look\s+up|pull|gather|break\s+down|walk\s+me\s+through|just)\b", re.I)


@dataclass
class ExecutiveTrace:
    """Hash chain over the three frames; binds every frame to the locked intent."""
    intent_digest: str
    links: list[dict[str, str]] = field(default_factory=list)

    def add(self, phase: str, frame) -> None:
        prev = self.links[-1]["digest"] if self.links else "0" * 64
        d = frame_digest(frame)
        self.links.append({"phase": phase, "frame_digest": d, "previous": prev,
                           "digest": hashlib.sha256(f"{prev}|{phase}|{self.intent_digest}|{d}".encode()).hexdigest()})

    def verify(self, frames) -> bool:
        prev = "0" * 64
        if len(frames) != len(self.links):
            return False
        for link, frame in zip(self.links, frames):
            d = frame_digest(frame)
            if link["previous"] != prev or link["frame_digest"] != d:
                return False
            if link["digest"] != hashlib.sha256(f"{prev}|{link['phase']}|{self.intent_digest}|{d}".encode()).hexdigest():
                return False
            prev = link["digest"]
        return True

    @property
    def head(self) -> str:
        return self.links[-1]["digest"] if self.links else "0" * 64


@dataclass
class ExecutiveResult:
    package: CognitiveHandoffPackage
    cognitive: CognitiveFrame
    strategic: StrategicFrame
    validated: ValidatedFrame
    trace: ExecutiveTrace
    substance: Substance
    ran: list[str]
    elapsed_ms: int

    @property
    def frames(self):
        return [self.cognitive, self.strategic, self.validated]

    def verify(self) -> bool:
        return self.trace.verify(self.frames) and self.trace.intent_digest == self.package.intent_digest

    def coverage(self) -> dict[str, Any]:
        ran = set(self.ran)
        return {"ran": sorted(ran), "skipped": self.strategic.skipped,
                "not_in_engine": [f"SF-{n:02d}" for n in range(1, 44) if f"SF-{n:02d}" not in ran and f"SF-{n:02d}" not in self.strategic.skipped]}

    def to_dict(self) -> dict[str, Any]:
        return {"package": self.package.to_dict(), "cognitive_frame": asdict(self.cognitive), "strategic_frame": asdict(self.strategic),
                "validated_frame": asdict(self.validated), "trace": {"links": self.trace.links, "head": self.trace.head, "verified": self.verify()},
                "coverage": self.coverage(), "elapsed_ms": self.elapsed_ms, "handoff": self.handoff()}

    def handoff(self, max_chars: int = 12000) -> str:
        """Bottom line first, then the three frames, for whichever model answers."""
        c, st, v = self.cognitive, self.strategic, self.validated
        L = lambda items, n=6, mark=True: "\n".join(f"  {_mark(i) if mark else '-'} {i.text}" for i in items[:n]) or "  (none)"
        intent = c.intent
        out = [
            f"BOTTOM LINE: {c.complexity.domain.upper()} situation — {st.approach} {v.verdict}",
            "",
            "== COGNITIVE FRAME (Phase 1: Domain Pattern Recognition) ==",
            f"Intent (locked): {intent['locked']}",
            *(f"{k.replace('_', ' ').capitalize()}: {'; '.join(x) if isinstance(x, list) else x}" for k, x in intent.items() if k != "locked" and x),
            "Domains: " + ("; ".join(f"{d['label']} (signals: {', '.join(d['signals'][:4])})" for d in c.domains) or "none recognized"),
            f"Complexity: {c.complexity.domain} (score {c.complexity.score}) because " + "; ".join(c.complexity.reasons),
            "Known (stated):", L(c.knowns, 8),
            "Unknown (open — do not fill by assumption):", L(c.unknowns, 8),
            "People involved: " + "; ".join(f"{s['name']} [{s['role']}, {s['status']}]" for s in c.stakeholders[:8]),
            "Strengths to build on:", L(c.strengths, 4),
            "Constraints:", L(c.constraints, 6),
            "Assumptions to test:", L(c.assumptions, 4),
            *(["Signals in the person's words:", L(c.signals, 4)] if c.signals else []),
            "",
            "== STRATEGIC FRAME (Phase 2: Strategic Synthesis) ==",
            f"Approach: {st.approach}",
            f"Why: {st.rationale}",
            "Recommendation:", L(st.recommendation, 5),
            "Options (not dominated first): " + "; ".join(f"{o['option']}{'' if o['front'] else ' (dominated)'}" for o in st.options[:6]),
            "Mandatory criteria: " + ("; ".join(x["criterion"] for x in st.criteria if x["mandatory"])[:600] or "none"),
            *(["Root-cause hypotheses:", L(st.root_causes, 4)] if st.root_causes else []),
            *(["Scenarios to probe:", L(st.scenarios, 4)] if st.scenarios else []),
            *(["Feedback loops:", L(st.feedback_loops, 4)] if st.feedback_loops else []),
            *(["Sequence:", "\n".join(f"  {s}" for s in st.sequence[:8])] if st.sequence else []),
            "Resources available:", L(st.resources.get("available", []), 4),
            "Resource gaps:", L(st.resources.get("gaps", []), 5),
            "Top risks:", L(st.risks, 5),
            "",
            "== VALIDATED FRAME (Phase 3: Validation & Quality Assessment) ==",
            f"Verdict: {v.verdict}",
            "Validations:", "\n".join(f"  [{'PASS' if x['passed'] else 'FAIL'}] {x['check']}: {x['detail']}" for x in v.validations),
            "Quality: " + "; ".join(f"{k.replace('_', ' ')} {val}" for k, val in v.quality.items() if not isinstance(val, (dict, list))),
            "Conditions before acting:", L(v.conditions, 6),
            "Highest-criticality failure modes:", L(v.critical_failures, 3),
            "",
            "Legend: + stated in the inquiry · ~ inferred (not a fact about this case) · ? unresolved",
        ]
        text = "\n".join(out)
        return text if len(text) <= max_chars else text[: max_chars - 40] + "\n… (frame text truncated)"


def _mark(i: Item) -> str:
    return {"confirmed": "+", "inferred": "~", "unresolved": "?"}.get(i.status, "-")


class ExecutiveEngine:
    def __init__(self, registry: Registry | None = None):
        self.registry = registry or load_registry()
        self.ops = {m.id: m for m in NativeSeedFlow(self.registry).methodologies}

    def _run(self, s: Substance, ids: list[str], ran: list[str]) -> None:
        for sf in sorted(ids):
            m = self.ops[sf]
            before = len(s.elements)
            try:
                m.examine(s)
            except Exception as exc:  # preserved, never silently dropped
                s.add("limitation", f"{m.name} could not complete: {type(exc).__name__}: {exc}", UNRESOLVED, sf, ["rule:engine"])
            if len(s.elements) == before:
                s.add("limitation", f"{m.name} could establish nothing for this inquiry", UNRESOLVED, sf, ["rule:engine"])
            ran.append(sf)

    # ---- Phase 1 --------------------------------------------------------------------------
    def complexity(self, s: Substance) -> Complexity:
        task = TASK_RE.match(s.inquiry)
        if task:
            s.facts["inquiry_type"] = "task"
            if not s.facts.get("domains"):
                return Complexity("clear", 0, [f"a direct task for the assistant (“{task.group(1)}”)"], APPROACH["task"][0])
        kind = s.facts.get("inquiry_type")
        undertaking = kind in ("undertaking", "task") or bool(s.facts.get("domains"))
        reasons, score = ([f"a direct task (“{task.group(1)}”) about the fields below"] if task else []), 0
        if CRISIS_RE.search(s.inquiry) and undertaking:
            m = CRISIS_RE.search(s.inquiry)
            return Complexity("chaotic", 9, [f"crisis language: “{m.group(0)}”"], APPROACH["chaotic"][0])
        if kind == "informational":
            return Complexity("clear", 0, ["an informational question: no action is contemplated"], APPROACH["clear"][0])
        if not undertaking:
            return Complexity("disorder", 0, ["no request, objective or recognizable field could be established"], APPROACH["disorder"][0])
        doms = s.facts.get("domains", [])
        strong = [k for k, found in K.detect(s.inquiry) if len(found) >= 2]
        if len(doms) >= 3 or len(strong) >= 2:  # one passing word ("neighborhood") does not make a second field
            score += 2
            reasons.append(f"{len(doms)} interacting fields ({', '.join(K.PROFILES[d]['label'] for d in doms)})")
        if s.of("vulnerability"):
            score += 2
            reasons.append("outcomes depend on people facing structural disadvantage")
        if s.of("stakeholder_tension"):
            score += 1
            reasons.append("stakeholder interests may pull against each other")
        if any(a.attrs.get("category") == "behavioral" for a in s.of("assumption")):
            score += 1
            reasons.append("success depends on how people respond, which cannot be fully predicted")
        if any(K.PROFILES[d].get("causal") and len(K.PROFILES[d]["causal"]) >= 3 for d in doms):
            score += 1
            reasons.append("the field has known feedback dynamics")
        unknown = len(s.of("verification_need", "ambiguity", "context_gap", status=UNRESOLVED))
        if unknown >= 8:
            score += 1
            reasons.append(f"{unknown} material unknowns")
        domain = "complex" if score >= 4 else "complicated" if score >= 2 else "clear"
        if not reasons:
            reasons.append("one field, few unknowns, no dependence on uncertain human response")
        return Complexity(domain, score, reasons, APPROACH[domain][0])

    def cognitive_frame(self, s: Substance, cx: Complexity, ran: list[str]) -> CognitiveFrame:
        first = lambda kind, st=None: [e.text for e in s.of(kind, status=st, by="SF-01")]
        intent = {"locked": s.locked_intent, "undertaking": first("means"),
                  "objectives": [o.text for o in s.of("objective", by="SF-01") if o.attrs.get("role") == "terminal"],
                  "purpose": first("purpose"), "beneficiaries": first("beneficiary"), "protected_parties": first("protected_party"),
                  "inquiry_type": s.facts.get("inquiry_type", "statement")}
        domains = [{"profile": e.attrs.get("profile"), "label": K.PROFILES[e.attrs["profile"]]["label"],
                    "signals": [s.span_text(b) for b in e.basis if b.startswith("span:")]} for e in s.of("domain", status=INFERRED, by="SF-02")]
        knowns = [Item.of(e) for e in s.of("requirement", "exclusion", "preference", "asset", "location", "time_condition", "quantity", status=CONFIRMED)]
        order = {"verification_need": 0, "priority_question": 1, "ambiguity": 2, "context_gap": 3, "stakeholder_gap": 4, "representation": 5}
        unk = sorted((e for e in s.of(*order, status=UNRESOLVED)), key=lambda e: (order[e.kind], e.id))
        stakeholders = [{"name": e.text, "role": e.attrs.get("role", ""), "status": e.status} for e in s.of("stakeholder", by="SF-03")]
        strengths = [Item(f"Already in hand: {a.text}", CONFIRMED, list(a.basis)) for a in s.of("asset")]
        for b in s.of("beneficiary"):  # strengths-based, not deficit-based: ask what capital people already hold
            strengths.append(Item(f"What {CAPITAL} capital do {b.text} already hold that the undertaking should build on?", UNRESOLVED, list(b.basis)))
        constraints = [Item.of(e) for e in s.of("constraint", by="SF-07") if e.status != UNRESOLVED or e.attrs.get("source") == "resource"]
        assumptions = [Item.of(e) for e in s.of("assumption") if e.attrs.get("materiality") == "high"]
        signals = [Item(f"Expressed: “{m.group(0)}”", CONFIRMED, [f"span:{m.start()}-{m.end()}"]) for m in SIGNAL_RE.finditer(s.inquiry)]
        signals += [Item(f"Value named: {e.text}", CONFIRMED, list(e.basis)) for e in s.of("value")]
        return CognitiveFrame(intent, domains, cx, knowns, [Item.of(e) for e in unk], stakeholders, strengths, constraints, assumptions, signals,
                              covers=[sf for sf in ran if sf in PHASE1])

    # ---- Phase 2 --------------------------------------------------------------------------
    def strategic_frame(self, s: Substance, cx: Complexity, ran: list[str], skipped: dict[str, str]) -> StrategicFrame:
        approach, rationale = APPROACH["task"] if s.facts.get("inquiry_type") == "task" and not s.facts.get("domains") else APPROACH[cx.domain]
        front = s.facts.get("pareto_front", [])
        opts = [{"option": o.text, "front": o.id in front, "stated_means": bool(o.attrs.get("stated_means"))} for o in s.of("option")]
        opts.sort(key=lambda o: (not o["front"], not o["stated_means"]))
        rec: list[Item] = []
        if cx.domain == "disorder":
            rec = [Item(f"Clarify: {e.text}", UNRESOLVED, [e.id]) for e in s.of("ambiguity", "priority_question", status=UNRESOLVED)][:5] \
                or [Item("Say what you want to happen, for whom, and by when", UNRESOLVED, ["rule:disorder"])]
        elif cx.domain == "chaotic":
            affected = [st["name"] for st in [{"name": e.text} for e in s.of("beneficiary", "stakeholder") if e.status == CONFIRMED]][:2]
            rec = [Item("Contain now: stop the harm or restore the failing function by the fastest safe means, even a temporary one", INFERRED, ["rule:cynefin"]),
                   Item("Tell those affected" + (f" ({', '.join(affected)})" if affected else "") + " what is happening and what to expect", INFERRED, ["rule:cynefin"]),
                   Item("Only once stable: diagnose the cause and decide what to change", INFERRED, ["rule:cynefin"])]
        elif cx.domain == "complex":
            # Safe-to-fail probes test different mechanisms in parallel, not variations of one.
            probes, mechs = [], set()
            for o in s.of("option"):
                m = o.attrs.get("mechanism")
                if o.attrs.get("scale") == "Pilot" and m not in mechs and (o.attrs.get("stated_means") or len(probes) >= 1):
                    probes.append(o.text)
                    mechs.add(m)
                if len(probes) == 3:
                    break
            rec = [Item(f"Probe {i}: {p}", INFERRED, ["rule:cynefin"]) for i, p in enumerate(probes, 1)]
            ind = [e.text for e in s.of("indicator")][:1]
            rec.append(Item("Amplify the probes whose indicators improve; stop those that do not" + (f" (indicator: {ind[0]})" if ind else ""), INFERRED, ["rule:cynefin"]))
        elif s.facts.get("inquiry_type") == "informational":
            rec = [Item("Answer from established knowledge, distinguishing what is known from what is uncertain", INFERRED, ["rule:cynefin"])]
        else:
            lead = s.facts.get("lead_option")
            if lead:
                rec = [Item(f"Lead option: {s.get(lead).text}", INFERRED, [lead]),
                       Item("Chosen because it keeps the means the originator stated and limits cost and risk at pilot scale; other options are dominated on the determinable criteria, not ruled out", INFERRED, [lead])]
        stages = [e.text for e in sorted(s.of("stage_plan"), key=lambda e: e.attrs.get("stage", 0))]
        return StrategicFrame(
            approach, rationale, rec, opts,
            [{"criterion": e.text, "mandatory": e.attrs.get("mandatory", False), "direction": e.attrs.get("direction")} for e in s.of("criterion")],
            [Item.of(e) for e in s.of("cause_hypothesis")][:6], [Item.of(e) for e in s.of("scenario")],
            [Item.of(e) for e in s.of("feedback_loop")], stages,
            {"available": [Item.of(e) for e in s.of("resource_available")], "gaps": [Item.of(e) for e in s.of("resource_gap")]},
            [Item.of(e) for e in s.of("opportunity")][:6],
            [Item.of(e) for e in sorted(s.of("risk"), key=lambda r: (r.attrs.get("severity") != "high", r.id))][:8],
            covers=[sf for sf in ran if sf not in PHASE1 and sf not in PHASE3], skipped=skipped)

    # ---- Phase 3 --------------------------------------------------------------------------
    def validated_frame(self, s: Substance, cx: Complexity, st: StrategicFrame, ran: list[str]) -> ValidatedFrame:
        val = []
        add = lambda check, ok, detail: val.append({"check": check, "passed": bool(ok), "detail": detail})
        stated = s.of("means", status=CONFIRMED)
        lead = s.facts.get("lead_option")
        if stated and lead:
            add("Fidelity to intent", s.get(lead).attrs.get("stated_means"), "The recommendation keeps the means the originator stated" if s.get(lead).attrs.get("stated_means") else "The recommendation departs from the stated means")
        else:
            add("Fidelity to intent", True, "The locked intent is carried unchanged; no substitute objective introduced")
        unver = s.of("unverified_condition")
        add("Mandatory conditions", not unver, "All mandatory conditions verified" if not unver else f"{len(unver)} mandatory condition(s) not yet verified")
        fv = s.of("feasibility_verdict")
        add("Feasibility", bool(fv) and fv[0].status != UNRESOLVED, fv[0].text if fv else "No plan to assess")
        goals = [g for g in s.of("goal") if g.attrs.get("level") == "terminal"]
        covered = {l.dst for l in s.links if l.rel == "threatens"}
        add("Risk coverage", not goals or all(g.id in covered for g in goals), f"{sum(g.id in covered for g in goals)} of {len(goals)} goal(s) have risks examined against them")
        vuln = bool(s.of("vulnerability"))
        harms = [e for e in s.of("impact") if e.attrs.get("impact") == "harm"]
        add("Ethical review", not vuln or bool(harms), "Potential harms to vulnerable people examined" if vuln else "No vulnerability signal")
        biases = [b for b in s.of("bias_signal") if b.attrs.get("bias") in ("framing", "confirmation")]
        add("Bias", not biases, "No framing or optimism bias detected" if not biases else "; ".join(b.text for b in biases))
        unres = [c for c in s.of("conflict") if c.status == UNRESOLVED]
        add("Conflicts", not unres, f"{len(s.of('conflict'))} conflict(s) found; {len(unres)} need the originator's decision")
        rv = s.of("review")
        add("Stakeholder coverage", not rv or sum(1 for r in rv if r.attrs.get("addressed")) >= len(rv) / 2,
            f"{sum(1 for r in rv if r.attrs.get('addressed'))} of {len(rv)} stakeholder(s) visibly addressed by the strategy")
        ready = s.facts.get("readiness", {})
        st_counts = Counter(e.status for e in s.elements.values())
        total = sum(st_counts.values()) or 1
        roots = s.facts.get("trace_roots", {})
        checks = [c for c in s.checks]
        quality = {
            "complexity": cx.domain,
            "readiness": f"{ready.get('score', 0)}/100" + (" (blocked)" if ready.get("blocked") else ""),
            "confirmed_share": f"{round(100 * st_counts[CONFIRMED] / total)}%",
            "inferred_share": f"{round(100 * st_counts[INFERRED] / total)}%",
            "unresolved_share": f"{round(100 * st_counts[UNRESOLVED] / total)}%",
            "traced_to_inquiry": f"{round(100 * roots.get('inquiry', 0) / max(1, sum(roots.values())))}%",
            "reflexive_checks": f"{sum(c.passed for c in checks)}/{len(checks)} held",
            "validations": f"{sum(v['passed'] for v in val)}/{len(val)} passed",
            "predictability": (s.of("predictability")[0].attrs.get("level") if s.of("predictability") else "n/a"),
            "blockers": ready.get("blockers", []),
        }
        conditions = [Item(f"{b}: establish before committing resources", UNRESOLVED, ["rule:readiness"]) for b in ready.get("blockers", [])]
        conditions += [Item.of(e) for e in unver][:4] + [Item.of(c) for c in unres][:3]
        if cx.domain == "chaotic":
            status, verdict = "act_to_stabilize", "Act now to stabilize; readiness gates and full validation apply after the situation is under control."
            conditions = [Item("Reassess with full validation once the situation is stable", UNRESOLVED, ["rule:cynefin"])]
        elif s.facts.get("inquiry_type") == "task" and not s.facts.get("domains"):
            status, verdict = "not_applicable", "A direct task: there is no strategy to validate; the answer itself is checked on delivery."
        elif cx.domain in ("disorder",) or (s.facts.get("inquiry_type") != "undertaking" and not s.facts.get("domains")):
            status, verdict = "not_applicable", "No action is contemplated, so there is no strategy to validate; answer or clarify the inquiry."
        elif ready.get("blocked") or unres:
            status = "validated_with_conditions" if sum(v["passed"] for v in val) >= len(val) / 2 else "not_validated"
            verdict = ("The strategy holds as a direction, but it is not ready to commit resources until: " + "; ".join(ready.get("blockers", []) or [c.text for c in unres[:2]]) + ".")
        else:
            status, verdict = "validated", "The strategy passes validation; proceed through its decision points."
        return ValidatedFrame(verdict, status, val, quality, [Item.of(e) for e in s.of("critical_failure")][:5], conditions,
                              covers=[sf for sf in ran if sf in PHASE3])

    # ---- run --------------------------------------------------------------------------------
    def run(self, package: CognitiveHandoffPackage | str) -> ExecutiveResult:
        t0 = time.monotonic()
        pkg = package if isinstance(package, CognitiveHandoffPackage) else CognitiveHandoffPackage.build(package)
        digest = pkg.intent_digest
        s = Substance(pkg.inquiry, pkg.locked_intent)
        ran: list[str] = []
        trace = ExecutiveTrace(digest)

        self._run(s, PHASE1, ran)
        cx = self.complexity(s)
        cognitive = self.cognitive_frame(s, cx, ran)
        trace.add("cognitive", cognitive)

        p2 = PHASE2_BY_DOMAIN[cx.domain]
        all_p2 = sorted(set().union(*PHASE2_BY_DOMAIN.values()))
        skipped = {sf: WHY_SKIPPED.get(sf, f"not called for in a {cx.domain} situation") for sf in all_p2 if sf not in p2}
        self._run(s, p2, ran)
        strategic = self.strategic_frame(s, cx, ran, skipped)
        trace.add("strategic", strategic)

        self._run(s, PHASE3 if cx.domain not in ("disorder",) else ["SF-34", "SF-36"], ran)
        validated = self.validated_frame(s, cx, strategic, ran)
        trace.add("validated", validated)

        if pkg.intent_digest != digest:
            raise RuntimeError("SeedFlow locked intent changed during processing")
        return ExecutiveResult(pkg, cognitive, strategic, validated, trace, s, ran, int((time.monotonic() - t0) * 1000))
