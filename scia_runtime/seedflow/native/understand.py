"""Layer 1 — Understand (SF-01 to SF-13): establish understanding."""
from __future__ import annotations

import re

from scia_runtime.seedflow.native import knowledge as K
from scia_runtime.seedflow.native import text as T
from scia_runtime.seedflow.native.methodology import NativeMethodology, op, reflex
from scia_runtime.seedflow.native.substance import CONFIRMED, INFERRED, UNRESOLVED, Substance

IMPLIED_PURPOSE = {"reentry": "Economic reintegration of the intended beneficiaries", "housing": "Housing stability for the intended beneficiaries",
                   "employment": "Economic security for the intended beneficiaries", "health": "Improved health of the intended beneficiaries",
                   "education": "Skill attainment by the intended beneficiaries", "community": "Benefit to the community concerned",
                   "technology": "Work done more effectively for its users", "enterprise": "A viable, self-sustaining enterprise"}


class DeepIntentMapping(NativeMethodology):
    id = "SF-01"

    @op("Intent preservation")
    def preserve(self, s: Substance):
        whole = T.Span(0, len(s.inquiry), s.inquiry.strip())
        self.confirmed(s, "inquiry", whole)
        if s.locked_intent.strip() == s.inquiry.strip():
            self.confirmed(s, "intent", whole)
        else:
            self.add(s, "intent", s.locked_intent, CONFIRMED, ["rule:locked-intent"])

    @op("Semantic examination")
    def semantic(self, s: Substance):
        for sent in T.sentences(s.inquiry):
            self.confirmed(s, "statement", sent, hedged=bool(T.HEDGE_RE.search(sent.text)), question=sent.text.rstrip().endswith("?"))

    @op("Intent decomposition")
    def decompose(self, s: Substance):
        text = s.inquiry
        s.facts["inquiry_type"] = "statement"
        for sent in T.sentences(text):
            m = T.LEAD_RE.search(sent.text)
            if m:
                start = sent.start + m.end()
            elif sent.text.split() and T.is_verb(sent.text.split()[0]):
                start = sent.start
            else:
                continue
            end = sent.end
            pm = T.PURPOSE_RE.search(text, start, end)
            if pm and pm.start() > start:
                end = pm.start()
            clause = T.Span(start, end, T.clean(text[start:end]))
            if not clause.text:
                continue
            s.facts["inquiry_type"] = "undertaking"
            self.confirmed(s, "requested_action", clause)
            for part in T.split_coordinated(clause):
                rm = T.REL_RE.match(part.text)
                if rm and T.is_verb(rm.group("verb")):
                    head = part.text[: rm.end("head")]
                    hs = T.Span(part.start, part.start + len(head), T.clean(head))
                    obj_text = part.text[rm.start("verb"):]
                    os_ = T.Span(part.start + rm.start("verb"), part.end, T.clean(obj_text))
                    means = self.confirmed(s, "means", hs)
                    a = self.confirmed(s, "objective", hs, role="instrumental")
                    b = self.confirmed(s, "objective", os_, role="terminal")
                    s.link(means, "intended_to_produce", b, self.id)
                    s.link(a, "contributes_to", b, self.id)
                else:
                    self.confirmed(s, "objective", part, role="terminal")
        for m in T.PURPOSE_RE.finditer(text):
            self.confirmed(s, "purpose", T.span_of(text, m, 1))
        for m in T.MEANS_RE.finditer(text):
            self.confirmed(s, "means", T.span_of(text, m, 1))
        excl_spans = [T.span_of(text, m, 1) for m in T.EXCLUDE_RE.finditer(text)]
        for sp in T.population_spans(text):
            inside = any(x.start <= sp.start and sp.end <= x.end for x in excl_spans)
            self.confirmed(s, "protected_party" if inside else "beneficiary", sp)
        for rx, kind in ((T.REQUIRE_RE, "requirement"), (T.EXCLUDE_RE, "exclusion"), (T.PREFER_RE, "preference"), (T.HAVE_RE, "asset")):
            for m in rx.finditer(text):
                sp = T.span_of(text, m, 0 if kind in ("requirement", "preference") else 1)
                parts = [sp]
                if kind == "asset":  # "funding and a contractor" is two assets
                    parts, cur = [], sp.start
                    for mm in re.finditer(r",?\s+and\s+(?=(?:a|an|the|our|my|\$|\d)\b|\$)", sp.text):
                        seg = sp.text[cur - sp.start:mm.start()]
                        parts.append(T.Span(cur, cur + len(seg), T.clean(seg)))
                        cur = sp.start + mm.end()
                    seg = sp.text[cur - sp.start:]
                    parts.append(T.Span(cur, cur + len(seg), T.clean(seg)))
                for p in parts:
                    if len(p.text.split()) >= 2 or kind == "asset":
                        self.confirmed(s, kind, p)
        for o in s.of("objective", by=self.id):
            np_ = T.head_noun_phrase(o.text)
            if np_:
                sp = T.find(text, np_)
                if sp:
                    self.confirmed(s, "subject", sp)
        if not s.of("objective", by=self.id):
            if s.facts["inquiry_type"] != "undertaking" and "?" in text:
                s.facts["inquiry_type"] = "informational"
            first = T.sentences(text)[0] if T.sentences(text) else T.Span(0, len(text), text)
            self.confirmed(s, "objective", first, role="terminal", note="no explicit request form; the whole statement is treated as the objective")

    @op("Relationship establishment")
    def relate(self, s: Substance):
        objs = s.of("objective", by=self.id)
        linked = {l.src for l in s.links if l.rel == "intended_to_produce"}
        for m in s.of("means", by=self.id):  # "by/through/using X" names the means for the stated objective
            if m.id not in linked:
                for o in [o for o in objs if o.attrs.get("role") == "terminal" and o.text.lower() != m.text.lower()]:
                    s.link(m, "intended_to_produce", o, self.id)
        for act in s.of("requested_action", by=self.id):
            for o in objs:
                s.link(act, "pursues", o, self.id)
        for o in objs:
            for p in s.of("purpose", by=self.id):
                s.link(o, "contributes_to", p, self.id)
            for b in s.of("beneficiary", by=self.id):
                if b.text.lower() in o.text.lower() or not s.of("purpose"):
                    s.link(o, "benefits", b, self.id)

    @op("Objective differentiation")
    def differentiate(self, s: Substance):
        objs = s.of("objective", by=self.id)
        if len(objs) > 1:
            self.unresolved(s, "priority_question", "Relative priority among the objectives: " + "; ".join(o.text for o in objs), [o.id for o in objs])

    @op("Implication examination")
    def implications(self, s: Substance):
        if s.of("purpose", by=self.id):
            return
        bens = s.of("beneficiary", by=self.id)
        found = {k for k, _ in K.detect(s.inquiry)}
        for key in ("reentry", "housing", "health", "education", "employment", "community", "technology", "enterprise"):
            if key in found and (bens or key in ("enterprise", "technology")):
                self.inferred(s, "purpose", IMPLIED_PURPOSE[key] + (f" ({bens[0].text})" if bens else ""),
                              [b.id for b in bens[:1]] + [self.dbasis(key)], interpretation=True)
                break

    @op("Ambiguity examination")
    def ambiguity(self, s: Substance):
        for sp, needs in T.vague_terms(s.inquiry):
            self.unresolved(s, "ambiguity", f"“{sp.text}” does not establish {needs}", [sp.basis])
        dims = {"scale": T.quantities(s.inquiry), "location": T.locations(s.inquiry), "timeframe": T.time_expressions(s.inquiry)}
        for dim, found in dims.items():
            if not found:
                self.unresolved(s, "ambiguity", f"The inquiry does not establish the {dim}", self.intent_basis(s), dimension=dim)

    @op("Epistemic qualification")
    def epistemic(self, s: Substance):
        own = s.of(by=self.id)
        s.facts["sf01_status"] = {st: sum(e.status == st for e in own) for st in (CONFIRMED, INFERRED, UNRESOLVED)}

    @op("Intent consistency examination")
    def consistency(self, s: Substance):
        clashes = []
        for o in s.of("objective", by=self.id):
            for x in s.of("exclusion", by=self.id):
                shared = T.lemmas(o.text) & T.lemmas(x.text)
                if len(shared) >= 2:
                    clashes.append((o, x, shared))
        for o, x, shared in clashes:
            self.unresolved(s, "contradiction", f"Objective “{o.text}” overlaps exclusion “{x.text}” ({', '.join(sorted(shared))})", [o.id, x.id])

    @op("Intellectual synthesis")
    def synthesize(self, s: Substance):
        parts = []
        means = s.of("means", by=self.id)
        terminal = [o for o in s.of("objective", by=self.id) if o.attrs.get("role") == "terminal"]
        if means:
            parts.append("Undertaking: " + "; ".join(m.text for m in means))
        if terminal:
            parts.append("Objective: " + "; ".join(o.text for o in terminal))
        bens = s.of("beneficiary", by=self.id)
        if bens:
            parts.append("Beneficiaries: " + "; ".join(b.text for b in bens))
        self.inferred(s, "intent_structure", " · ".join(parts) or "Intent recorded as stated", [e.id for e in means + terminal + bens])

    @reflex("Fidelity examination")
    def r_fidelity(self, s: Substance):
        bad = [e for e in s.of(status=CONFIRMED, by=self.id) for b in e.basis if b.startswith("span:") and T.clean(s.span_text(b)) != e.text]
        return (not bad, "Every confirmed element is the inquiry's own wording" if not bad else f"{len(bad)} confirmed element(s) do not match their source span")

    @reflex("Exclusion examination")
    def r_exclusion(self, s: Substance):
        n = len(s.of("contradiction", by=self.id))
        return (n == 0, "No objective overlaps a stated exclusion" if not n else f"{n} objective(s) overlap a stated exclusion; kept unresolved")

    @reflex("Hierarchy examination")
    def r_hierarchy(self, s: Substance):
        objs = s.of("objective", by=self.id)
        ok = len(objs) <= 1 or bool(s.of("priority_question", by=self.id))
        return (ok, f"{len(objs)} objective(s); priority among them is {'preserved as unresolved' if len(objs) > 1 else 'not in question'}")

    @reflex("Means–end examination")
    def r_means_end(self, s: Substance):
        means = {m.text.lower() for m in s.of("means", by=self.id)}
        wrong = [o for o in s.of("objective", by=self.id) if o.text.lower() in means and o.attrs.get("role") == "terminal"]
        return (not wrong, "Proposed means are not treated as ultimate ends" if not wrong else "A means is recorded as a terminal objective")

    @reflex("Interpretation examination")
    def r_interp(self, s: Substance):
        inter = [e for e in s.of(by=self.id) if e.attrs.get("interpretation")]
        ok = all(e.status != CONFIRMED for e in inter)
        return (ok, f"{len(inter)} interpretation(s), none presented as confirmed")

    @reflex("Ambiguity examination")
    def r_ambiguity(self, s: Substance):
        n = len(s.of("ambiguity", by=self.id))
        return (True, f"{n} ambiguit{'y' if n == 1 else 'ies'} preserved rather than resolved by assumption")


