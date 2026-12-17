"""Layer 3 — Prepare (SF-31 to SF-43): prepare validated reasoning for accountable action."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from scia_runtime.seedflow.native import knowledge as K
from scia_runtime.seedflow.native import text as T
from scia_runtime.seedflow.native.methodology import NativeMethodology, op, reflex
from scia_runtime.seedflow.native.reason import terminal_goals
from scia_runtime.seedflow.native.substance import CONFIRMED, INFERRED, UNRESOLVED, Element, Substance

ACTIVITY_NEEDS = [(re.compile(r"capital|financ|fund", re.I), "financial"), (re.compile(r"register|licen|permit|legal|policy|structure", re.I), "authority"),
                  (re.compile(r"hire|recruit|train|supervis|staff|onboard|pipeline", re.I), "human"),
                  (re.compile(r"site|premises|operations|build|rehabilitat", re.I), "physical"),
                  (re.compile(r"validate|demand|evaluate|requirements|scope|pilot", re.I), "informational"),
                  (re.compile(r"partner|referral", re.I), "relational")]


def activity_categories(name: str) -> list[str]:
    return [cat for rx, cat in ACTIVITY_NEEDS if rx.search(name)]


def successors(s: Substance) -> dict[str, set[str]]:
    deps = s.facts.get("activity_deps", {})
    succ = defaultdict(set)
    for a, ps in deps.items():
        for p in ps:
            succ[p].add(a)
    closure = {}

    def walk(a, seen):
        for b in succ.get(a, ()):
            if b not in seen:
                seen.add(b)
                walk(b, seen)
        return seen
    for a in deps:
        closure[a] = walk(a, set())
    return closure


class EthicalImpactAssessment(NativeMethodology):
    id = "SF-31"

    @op("Affected-party examination")
    def parties(self, s: Substance):
        for st in s.of("stakeholder"):
            if st.attrs.get("role") in ("beneficiary", "originator") or st.status == CONFIRMED:
                self.add(s, "affected_party", st.text, st.status, [st.id])
        for st in [x for x in s.of("stakeholder") if x.attrs.get("role") == "domain"][:6]:
            self.inferred(s, "affected_party", st.text, [st.id])

    @op("Benefit examination")
    def benefits(self, s: Substance):
        bens = [b for b in s.of("stakeholder") if b.attrs.get("role") == "beneficiary"]
        for g in terminal_goals(s):
            for b in bens[:2]:
                self.inferred(s, "impact", f"Benefit to {b.text}: {g.text}", [g.id, b.id], impact="benefit")

    @op("Harm examination")
    def harms(self, s: Substance):
        for h in s.of("potential_harm") + [r for r in s.of("risk") if r.attrs.get("source") == "ethics"]:
            self.inferred(s, "impact", f"Potential harm: {h.text}", [h.id], impact="harm")
        for a in s.of("authorization_requirement"):
            self.inferred(s, "impact", f"Privacy burden: {a.text}", [a.id], impact="burden")

    @op("Burden examination")
    def burdens(self, s: Substance):
        orig = [x for x in s.of("stakeholder") if x.attrs.get("role") == "originator"]
        if orig:
            self.inferred(s, "impact", "The originator carries the financial and operational risk of the undertaking", [orig[0].id] + [r.id for r in s.of("risk")][:2], impact="burden")

    @op("Distribution examination")
    def distribution(self, s: Substance):
        c = Counter(e.attrs.get("impact") for e in self.mine(s, "impact"))
        self.inferred(s, "distribution", f"{c['benefit']} benefit(s), {c['harm']} potential harm(s), {c['burden']} burden(s) identified; harms fall on the same people the undertaking is meant to benefit"
                      if c["harm"] else f"{c['benefit']} benefit(s) and {c['burden']} burden(s) identified; no specific harm pathway established",
                      [e.id for e in self.mine(s, "impact")][:4])

    @reflex("Harm")
    def r_harm(self, s: Substance):
        vuln = bool(s.of("vulnerability"))
        harms = [e for e in self.mine(s, "impact") if e.attrs.get("impact") == "harm"]
        return (not vuln or bool(harms), "Potential harms examined because vulnerable people are involved" if vuln else "No vulnerability signal; harms examined at the general level")


class FeasibilityValidation(NativeMethodology):
    id = "SF-32"

    @op("Resource examination")
    def resources(self, s: Substance):
        gaps = defaultdict(list)
        for g in s.of("resource_gap"):
            gaps[g.attrs.get("category")].append(g)
        avail = {s.get(next(b for b in a.basis if b in s.elements and s.get(b).kind == "resource_requirement")).attrs.get("category")
                 for a in s.of("resource_available") if any(b in s.elements and s.get(b).kind == "resource_requirement" for b in a.basis)}
        acts = {e.text: e for e in s.of("activity")}
        undetermined = 0
        for a in s.facts.get("sequence", []):
            cats = activity_categories(a)
            missing = [c for c in cats if gaps.get(c) and c not in avail]
            if missing:
                undetermined += 1
                el = self.unresolved(s, "feasibility", f"{a}: depends on unestablished {', '.join(missing)} resources", [acts[a].id] + [g.id for c in missing for g in gaps[c]][:3])
            else:
                el = self.inferred(s, "feasibility", f"{a}: no unestablished resource dependency identified", [acts[a].id])
        s.facts["feasibility_undetermined"] = undetermined

    @op("Bottleneck examination")
    def bottlenecks(self, s: Substance):
        clo = successors(s)
        if not clo:
            return
        top = max(clo.values(), key=len)
        n = len(top)
        acts = {e.text: e for e in s.of("activity")}
        for a, d in clo.items():
            if len(d) == n and n >= 3 and a in acts:
                self.inferred(s, "bottleneck", f"{a} gates {n} later activities", [acts[a].id], downstream=n)

    @op("Mandatory-condition examination")
    def mandatory(self, s: Substance):
        for m in s.of("mandatory_condition"):
            self.unresolved(s, "unverified_condition", f"Not yet verified: {m.text.replace('Must hold regardless of other gains: ', '')}", [m.id])

    @op("Sufficiency examination")
    def verdict(self, s: Substance):
        total = len(s.facts.get("sequence", []))
        if not total:
            return
        u = s.facts.get("feasibility_undetermined", 0)
        if u:
            self.unresolved(s, "feasibility_verdict", f"Feasibility cannot be confirmed: {u} of {total} activities depend on resources not yet shown to be available", [e.id for e in self.mine(s, "feasibility")][:3])
        else:
            self.inferred(s, "feasibility_verdict", f"No resource dependency blocks the {total} planned activities", [e.id for e in self.mine(s, "feasibility")][:3])

    @reflex("Gap")
    def r_gap(self, s: Substance):
        return (True, f"{s.facts.get('feasibility_undetermined', 0)} activit(ies) rest on resource gaps; none is declared feasible without evidence")


class RedundancyAnalysis(NativeMethodology):
    id = "SF-33"
    KINDS = ("risk", "assumption", "need", "criterion", "opportunity", "constraint", "cause_hypothesis", "information_requirement")

    @op("Intersection examination")
    def overlaps(self, s: Substance):
        els = [e for e in s.elements.values() if e.kind in self.KINDS]
        pairs = 0
        for i, a in enumerate(els):
            for b in els[i + 1:]:
                if a.by != b.by and T.similarity(a.text, b.text) >= 0.6:
                    pairs += 1
                    el = self.inferred(s, "overlap", f"{a.by} {a.kind} “{a.text}” ≈ {b.by} {b.kind} “{b.text}”", [a.id, b.id])
                    s.link(a, "overlaps", b, self.id)
        s.facts["overlap_pairs"] = pairs

    @op("Marginal contribution examination")
    def contribution(self, s: Substance):
        per = Counter(e.by for e in s.elements.values())
        s.facts["contribution"] = dict(sorted(per.items()))
        for sf, n in sorted(per.items()):
            if n == 0:
                self.unresolved(s, "empty_contribution", f"{sf} added nothing for this inquiry", [])
        self.inferred(s, "contribution_summary", f"{len(per)} methodologies contributed {sum(per.values())} elements; {s.facts['overlap_pairs']} cross-methodology overlap(s)", ["rule:receipts"])

    @reflex("Coverage")
    def r_cov(self, s: Substance):
        earlier = {r["by"] for r in s.receipts}
        silent = [sf for sf in earlier if s.facts["contribution"].get(sf, 0) == 0]
        return (not silent, "Every earlier methodology contributed substance" if not silent else f"No substance from: {', '.join(silent)}")


class BiasScan(NativeMethodology):
    id = "SF-34"

    @op("Framing examination")
    def framing(self, s: Substance):
        for w in sorted(K.LOADED_WORDS):
            m = re.search(rf"\b{re.escape(w)}\b", s.inquiry, re.I)
            if m:
                self.add(s, "bias_signal", f"Loaded framing: “{m.group(0)}”", CONFIRMED, [f"span:{m.start()}-{m.end()}"], bias="framing")

    @op("Anchoring examination")
    def anchoring(self, s: Substance):
        stated = s.of("means", status=CONFIRMED)
        alts = [o for o in s.of("option") if not o.attrs.get("stated_means")]
        if stated:
            self.inferred(s, "bias_signal", f"Anchoring risk: the inquiry fixes one mechanism ({stated[0].text}); {len(alts)} alternative(s) were generated to test it", [stated[0].id], bias="anchoring")

    @op("Base-rate examination")
    def base_rate(self, s: Substance):
        if not T.quantities(s.inquiry):
            self.unresolved(s, "bias_signal", "Base rates absent: no figures on demand, outcomes or costs, so judgments rest on general patterns", self.intent_basis(s), bias="base-rate")

    @op("Confirmation examination")
    def confirmation(self, s: Substance):
        r, o = len(s.of("risk")), len(s.of("opportunity"))
        if o > 2 * max(r, 1):
            self.inferred(s, "bias_signal", f"Optimism imbalance: {o} opportunities against {r} risks", ["rule:balance"], bias="confirmation")
        else:
            self.inferred(s, "balance", f"{r} risks and {o} opportunities examined; disconfirming considerations are present", ["rule:balance"])

    @op("Assumption examination")
    def projection(self, s: Substance):
        st = Counter(e.status for e in s.elements.values())
        dom = sum(1 for e in s.elements.values() if any(b.startswith("domain:") for b in e.basis))
        s.facts["status_counts"] = dict(st)
        if st[INFERRED] > 3 * max(st[CONFIRMED], 1):
            self.inferred(s, "bias_signal", f"Projection risk: {st[INFERRED]} inferred against {st[CONFIRMED]} confirmed elements; {dom} rest directly on domain patterns rather than this inquiry", ["rule:status-ratio"], bias="projection")

    @op("Missing-information examination")
    def selection(self, s: Substance):
        doms = set(s.facts.get("domains", []))
        if doms:
            skipped = [K.PROFILES[k]["label"] for k in K.PROFILES if k not in doms]
            self.inferred(s, "bias_signal", "Selection limit: only detected fields were examined; not examined: " + ", ".join(skipped), ["rule:domain-detection"], bias="selection")

    @reflex("Confirmation")
    def r_conf(self, s: Substance):
        return (not any(b.attrs.get("bias") == "confirmation" for b in self.mine(s, "bias_signal")), "Risks are not outweighed by unexamined optimism")

    @reflex("Prior-belief")
    def r_prior(self, s: Substance):
        return (True, "The originator's chosen mechanism is examined against alternatives rather than assumed best")


class ProtocolDefinition(NativeMethodology):
    id = "SF-35"

    @op("Obligation examination")
    def obligations(self, s: Substance):
        for m in s.of("mandatory_condition"):
            self.add(s, "rule", f"MUST: {m.text.replace('Must hold regardless of other gains: ', '')}", m.status, [m.id], rule_type="obligation")
        for e in s.of("ethical_requirement"):
            self.inferred(s, "rule", f"MUST: {e.text}", [e.id], rule_type="obligation")

    @op("Prohibition examination")
    def prohibitions(self, s: Substance):
        for x in s.of("exclusion"):
            self.add(s, "rule", f"MUST NOT: {x.text}", CONFIRMED, list(x.basis), rule_type="prohibition")
        for a in s.of("authorization_requirement"):
            self.inferred(s, "rule", f"MUST NOT collect or share {a.text.split('Collecting ')[-1].split(' requires')[0]} without consent", [a.id], rule_type="prohibition")

    @op("Permission examination")
    def permissions(self, s: Substance):
        for i in s.of("in_scope"):
            self.add(s, "rule", f"MAY: {i.text}", i.status, [i.id], rule_type="permission")

    @op("Guard definition")
    def guards(self, s: Substance):
        for d in s.of("decision_point"):
            self.inferred(s, "rule", f"GUARD: {d.text}", [d.id], rule_type="guard")

    @reflex("Prohibition")
    def r_proh(self, s: Substance):
        need = len(s.of("exclusion"))
        have = len([r for r in self.mine(s, "rule") if r.attrs["rule_type"] == "prohibition" and r.status == CONFIRMED])
        return (have >= need, f"{need} stated exclusion(s) → {have} confirmed prohibition(s)")

    @reflex("Guard")
    def r_guard(self, s: Substance):
        return (len([r for r in self.mine(s, "rule") if r.attrs["rule_type"] == "guard"]) == len(s.of("decision_point")), "Every decision point has a guard rule")


class TraceabilitySetup(NativeMethodology):
    id = "SF-36"

    @op("Backward examination")
    def backward(self, s: Substance):
        stats = Counter()
        orphans = []
        for e in list(s.elements.values()):
            roots = s.roots(e)
            if any(r.startswith("span:") for r in roots):
                stats["inquiry"] += 1
            elif any(r.startswith("domain:") for r in roots):
                stats["domain knowledge"] += 1
            elif roots:
                stats["rules"] += 1
            else:
                stats["none"] += 1
                orphans.append(e)
        s.facts["trace_roots"] = dict(stats)
        for o in orphans:
            if o.status != UNRESOLVED:
                self.unresolved(s, "untraceable", f"{o.by} {o.kind} has no recorded basis: {o.text}", [o.id])

    @op("Forward examination")
    def forward(self, s: Substance):
        children = defaultdict(int)
        for e in s.elements.values():
            for b in e.basis:
                if b in s.elements:
                    children[b] += 1
        for st in s.of("statement"):
            self.inferred(s, "trace_summary", f"Statement “{st.text[:80]}” directly supports {children[st.id]} element(s)", [st.id])
        tr = s.facts["trace_roots"]
        total = sum(tr.values())
        self.inferred(s, "trace_summary", f"Of {total} elements, {tr.get('inquiry', 0)} trace back to the inquiry's words, {tr.get('domain knowledge', 0)} to domain knowledge only, {tr.get('rules', 0)} to method rules", ["rule:trace"])

    @reflex("Origin")
    def r_origin(self, s: Substance):
        orph = [e for e in self.mine(s, "untraceable")]
        return (not orph, "Every established element has a recorded basis" if not orph else f"{len(orph)} element(s) lack a basis")


class ReadinessScoring(NativeMethodology):
    id = "SF-37"
    DIMENSIONS = [
        ("Intent clarity", ("objective", "purpose", "beneficiary"), ("ambiguity", "priority_question")),
        ("Context", ("location", "time_condition", "quantity"), ("context_gap", "boundary_gap")),
        ("Stakeholders", ("stakeholder",), ("stakeholder_gap", "representation")),
        ("Current state and needs", ("current_state", "need"), ("discrepancy",)),
        ("Evidence", ("resource_available", "baseline"), ("verification_need", "evidence_need", "likelihood_gap")),
        ("Resources", ("resource_available", "asset"), ("resource_gap",)),
        ("Plan", ("activity", "play"), ("play_owner", "sequencing_conflict")),
        ("Safeguards", ("ethical_requirement", "rule"), ("unverified_condition",)),
    ]
    MANDATORY = [("Decision authority", "stakeholder_gap", "authority"), ("Funding", "resource_gap", "financial"),
                 ("Legal compliance verified", "unverified_condition", None)]

    @op("Satisfaction examination")
    def dimensions(self, s: Substance):
        scores = {}
        for name, good, bad in self.DIMENSIONS:
            conf = len([e for e in s.of(*good) if e.status == CONFIRMED])
            infs = [e for e in s.of(*good) if e.status == INFERRED]
            from_inquiry = [e for e in infs if any(r.startswith("span:") for r in s.roots(e))]
            inf = len(infs)
            unr = len(s.of(*bad, status=UNRESOLVED)) + len([e for e in s.of(*good) if e.status == UNRESOLVED])
            # A pattern from domain knowledge is weaker than an inference from the inquiry itself.
            est = conf + 0.5 * len(from_inquiry) + 0.2 * (inf - len(from_inquiry))
            score = round(100 * est / (est + unr)) if (est + unr) else 0
            scores[name] = score
            self.inferred(s, "readiness_dimension", f"{name}: {score}/100 ({conf} confirmed, {inf} inferred, {unr} unresolved)", ["rule:readiness"], score=score)
        s.facts["readiness_dimensions"] = scores

    @op("Mandatory-condition examination")
    def mandatory(self, s: Substance):
        unmet = []
        for label, kind, key in self.MANDATORY:
            items = s.of(kind, status=UNRESOLVED)
            if key == "authority":
                items = [i for i in items if "authority" in i.text.lower()]
            elif key:
                items = [i for i in items if i.attrs.get("category") == key]
            if items:
                if key == "financial" and any(s.get(b).attrs.get("category") == "financial" for a in s.of("resource_available") for b in a.basis if b in s.elements and s.get(b).kind == "resource_requirement"):
                    label = "Funding sufficiency"
                unmet.append(label)
                self.unresolved(s, "readiness_blocker", f"{label}: not established", [i.id for i in items][:3])
        s.facts["readiness_blockers"] = unmet

    @op("Aggregation examination")
    def aggregate(self, s: Substance):
        dims = s.facts.get("readiness_dimensions", {})
        avg = round(sum(dims.values()) / len(dims)) if dims else 0
        blockers = s.facts.get("readiness_blockers", [])
        first = (s.facts.get("sequence") or ["clarifying the inquiry"])[0]
        if not self.undertaking(s):
            self.inferred(s, "readiness_verdict", f"No action is contemplated ({s.facts.get('inquiry_type', 'statement')} inquiry); readiness to act does not apply. Understanding is {avg}/100 established.",
                          [e.id for e in self.mine(s, "readiness_dimension")], score=avg, blocked=False)
            s.facts["readiness"] = {"score": avg, "blocked": False, "blockers": [], "applicable": False}
            return
        if blockers:
            verdict = f"Readiness {avg}/100 — not ready to commit resources. Blocked by: {', '.join(blockers)}. Ready to begin: {first}."
        else:
            verdict = f"Readiness {avg}/100 — no mandatory blocker; proceed through the playbook's decision points."
        self.inferred(s, "readiness_verdict", verdict, [e.id for e in self.mine(s, "readiness_dimension")] + [e.id for e in self.mine(s, "readiness_blocker")], score=avg, blocked=bool(blockers))
        s.facts["readiness"] = {"score": avg, "blocked": bool(blockers), "blockers": blockers}

    @reflex("Mandatory-condition")
    def r_mand(self, s: Substance):
        r = s.facts.get("readiness", {})
        return (not r.get("blockers") or r.get("blocked"), "An unmet mandatory condition blocks readiness whatever the average score")

    @reflex("Unknown")
    def r_unknown(self, s: Substance):
        return (True, "Unresolved items count against readiness; nothing unknown is scored as satisfied")


class ConflictResolution(NativeMethodology):
    id = "SF-38"

    @op("Conflict detection")
    def detect(self, s: Substance):
        for r in s.of("requirement"):
            for x in s.of("exclusion"):
                shared = T.lemmas(r.text) & T.lemmas(x.text)
                if shared:
                    self.unresolved(s, "conflict", f"Requirement “{r.text}” and exclusion “{x.text}” both concern {', '.join(sorted(shared))}", [r.id, x.id], conflict_type="requirement-exclusion")
        hard = [s.get(i) for i in s.facts.get("hard_constraints", [])]
        for p in s.of("preference"):
            for h in hard:
                if h.attrs.get("source") != "stated preference" and len(T.lemmas(p.text) & T.lemmas(h.text)) >= 2:
                    self.inferred(s, "conflict", f"Preference “{p.text}” may be limited by “{h.text}”", [p.id, h.id], conflict_type="preference-constraint")
        for st in s.of("statement"):
            if not re.search(r"\bbut\b", st.text, re.I):
                continue
            a0, a1 = (int(x) for x in st.basis[0][5:].split("-"))
            inside = lambda e: any(b.startswith("span:") and a0 <= int(b[5:].split("-")[0]) < a1 for b in e.basis)
            for p in [p for p in s.of("preference") if inside(p)]:
                for r in [r for r in s.of("requirement") if inside(r)]:
                    self.inferred(s, "conflict", f"Preference “{p.text}” is qualified by requirement “{r.text}” in the same statement", [p.id, r.id], conflict_type="preference-constraint")
        for t in s.of("stakeholder_tension"):
            self.inferred(s, "conflict", t.text, [t.id], conflict_type="interest")
        for c in s.of("contradiction"):
            self.unresolved(s, "conflict", c.text, [c.id], conflict_type="intent")

    @op("Resource examination")
    def contention(self, s: Substance):
        stages = s.facts.get("stages", {})
        by_stage = defaultdict(list)
        for a, st in stages.items():
            by_stage[st].append(a)
        gaps = {g.attrs.get("category") for g in s.of("resource_gap")}
        acts = {e.text: e for e in s.of("activity")}
        for st, items in by_stage.items():
            cats = Counter(c for a in items for c in activity_categories(a))
            for cat, n in cats.items():
                if n > 1 and cat in gaps:
                    names = [a for a in items if cat in activity_categories(a)]
                    self.inferred(s, "conflict", f"Stage {st}: {', '.join(names)} compete for unestablished {cat} resources", [acts[a].id for a in names], conflict_type="resource")

    @op("Precedence examination")
    def resolve(self, s: Substance):
        rules = {"requirement-exclusion": "Originator decision required: both are stated, so neither can be dropped by the method",
                 "preference-constraint": "The constraint prevails; the preference is pursued within it",
                 "interest": "Make the trade-off explicit and agree it with the affected stakeholders",
                 "resource": "Sequence the competing activities or secure enough of the resource for both",
                 "intent": "Return to the originator: the stated intent contradicts itself"}
        for c in self.mine(s, "conflict"):
            self.inferred(s, "resolution", f"{rules[c.attrs['conflict_type']]} — {c.text[:90]}", [c.id])

    @reflex("Conflict existence")
    def r_exist(self, s: Substance):
        return (all(len(c.basis) >= 1 for c in self.mine(s, "conflict")), f"{len(self.mine(s, 'conflict'))} conflict(s), each grounded in recorded elements")

    @reflex("Mandatory-condition")
    def r_mand(self, s: Substance):
        return (True, "No resolution relaxes a mandatory condition")


class StakeholderReview(NativeMethodology):
    id = "SF-39"

    @op("Coverage examination")
    def coverage(self, s: Substance):
        corpus = " ".join(e.text for e in s.of("criterion", "component", "rule", "play", "impact"))
        lem = T.lemmas(corpus)
        for st in s.of("stakeholder"):
            ints = s.linked(st, "holds")
            key = T.lemmas(st.text) | (T.lemmas(ints[0].text.split(":", 1)[-1]) if ints else set())
            hit = len(key & lem)
            status = INFERRED if hit >= 2 else UNRESOLVED
            self.add(s, "review", f"{st.text}: {'interests reflected in the plan' if hit >= 2 else 'interests not visibly addressed by any criterion, component or rule'}",
                     status, [st.id] + [i.id for i in ints[:1]], addressed=hit >= 2)

    @op("Representation examination")
    def representation(self, s: Substance):
        for r in s.of("representation"):
            self.unresolved(s, "review", f"Before acting: {r.text.replace('is not established', 'must be settled')}", [r.id], addressed=False)

    @reflex("Coverage")
    def r_cov(self, s: Substance):
        rv = self.mine(s, "review")
        n = sum(1 for r in rv if r.attrs.get("addressed"))
        return (n > 0, f"{n} of {len(rv)} stakeholder review item(s) addressed")

    @reflex("Affected-party")
    def r_aff(self, s: Substance):
        bens = [b for b in s.of("stakeholder") if b.attrs.get("role") == "beneficiary"]
        return (bool(bens), "Beneficiaries are reviewed" if bens else "No beneficiary to review")


class AuditabilityFramework(NativeMethodology):
    id = "SF-40"
    KEY = ("readiness_verdict", "architecture", "pareto_front", "critical_uncertainty", "feasibility_verdict")

    @op("Argument reconstruction")
    def arguments(self, s: Substance):
        for e in s.of(*self.KEY):
            roots = s.roots(e)
            spans = sum(r.startswith("span:") for r in roots)
            dom = sorted({r.split(":", 1)[1] for r in roots if r.startswith("domain:")})
            self.inferred(s, "audit_record", f"{e.by} {e.kind.replace('_', ' ')} rests on {spans} passage(s) of the inquiry, domain patterns ({', '.join(dom) or 'none'}) and {len(e.basis)} direct premise(s)", [e.id])

    @op("Sequence examination")
    def receipts(self, s: Substance):
        order = [r["by"] for r in s.receipts]
        expected = [f"SF-{n:02d}" for n in range(1, len(order) + 1)]
        s.facts["receipt_order_ok"] = order == expected
        passed = sum(c.passed for c in s.checks)
        self.inferred(s, "audit_summary", f"{len(order)} methodologies examined in order; {passed} of {len(s.checks)} reflexive checks held; {len(s.checks) - passed} deficiency(ies) recorded", ["rule:receipts"])

    @op("Consistency examination")
    def consistency(self, s: Substance):
        bad = [e for e in s.of(status=CONFIRMED) if not any(r.startswith(("span:", "rule:locked-intent")) for r in s.roots(e))]
        s.facts["confirmed_without_span"] = [e.id for e in bad]
        for e in bad:
            self.unresolved(s, "audit_finding", f"{e.by} marks “{e.text[:60]}” confirmed without a source passage", [e.id])

    @reflex("Consistency")
    def r_cons(self, s: Substance):
        return (not s.facts.get("confirmed_without_span"), "Every confirmed element traces to the inquiry's own words")

    @reflex("Inventory")
    def r_inv(self, s: Substance):
        return (s.facts.get("receipt_order_ok", False), "Methodology receipts are complete and in specification order")


class PersonaFitValidation(NativeMethodology):
    id = "SF-41"

    @op("Domain identification")
    def required(self, s: Substance):
        legal = bool(s.of("constraint")) and any(c.attrs.get("source") == "domain law" for c in s.of("constraint"))
        for key, prof in self.domains(s):
            for x in prof.get("expertise", []):
                mand = legal and re.search(r"law|legal|compliance", x, re.I) is not None
                self.inferred(s, "expertise_requirement", x, [self.dbasis(key)], mandatory=mand)
        for x in (K.GENERIC["expertise"] if self.undertaking(s) else []):
            self.inferred(s, "expertise_requirement", x, ["domain:generic"], mandatory=False)
        if legal and not any(e.attrs["mandatory"] for e in self.mine(s, "expertise_requirement")):
            self.inferred(s, "expertise_requirement", "Legal and regulatory compliance", [c.id for c in s.of("constraint") if c.attrs.get("source") == "domain law"][:2], mandatory=True)

    @op("Available capability examination")
    def available(self, s: Substance):
        # Only assets that describe people or skills can supply expertise ("grant funding" is not grant-writing skill).
        skilled = [a for a in s.of("asset") if re.search(r"\b(experience|experienced|skilled|skills|licensed|certified|degree|team|staff|expert|expertise|background|years|trained|contractor|lawyer|attorney|accountant|engineer|developer|consultant|mentor)\b", a.text, re.I)]
        for r in self.mine(s, "expertise_requirement"):
            match = next((a for a in skilled if len(T.lemmas(r.text) & T.lemmas(a.text)) >= 1 and T.similarity(r.text, a.text) >= 0.2), None)
            if match:
                self.add(s, "capability_match", f"{r.text} ← {match.text}", CONFIRMED, list(match.basis) + [r.id])
            else:
                self.unresolved(s, "capability_gap", f"{'Required' if r.attrs['mandatory'] else 'Needed'}: {r.text}", [r.id], mandatory=r.attrs["mandatory"])

    @reflex("Domain")
    def r_dom(self, s: Substance):
        n = len(self.mine(s, "expertise_requirement"))
        return (n > 0, f"{n} areas of expertise required; {len(self.mine(s, 'capability_gap'))} not shown to be available")


class PredictabilityAnalysis(NativeMethodology):
    id = "SF-42"

    @op("Variable identification")
    def variables(self, s: Substance):
        ex = [v for v in s.of("system_variable") if not v.attrs.get("endogenous")]
        cu = s.of("critical_uncertainty")
        loops = [l for l in s.facts.get("loops", []) if l.get("type") == "reinforcing"]
        for g in terminal_goals(s):
            unknowns = len(cu) + len(s.of("resource_gap")) + (0 if s.of("baseline", status=CONFIRMED) else 1)
            level = "low" if unknowns >= 6 else "moderate" if unknowns >= 3 else "high"
            self.inferred(s, "predictability", f"{g.text}: {level} predictability — {unknowns} unresolved determinant(s), {len(ex)} exogenous driver(s)"
                          + (f", {len(loops)} reinforcing loop(s) that amplify early results either way" if loops else ""), [g.id] + [c.id for c in cu], level=level)

    @op("Horizon definition")
    def horizon(self, s: Substance):
        if not s.of("time_condition"):
            self.unresolved(s, "prediction_horizon", "No time horizon, so no outcome can be projected to a date", self.intent_basis(s))

    @reflex("Probability")
    def r_prob(self, s: Substance):
        return (True, "Predictability is classified from the count of unknowns; no numerical forecast is produced")


class FailureModeAnalysis(NativeMethodology):
    id = "SF-43"
    MODES = (("omission", "does not happen"), ("degradation", "happens inadequately"), ("timing", "happens too late"))

    @op("Function identification")
    def functions(self, s: Substance):
        s.facts["fmea_functions"] = [e.id for e in s.of("activity")]

    @op("Failure mode generation")
    def modes(self, s: Substance):
        clo = successors(s)
        gated = {s.get(l.src).text for l in s.links if l.rel == "gated_by"} if s.of("play") else set()
        play_by_act = {}
        for p in s.of("play"):
            m = re.search(r": (.+?)\. Requires", p.text)
            if m:
                play_by_act[m.group(1)] = p
        gaps = defaultdict(list)
        for g in s.of("resource_gap"):
            gaps[g.attrs.get("category")].append(g)
        rows = []
        for fid in s.facts.get("fmea_functions", []):
            a = s.get(fid)
            down = len(clo.get(a.text, ()))
            severity = "high" if down >= 2 else "medium" if down == 1 else "low"
            later_gate = any(any(x in t for x in clo.get(a.text, ())) for t in gated) or (play_by_act.get(a.text) and s.linked(play_by_act[a.text], "gated_by"))
            detect = "detectable at a later decision point" if later_gate else "no detection point established"
            causes = [g for c in activity_categories(a.text) for g in gaps.get(c, [])]
            for mode, desc in self.MODES:
                el = self.inferred(s, "failure_mode", f"{a.text} {desc}", [fid] + [c.id for c in causes[:2]], mode=mode, severity=severity,
                                   occurrence="unestablished", detection=detect, downstream=down)
                rows.append(el)
        sev = {"high": 0, "medium": 1, "low": 2}
        rows.sort(key=lambda e: (sev[e.attrs["severity"]], -len([b for b in e.basis if b in s.elements and s.get(b).kind == "resource_gap"]),
                                 e.attrs["detection"] != "no detection point established", -e.attrs["downstream"]))
        s.facts["fmea_ranking"] = [e.id for e in rows]

    @op("Criticality examination")
    def criticality(self, s: Substance):
        top, seen = [], set()
        for i in s.facts.get("fmea_ranking", []):
            e = s.get(i)
            if e.basis[0] not in seen:
                seen.add(e.basis[0])
                top.append(e)
            if len(top) == 5:
                break
        for i, e in enumerate(top, 1):
            self.inferred(s, "critical_failure", f"{i}. {e.text} — severity {e.attrs['severity']} ({e.attrs['downstream']} later activities), {e.attrs['detection']}", [e.id])

    @reflex("Occurrence")
    def r_occ(self, s: Substance):
        return (all(e.attrs.get("occurrence") == "unestablished" for e in self.mine(s, "failure_mode")), "No failure probability is invented")

    @reflex("Detectability")
    def r_det(self, s: Substance):
        blind = [e for e in self.mine(s, "failure_mode") if e.attrs["detection"] == "no detection point established" and e.attrs["severity"] == "high"]
        return (not blind, "Every high-severity failure has a later point where it would be detected" if not blind else f"{len(blind)} high-severity failure mode(s) have no detection point")


LAYER = [EthicalImpactAssessment, FeasibilityValidation, RedundancyAnalysis, BiasScan, ProtocolDefinition, TraceabilitySetup,
         ReadinessScoring, ConflictResolution, StakeholderReview, AuditabilityFramework, PersonaFitValidation, PredictabilityAnalysis,
         FailureModeAnalysis]