class ContextualAnalysis(NativeMethodology):
    id = "SF-02"

    @op("Intent anchoring")
    def anchor(self, s: Substance):
        s.facts["domains"] = [k for k, _ in K.detect(s.inquiry)]

    @op("Contextual recovery")
    def recover(self, s: Substance):
        for sp in T.locations(s.inquiry):
            self.confirmed(s, "location", sp)
        for sp in T.time_expressions(s.inquiry):
            self.confirmed(s, "time_condition", sp)
        for m in T.COND_RE.finditer(s.inquiry):
            self.confirmed(s, "condition", T.span_of(s.inquiry, m))
        for sp in T.quantities(s.inquiry):
            self.confirmed(s, "quantity", sp)

    @op("Contextual classification")
    def classify(self, s: Substance):
        for key, found in K.detect(s.inquiry):
            spans = [sp for sp in (T.find(s.inquiry, f) for f in found) if sp]
            self.inferred(s, "domain", f"{K.PROFILES[key]['label']} (signals: {', '.join(found[:5])})", [sp.basis for sp in spans[:3]], profile=key)
        if not s.facts["domains"]:
            self.unresolved(s, "domain", "The field of the undertaking could not be determined from the wording", self.intent_basis(s))

    @op("Relationship mapping")
    def relationships(self, s: Substance):
        for loc in s.of("location", by=self.id):
            self.unresolved(s, "jurisdiction", f"Laws and institutions governing {loc.text} apply; their content is not established here", [loc.id])
        for key, prof in self.domains(s):
            for inst in prof.get("legal", [])[:3]:
                self.inferred(s, "institutional_context", inst, [self.dbasis(key)])

    @op("Contextual gap recognition")
    def gaps(self, s: Substance):
        present = {"location": s.of("location", by=self.id), "timeframe": s.of("time_condition", by=self.id),
                   "existing resources": s.of("asset"), "scale": s.of("quantity", by=self.id), "prior attempts": []}
        for dim, desc in K.GENERIC["context_dimensions"].items():
            if not present.get(dim):
                self.unresolved(s, "context_gap", f"{desc}: not established", self.intent_basis(s), dimension=dim)

    @reflex("Contextual completeness")
    def r_complete(self, s: Substance):
        gaps = self.mine(s, "context_gap")
        return (len(gaps) < 5, f"{5 - len(gaps)} of 5 context dimensions established; {len(gaps)} preserved as gaps")

    @reflex("Jurisdictional")
    def r_juris(self, s: Substance):
        locs = self.mine(s, "location")
        return (bool(locs), "Jurisdiction can be determined from the stated location" if locs else "No location, so the governing jurisdiction is unknown")

    @reflex("Generalization")
    def r_general(self, s: Substance):
        ctx = self.mine(s, "institutional_context")
        return (all(e.status == INFERRED for e in ctx), "Domain-typical context is kept as inferred, not asserted as this inquiry's facts")


class StakeholderElicitation(NativeMethodology):
    id = "SF-03"

    @op("Stakeholder discovery")
    def discover(self, s: Substance):
        intent = self.intent_basis(s)
        if re.search(r"\b(i|we|my|our)\b", s.inquiry, re.I):
            m = re.search(r"\b(i|we|my|our)\b", s.inquiry, re.I)
            self.add(s, "stakeholder", f"Originator of the inquiry (“{m.group(0)}”)", CONFIRMED, [f"span:{m.start()}-{m.end()}"], role="originator")
        else:
            self.inferred(s, "stakeholder", "Originator of the inquiry", intent, role="originator")
        for b in s.of("beneficiary"):
            el = self.add(s, "stakeholder", b.text, CONFIRMED, list(b.basis), role="beneficiary")
            s.link(el, "same_as", b, self.id)
        for p in s.of("protected_party"):
            el = self.add(s, "stakeholder", p.text, CONFIRMED, list(p.basis), role="protected", interest="Not to be harmed by the undertaking")
            s.link(el, "same_as", p, self.id)
        for key, prof in self.domains(s):
            for role, interest in prof["stakeholders"]:
                if any(T.similarity(role, x.text) > 0.4 for x in s.of("stakeholder", by=self.id)):
                    continue
                self.inferred(s, "stakeholder", role, [self.dbasis(key)], role="domain", interest=interest)

    @op("Interest elicitation")
    def interests(self, s: Substance):
        for st in self.mine(s, "stakeholder"):
            if st.attrs.get("role") == "originator":
                txt = "Accomplishment of the stated intent"
            elif st.attrs.get("role") == "beneficiary":
                obj = [o.text for o in s.of("objective") if o.attrs.get("role") == "terminal"]
                txt = f"Receiving the intended outcome ({obj[0]})" if obj else "Receiving the intended outcome"
            else:
                txt = st.attrs.get("interest", "")
            if txt:
                el = self.inferred(s, "interest", f"{st.text}: {txt}", [st.id])
                s.link(st, "holds", el, self.id)

    @op("Alignment and conflict recognition")
    def conflicts(self, s: Substance):
        doms = s.facts.get("domains", [])
        bens = [x for x in self.mine(s, "stakeholder") if x.attrs.get("role") == "beneficiary"]
        orig = [x for x in self.mine(s, "stakeholder") if x.attrs.get("role") == "originator"]
        if "enterprise" in doms and bens and orig:
            self.inferred(s, "stakeholder_tension", f"Commercial viability for the originator may compete with benefit to {bens[0].text} (e.g. wages, hiring standards, pricing)",
                          [orig[0].id, bens[0].id, self.dbasis("enterprise")])

    @op("Representation examination")
    def representation(self, s: Substance):
        for b in [x for x in self.mine(s, "stakeholder") if x.attrs.get("role") == "beneficiary"]:
            self.unresolved(s, "representation", f"Whether {b.text} take part in shaping the undertaking is not established", [b.id])

    @op("Knowledge gap recognition")
    def gaps(self, s: Substance):
        if not any(x.attrs.get("role") == "beneficiary" for x in self.mine(s, "stakeholder")):
            self.unresolved(s, "stakeholder_gap", "The inquiry names no intended beneficiary", self.intent_basis(s))
        self.unresolved(s, "stakeholder_gap", "Who holds decision authority over the undertaking is not established", self.intent_basis(s))

    @reflex("Stakeholder completeness")
    def r_complete(self, s: Substance):
        roles = {x.attrs.get("role") for x in self.mine(s, "stakeholder")}
        ok = {"originator", "beneficiary"} <= roles
        return (ok, f"Roles present: {', '.join(sorted(r for r in roles if r))}")

    @reflex("Evidence")
    def r_evidence(self, s: Substance):
        dom = [x for x in self.mine(s, "stakeholder") if x.attrs.get("role") == "domain"]
        return (all(x.status == INFERRED for x in dom), f"{len(dom)} domain-typical stakeholder(s) kept as inferred")


class NeedsAssessment(NativeMethodology):
    id = "SF-04"

    @op("Desired-state examination")
    def desired(self, s: Substance):
        for o in [o for o in s.of("objective") if o.attrs.get("role") == "terminal"]:
            el = self.inferred(s, "desired_state", f"A state in which: {o.text}", [o.id])
            s.link(o, "defines", el, self.id)

    @op("Current-state examination")
    def current(self, s: Substance):
        if s.of("asset"):
            for a in s.of("asset"):
                self.add(s, "current_state", f"The originator already has {a.text}", CONFIRMED, list(a.basis))
        self.unresolved(s, "current_state", "The present situation relative to each objective is not described", self.intent_basis(s))

    @op("Discrepancy examination")
    def discrepancy(self, s: Substance):
        for d in self.mine(s, "desired_state"):
            self.unresolved(s, "discrepancy", f"Gap between the current state and “{d.text}” cannot be sized", [d.id])

    @op("Functional abstraction")
    def functional(self, s: Substance):
        for key, prof in self.domains(s):
            for n in prof["needs"]:
                self.inferred(s, "need", n, [self.dbasis(key)], level="functional")
        for n in (K.GENERIC["needs"] if self.undertaking(s) else []):
            self.inferred(s, "need", n, ["domain:generic"], level="functional")

    @op("Stakeholder need examination")
    def stakeholder_needs(self, s: Substance):
        for st in s.of("stakeholder"):
            if st.attrs.get("role") == "beneficiary":
                self.inferred(s, "need", f"{st.text} can access and benefit from the outcome", [st.id], level="stakeholder")

    @op("Satisfaction criteria establishment")
    def criteria(self, s: Substance):
        for n in self.mine(s, "need"):
            self.unresolved(s, "satisfaction_criterion", f"What would show that “{n.text}” is met", [n.id])

    @reflex("Solution substitution")
    def r_subst(self, s: Substance):
        means = {m.text.lower() for m in s.of("means")}
        bad = [n for n in self.mine(s, "need") if n.text.lower() in means]
        return (not bad, "Needs are stated as requirements, not as the proposed solution" if not bad else f"{len(bad)} need(s) restate a proposed means")

    @reflex("Current-state")
    def r_current(self, s: Substance):
        cs = self.mine(s, "current_state")
        return (any(c.status == CONFIRMED for c in cs), "Current state partly established" if any(c.status == CONFIRMED for c in cs) else "Current state is not established; needs cannot be sized")


class DataRequirements(NativeMethodology):
    id = "SF-05"

    @op("Determination identification")
    def determinations(self, s: Substance):
        for o in [o for o in s.of("objective") if o.attrs.get("role") == "terminal"]:
            self.inferred(s, "determination", f"Whether and how far “{o.text}” is achieved", [o.id])

    @op("Knowledge-gap examination")
    def gaps(self, s: Substance):
        # A context gap that repeats an SF-01 ambiguity (same dimension) is one information need, not two.
        covered = {u.attrs.get("dimension") for u in s.of("ambiguity") if u.attrs.get("dimension")}
        for u in s.of(status=UNRESOLVED):
            if u.kind == "context_gap" and u.attrs.get("dimension") in covered:
                continue
            if u.by != self.id and u.kind in ("ambiguity", "context_gap", "current_state", "discrepancy", "stakeholder_gap"):
                el = self.unresolved(s, "information_requirement", f"Establish: {u.text}", [u.id])
                s.link(el, "resolves", u, self.id)

    @op("Measurement specification")
    def measures(self, s: Substance):
        for d in self.mine(s, "determination"):
            obj = s.get(d.basis[0]).text
            self.unresolved(s, "indicator", f"Indicator, baseline and target for: {obj}", [d.id])

    @op("Source examination")
    def sources(self, s: Substance):
        self.inferred(s, "information_source", "The originator (for intent, resources and constraints)", self.intent_basis(s))
        for st in s.of("stakeholder"):
            if st.attrs.get("role") == "beneficiary":
                self.inferred(s, "information_source", f"{st.text} (for needs and barriers)", [st.id])
        for key, prof in self.domains(s):
            if prof.get("sensitive_data"):
                self.inferred(s, "authorization_requirement", f"Collecting {prof['sensitive_data']} requires consent and protection", [self.dbasis(key)])

    @reflex("Information completeness")
    def r_complete(self, s: Substance):
        n = len(self.mine(s, "information_requirement"))
        return (True, f"{n} information requirement(s) derived from unresolved understanding")

    @reflex("Authorization")
    def r_auth(self, s: Substance):
        need = any(p.get("sensitive_data") for _, p in self.domains(s))
        have = bool(self.mine(s, "authorization_requirement"))
        return (have or not need, "Sensitive information has an authorization requirement" if need else "No sensitive information category detected")


class BoundaryDefinition(NativeMethodology):
    id = "SF-06"

    @op("Inclusion examination")
    def include(self, s: Substance):
        for o in s.of("objective"):
            self.add(s, "in_scope", o.text, o.status, [o.id])
        for b in s.of("beneficiary"):
            self.add(s, "in_scope", f"Serving {b.text}", CONFIRMED, list(b.basis))

    @op("Exclusion examination")
    def exclude(self, s: Substance):
        for x in s.of("exclusion"):
            self.add(s, "out_of_scope", x.text, CONFIRMED, list(x.basis))

    @op("Boundary-gap examination")
    def gaps(self, s: Substance):
        for dim in ("geographic boundary", "time boundary", "organizational boundary (who is inside the undertaking)"):
            key = dim.split()[0]
            have = (key == "geographic" and s.of("location")) or (key == "time" and s.of("time_condition"))
            if not have:
                self.unresolved(s, "boundary_gap", f"The {dim} is not established", self.intent_basis(s))
        doms = set(s.facts.get("domains", []))
        for key in ("finance", "technology", "housing", "health"):
            if key not in doms:
                self.unresolved(s, "boundary_question", f"Whether {K.PROFILES[key]['label'].lower()} is inside the undertaking is not stated", ["rule:adjacent-domain"])

    @reflex("Scope expansion")
    def r_expand(self, s: Substance):
        extra = [e for e in self.mine(s, "in_scope") if e.status != CONFIRMED and not s.get(e.basis[0]).kind == "objective"]
        return (not extra, "Scope contains only what the inquiry states")

    @reflex("Exclusion")
    def r_excl(self, s: Substance):
        return (True, f"{len(self.mine(s, 'out_of_scope'))} stated exclusion(s) carried as boundaries")


class ConstraintIdentification(NativeMethodology):
    id = "SF-07"

    @op("Explicit restriction recovery")
    def explicit(self, s: Substance):
        for r in s.of("requirement"):
            self.add(s, "constraint", r.text, CONFIRMED, list(r.basis), binding="hard", source="stated requirement")
        for x in s.of("exclusion"):
            self.add(s, "constraint", f"Must not: {x.text}", CONFIRMED, list(x.basis), binding="hard", source="stated exclusion")
        for p in s.of("preference"):
            self.add(s, "constraint", p.text, CONFIRMED, list(p.basis), binding="soft", source="stated preference")
        for t in s.of("time_condition"):
            self.add(s, "constraint", f"Time: {t.text}", CONFIRMED, list(t.basis), binding="hard", source="stated timeframe")

    @op("Contextual restriction examination")
    def contextual(self, s: Substance):
        for key, prof in self.domains(s):
            for law in prof.get("legal", []):
                self.inferred(s, "constraint", f"Compliance: {law}", [self.dbasis(key)], binding="hard", source="domain law")

    @op("Resource examination")
    def resources(self, s: Substance):
        for dim in ("budget", "people and time available", "authority to act"):
            self.unresolved(s, "constraint", f"Limits on {dim} are not established", self.intent_basis(s), binding="unknown", source="resource")

    @op("Binding-force examination")
    def binding(self, s: Substance):
        s.facts["hard_constraints"] = [c.id for c in self.mine(s, "constraint") if c.attrs.get("binding") == "hard"]

    @reflex("Binding-force")
    def r_binding(self, s: Substance):
        soft_as_hard = [c for c in self.mine(s, "constraint") if c.attrs.get("source") == "stated preference" and c.attrs.get("binding") == "hard"]
        return (not soft_as_hard, "Preferences are not treated as hard constraints")

    @reflex("Existence")
    def r_exist(self, s: Substance):
        dom = [c for c in self.mine(s, "constraint") if c.attrs.get("source") == "domain law"]
        return (all(c.status == INFERRED for c in dom), f"{len(dom)} domain legal constraint(s) kept as inferred until confirmed for the jurisdiction")


class AssumptionMapping(NativeMethodology):
    id = "SF-08"

    @op("Implicit assumption recovery")
    def implicit(self, s: Substance):
        for l in s.links:
            if l.rel == "intended_to_produce":
                a, b = s.get(l.src), s.get(l.dst)
                el = self.inferred(s, "assumption", f"{a.text} will in fact produce: {b.text}", [a.id, b.id], category="causal", materiality="high")
                s.link(el, "underlies", b, self.id)
        for st in s.of("stakeholder"):
            if st.attrs.get("role") == "beneficiary":
                self.inferred(s, "assumption", f"{st.text} want and can take up what is offered", [st.id], category="behavioral", materiality="high")
        doms = s.facts.get("domains", [])
        if "enterprise" in doms:
            self.inferred(s, "assumption", "There is enough demand for what the enterprise will offer", [self.dbasis("enterprise")], category="market", materiality="high")
        if self.undertaking(s):
            self.inferred(s, "assumption", "The originator can obtain the resources the undertaking requires", self.intent_basis(s), category="operational", materiality="high")

    @op("Presupposition examination")
    def presuppose(self, s: Substance):
        for e in s.of(status=INFERRED):
            if e.by != self.id and e.kind in ("purpose", "stakeholder", "need", "constraint"):
                self.inferred(s, "assumption", f"Inferred {e.kind} holds: {e.text}", [e.id], category="derived", materiality="medium")

    @op("Verification examination")
    def verification(self, s: Substance):
        for a in [a for a in self.mine(s, "assumption") if a.attrs.get("materiality") == "high"]:
            t = a.text if len(a.text) > 1 and a.text[1].isupper() else a.text[0].lower() + a.text[1:]
            self.unresolved(s, "verification_need", f"Evidence that {t}", [a.id])

    @reflex("Fact differentiation")
    def r_fact(self, s: Substance):
        return (all(a.status != CONFIRMED for a in self.mine(s, "assumption")), "No assumption is recorded as established fact")

    @reflex("Premise completeness")
    def r_complete(self, s: Substance):
        cats = {a.attrs.get("category") for a in self.mine(s, "assumption")}
        return (len(cats) >= 2, f"Assumption categories: {', '.join(sorted(c for c in cats if c))}")


class GoalDefinition(NativeMethodology):
    id = "SF-09"

    @op("Explicit goal recovery")
    def goals(self, s: Substance):
        for o in s.of("objective"):
            role = o.attrs.get("role", "terminal")
            g = self.add(s, "goal", o.text, o.status, [o.id], level=role)
            s.link(g, "defined_by", o, self.id)
        for p in s.of("purpose"):
            self.add(s, "goal", p.text, p.status, [p.id], level="purpose")

    @op("Hierarchical organization")
    def hierarchy(self, s: Substance):
        goals = self.mine(s, "goal")
        purpose = [g for g in goals if g.attrs["level"] == "purpose"]
        terminal = [g for g in goals if g.attrs["level"] == "terminal"]
        instr = [g for g in goals if g.attrs["level"] == "instrumental"]
        for i in instr:
            for t in terminal:
                s.link(i, "serves", t, self.id)
        for t in terminal:
            for p in purpose:
                s.link(t, "serves", p, self.id)

    @op("Operationalization")
    def operationalize(self, s: Substance):
        nums = T.quantities(s.inquiry)
        for g in self.mine(s, "goal"):
            target = next((q for q in nums if T.similarity(q.text, g.text) > 0 or q.text in g.text), None)
            if target:
                self.add(s, "target", f"{g.text} — target {target.text}", CONFIRMED, [target.basis, g.id])
            else:
                self.unresolved(s, "target", f"No measurable target for “{g.text}”", [g.id])

    @reflex("Purpose preservation")
    def r_purpose(self, s: Substance):
        return (bool([g for g in self.mine(s, "goal") if g.attrs["level"] in ("terminal", "purpose")]), "At least one terminal goal or purpose is preserved")

    @reflex("Target")
    def r_target(self, s: Substance):
        t = self.mine(s, "target")
        set_ = [x for x in t if x.status == CONFIRMED]
        return (bool(set_), f"{len(set_)} of {len(t)} goal(s) have a stated target")


class PrioritySetting(NativeMethodology):
    id = "SF-10"
    EMPH = re.compile(r"\b(most important|primarily|above all|first|priority|main|key|critical|especially)\b", re.I)

    @op("Explicit priority recovery")
    def explicit(self, s: Substance):
        for m in self.EMPH.finditer(s.inquiry):
            self.confirmed(s, "priority_signal", T.span_of(s.inquiry, m))

    @op("Precedence examination")
    def precedence(self, s: Substance):
        goals = s.of("goal")
        order = {"instrumental": 1, "terminal": 2, "purpose": 3}
        ranked = sorted(goals, key=lambda g: order.get(g.attrs.get("level"), 2))
        for i, g in enumerate(ranked, 1):
            self.inferred(s, "precedence", f"{i}. {g.text} ({g.attrs.get('level')})", [g.id], rank=i)
        s.facts["precedence"] = [g.id for g in ranked]

    @op("Noncompensatory examination")
    def noncomp(self, s: Substance):
        for cid in s.facts.get("hard_constraints", []):
            c = s.get(cid)
            self.inferred(s, "mandatory_condition", f"Must hold regardless of other gains: {c.text}", [c.id])

    @op("Importance examination")
    def importance(self, s: Substance):
        if not self.mine(s, "priority_signal") and len([g for g in s.of("goal") if g.attrs.get("level") != "purpose"]) > 1:
            self.unresolved(s, "importance", "The originator has not said which objective matters most; precedence is not importance", self.intent_basis(s))

    @reflex("Comparative justification")
    def r_just(self, s: Substance):
        return (True, "Order reflects dependency (means before ends), not judged importance")

    @reflex("Obligation")
    def r_oblig(self, s: Substance):
        return (len(self.mine(s, "mandatory_condition")) == len(s.facts.get("hard_constraints", [])), "Every hard constraint is carried as a mandatory condition")


class EthicsEvaluation(NativeMethodology):
    id = "SF-11"

    @op("Value recovery")
    def values(self, s: Substance):
        for w in sorted(K.VALUE_WORDS):
            sp = T.find(s.inquiry, w)
            if sp and re.search(rf"\b{re.escape(w)}\b", s.inquiry, re.I):
                self.confirmed(s, "value", sp)

    @op("Vulnerability examination")
    def vulnerability(self, s: Substance):
        low = s.inquiry.lower()
        for w in sorted(K.VULNERABLE_WORDS):
            if re.search(rf"\b{re.escape(w)}\b", low):
                sp = T.find(s.inquiry, w)
                self.inferred(s, "vulnerability", f"People described by “{sp.text}” may face heightened risk of harm or exclusion", [sp.basis])
        for key, prof in self.domains(s):
            if prof.get("vulnerable"):
                self.inferred(s, "vulnerability", f"{prof['label']} typically involves people facing structural disadvantage", [self.dbasis(key)])

    @op("Dignity examination")
    def dignity(self, s: Substance):
        for v in self.mine(s, "vulnerability")[:1]:
            self.inferred(s, "ethical_requirement", "Treat beneficiaries as participants with agency, not as objects of the program", [v.id], principle="dignity")

    @op("Consent examination")
    def consent(self, s: Substance):
        for a in s.of("authorization_requirement"):
            self.inferred(s, "ethical_requirement", f"Informed consent before collecting or using {a.text.split('Collecting ')[-1].split(' requires')[0]}", [a.id], principle="consent")

    @op("Power examination")
    def power(self, s: Substance):
        doms = s.facts.get("domains", [])
        if "employment" in doms or "housing" in doms:
            self.inferred(s, "power_asymmetry", "The originator would control jobs or housing that beneficiaries depend on", ["domain:employment" if "employment" in doms else "domain:housing"])

    @op("Harm examination")
    def harm(self, s: Substance):
        low = s.inquiry.lower()
        for w in sorted(K.HARM_WORDS):
            if w in low:
                sp = T.find(s.inquiry, w)
                self.confirmed(s, "harm_signal", sp)
        for p in self.mine(s, "power_asymmetry"):
            self.inferred(s, "potential_harm", "Dependence could be exploited through low pay, unsafe conditions or arbitrary dismissal", [p.id])

    @reflex("Vulnerability")
    def r_vuln(self, s: Substance):
        v = self.mine(s, "vulnerability")
        req = self.mine(s, "ethical_requirement")
        return (not v or bool(req), f"{len(v)} vulnerability signal(s); {len(req)} ethical requirement(s) derived")

    @reflex("Value attribution")
    def r_values(self, s: Substance):
        return (all(e.status == CONFIRMED for e in self.mine(s, "value")), "Only values the originator states are attributed to them")


class Normalization(NativeMethodology):
    id = "SF-12"
    SYNONYMS = [({"people", "individuals", "persons", "person", "individual"}, "people"),
                ({"returning", "reentering", "re-entering", "released", "formerly"}, "returning"),
                ({"jobs", "employment", "work", "positions"}, "employment"),
                ({"business", "company", "enterprise", "venture", "firm"}, "enterprise")]

    def canon(self, s: str) -> frozenset:
        out = set()
        for l in T.lemmas(s):
            for group, c in self.SYNONYMS:
                if l in group or l + "s" in group:
                    l = c
                    break
            out.add(l)
        return frozenset(out)

    @op("Terminology examination")
    def terms(self, s: Substance):
        for group, c in self.SYNONYMS:
            used = sorted({w for w in T.words(s.inquiry) if w in group})
            if len(used) > 1:
                self.inferred(s, "term_mapping", f"{', '.join(used)} → {c}", ["rule:synonyms"])

    @op("Equivalence examination")
    def equivalence(self, s: Substance):
        els = [e for e in s.elements.values() if e.kind not in ("statement", "inquiry", "intent")]
        groups: dict[tuple, list] = {}
        for e in els:
            key = (e.kind, self.canon(e.text))
            if key[1]:
                groups.setdefault(key, []).append(e)
        for (kind, _), es in groups.items():
            if len(es) > 1:
                canon = self.inferred(s, "canonical", f"{kind}: {es[0].text}", [x.id for x in es], members=len(es))
                for x in es:
                    s.link(x, "normalized_to", canon, self.id)
        s.facts["canonical_groups"] = sum(1 for es in groups.values() if len(es) > 1)
        self.inferred(s, "normalization_summary", f"{len(els)} elements examined; {s.facts['canonical_groups']} group(s) of equivalent representations"
                      + ("" if s.facts["canonical_groups"] else " — no normalization was needed"), ["rule:normalization"])

    @reflex("Distinction")
    def r_distinct(self, s: Substance):
        merged = [c for c in self.mine(s, "canonical")]
        return (all(len({s.get(b).kind for b in c.basis}) == 1 for c in merged), "Only elements of the same kind are treated as equivalent")


class MotivationAnalysis(NativeMethodology):
    id = "SF-13"

    @op("Explicit reason identification")
    def reasons(self, s: Substance):
        for m in re.finditer(r"\bbecause\s+([^.;!?]+)", s.inquiry, re.I):
            self.confirmed(s, "motive", T.span_of(s.inquiry, m, 1))
        for p in s.of("purpose", status=CONFIRMED):
            self.add(s, "motive", p.text, CONFIRMED, list(p.basis))

    @op("Value examination")
    def values(self, s: Substance):
        for v in s.of("value"):
            self.add(s, "motive", f"Valuing {v.text}", CONFIRMED, list(v.basis))
        if s.of("beneficiary") and not self.mine(s, "motive"):
            self.inferred(s, "motive", "Concern for the named beneficiaries (mission motivation)", [s.of("beneficiary")[0].id], interpretation=True)

    @op("Incentive examination")
    def incentives(self, s: Substance):
        for key, prof in self.domains(s):
            for inc in prof.get("incentives", []):
                self.inferred(s, "incentive", inc, [self.dbasis(key)])

    @op("Stakeholder perspective examination")
    def perspectives(self, s: Substance):
        for i in s.of("interest")[:8]:
            self.inferred(s, "stakeholder_motive", i.text, [i.id])

    @reflex("Projection")
    def r_proj(self, s: Substance):
        interp = [e for e in self.mine(s, "motive") if e.attrs.get("interpretation")]
        return (all(e.status == INFERRED for e in interp), "Motives not stated by the originator are not attributed to them as fact")


LAYER = [DeepIntentMapping, ContextualAnalysis, StakeholderElicitation, NeedsAssessment, DataRequirements, BoundaryDefinition,
         ConstraintIdentification, AssumptionMapping, GoalDefinition, PrioritySetting, EthicsEvaluation, Normalization, MotivationAnalysis]
