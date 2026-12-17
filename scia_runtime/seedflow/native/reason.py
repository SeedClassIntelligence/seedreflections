"""Layer 2 — Reason (SF-14 to SF-30): transform established understanding into validated reasoning."""
from __future__ import annotations

import itertools
import re
from collections import defaultdict

from scia_runtime.seedflow.native import knowledge as K
from scia_runtime.seedflow.native import text as T
from scia_runtime.seedflow.native.methodology import NativeMethodology, op, reflex
from scia_runtime.seedflow.native.substance import CONFIRMED, INFERRED, UNRESOLVED, Element, Substance

STOCK_LIKE = {"cash reserves", "customers", "employees retained", "skills", "reputation", "units available", "users", "technical debt",
              "community trust", "housing stability", "stable employment", "maintenance backlog", "funding secured", "skills attained",
              "participation", "occupancy", "jobs available", "enrolment", "staff capacity", "features", "reliability"}
CROSS_LINKS = [({"enterprise", "employment"}, ("Revenue", "Jobs available", "+")),
               ({"enterprise", "employment"}, ("Payroll cost", "Operating costs", "+")),
               ({"employment", "reentry"}, ("Employees retained", "Stable employment", "+")),
               ({"enterprise", "reentry"}, ("Stable employment", "Reputation", "+")),
               ({"housing", "reentry"}, ("Units available", "Housing stability", "+")),
               ({"education", "employment"}, ("Skills attained", "Skills", "+"))]


def short(e: Element) -> str:
    t = e.text
    for pre in ("Evidence that ", "Establish: ", "Limits on "):
        if t.startswith(pre):
            t = t[len(pre):]
    return t.rstrip(".")


def terminal_goals(s: Substance) -> list[Element]:
    return [g for g in s.of("goal") if g.attrs.get("level") == "terminal"] or s.of("goal")


class ScenarioPlanning(NativeMethodology):
    id = "SF-14"
    WEIGHT = {"verification_need": 4, "constraint": 2, "ambiguity": 2, "context_gap": 1, "boundary_gap": 1}

    @op("Baseline establishment")
    def baseline(self, s: Substance):
        assets = s.of("current_state", status=CONFIRMED)
        if assets:
            for a in assets:
                self.add(s, "baseline", a.text, CONFIRMED, list(a.basis))
        else:
            self.unresolved(s, "baseline", "No baseline: the starting situation is not described", [e.id for e in s.of("current_state")][:1])

    @op("Uncertainty identification")
    def uncertainties(self, s: Substance):
        cands = [e for e in s.of(status=UNRESOLVED) if e.kind in self.WEIGHT]
        def score(e):
            w = self.WEIGHT[e.kind]
            if e.attrs.get("dimension") in ("scale", "location"):
                w += 1
            if e.kind == "constraint" and e.attrs.get("source") != "resource":
                w -= 1
            return w
        ranked = sorted(cands, key=lambda e: (-score(e), e.id))
        s.facts["uncertainties"] = [e.id for e in ranked]

    @op("Critical uncertainty examination")
    def critical(self, s: Substance):
        chosen, seen = [], set()
        for eid in s.facts.get("uncertainties", []):
            e = s.get(eid)
            key = e.kind + (e.attrs.get("dimension") or "") + (e.attrs.get("category") or "")
            if key in seen:
                continue
            seen.add(key)
            chosen.append(e)
            if len(chosen) == 2:
                break
        for e in chosen:
            self.unresolved(s, "critical_uncertainty", short(e), [e.id])
        s.facts["critical_uncertainties"] = [c.id for c in self.mine(s, "critical_uncertainty")]

    @op("Alternative condition construction")
    def construct(self, s: Substance):
        cu = [s.get(i) for i in s.facts.get("critical_uncertainties", [])]
        if not cu:
            return
        for combo in itertools.product((True, False), repeat=len(cu)):
            label = "; ".join(f"{c.text} — {'resolves favorably' if ok else 'does not'}" for c, ok in zip(cu, combo))
            fav = sum(combo)
            self.inferred(s, "scenario", label, [c.id for c in cu],
                          character="favorable" if fav == len(cu) else "adverse" if fav == 0 else "mixed")

    @op("Internal consistency examination")
    def consistency(self, s: Substance):
        s.facts["scenario_count"] = len(self.mine(s, "scenario"))

    @reflex("Uncertainty")
    def r_unc(self, s: Substance):
        return (all(c.status == UNRESOLVED for c in self.mine(s, "critical_uncertainty")), "Critical uncertainties stay unresolved; scenarios explore them, not predict them")

    @reflex("Modal")
    def r_modal(self, s: Substance):
        return (all(x.status == INFERRED for x in self.mine(s, "scenario")), f"{len(self.mine(s, 'scenario'))} scenario(s), all marked as possibilities")


class RootCauseAnalysis(NativeMethodology):
    id = "SF-15"

    @op("Phenomenon definition")
    def phenomenon(self, s: Substance):
        for g in terminal_goals(s)[:1]:
            words = g.text.split()
            np_ = " ".join(words[1:]) if words and T.is_verb(words[0]) else g.text
            el = self.inferred(s, "phenomenon", f"Insufficient {np_}", [g.id])
            s.facts["phenomenon"] = el.id

    @op("Candidate cause identification")
    def candidates(self, s: Substance):
        ph = s.facts.get("phenomenon")
        if not ph:
            return
        covered = set()
        for key, prof in self.domains(s):
            for c in prof.get("causes", []):
                el = self.inferred(s, "cause_hypothesis", c, [ph, self.dbasis(key)])
                s.link(el, "may_cause", ph, self.id)
                covered |= T.lemmas(c)
        for cat in K.GENERIC["cause_categories"]:
            if not (T.lemmas(cat) & covered):
                self.unresolved(s, "cause_question", f"Is a {cat.lower()} barrier contributing?", [ph, "domain:generic"])

    @op("Evidence-selection examination")
    def evidence(self, s: Substance):
        for h in self.mine(s, "cause_hypothesis")[:6]:
            self.unresolved(s, "evidence_need", f"Evidence for or against: {h.text}", [h.id])

    @reflex("Plurality")
    def r_plural(self, s: Substance):
        n = len(self.mine(s, "cause_hypothesis")) + len(self.mine(s, "cause_question"))
        return (n >= 2, f"{n} candidate cause(s) kept open; no single cause asserted")

    @reflex("Hypothesis")
    def r_hyp(self, s: Substance):
        return (not self.mine(s, "cause_hypothesis") or all(h.status != CONFIRMED for h in self.mine(s, "cause_hypothesis")), "Causes are hypotheses, not findings")


class RiskAssessment(NativeMethodology):
    id = "SF-16"

    def _risk(self, s, text, basis, scope, goals, source):
        severity = "high" if goals else "medium"
        el = self.inferred(s, "risk", text, basis, scope=scope, severity=severity, likelihood="unestablished", source=source)
        for g in goals:
            s.link(el, "threatens", g, self.id)
        return el

    @op("Risk-source identification")
    def sources(self, s: Substance):
        goals = terminal_goals(s)
        for a in s.of("assumption"):
            if a.attrs.get("materiality") == "high":
                self._risk(s, f"Assumption fails: {a.text}", [a.id], "internal" if a.attrs.get("category") == "operational" else "external", goals, "assumption")
        for key, prof in self.domains(s):
            for r, scope in prof.get("risks", []):
                self._risk(s, r, [self.dbasis(key)], scope, goals[:1] if scope == "internal" else [], "domain")
        for r, scope in (K.GENERIC["risks"] if self.undertaking(s) else []):
            self._risk(s, r, ["domain:generic"], scope, [], "generic")
        for t in s.of("stakeholder_tension"):
            self._risk(s, f"Stakeholder tension: {t.text}", [t.id], "internal", goals, "tension")
        for h in s.of("potential_harm"):
            self._risk(s, f"Harm to beneficiaries: {h.text}", [h.id], "internal", goals, "ethics")

    @op("Likelihood examination")
    def likelihood(self, s: Substance):
        nums = [q for q in T.quantities(s.inquiry) if "%" in q.text or "percent" in q.text]
        if not nums:
            self.unresolved(s, "likelihood_gap", "No likelihoods can be established: the inquiry supplies no rates, frequencies or history", self.intent_basis(s))

    @op("Severity examination")
    def severity(self, s: Substance):
        s.facts["risk_by_severity"] = {sev: [r.id for r in self.mine(s, "risk") if r.attrs["severity"] == sev] for sev in ("high", "medium")}

    @reflex("Probability")
    def r_prob(self, s: Substance):
        return (all(r.attrs.get("likelihood") == "unestablished" for r in self.mine(s, "risk")), "No probability is invented; likelihood is unestablished for every risk")

    @reflex("Consequence")
    def r_cons(self, s: Substance):
        linked = [r for r in self.mine(s, "risk") if s.linked(r, "threatens")]
        return (bool(linked), f"{len(linked)} risk(s) linked to the goals they threaten")


class OpportunityIdentification(NativeMethodology):
    id = "SF-17"

    @op("Asset examination")
    def assets(self, s: Substance):
        for a in s.of("asset"):
            self.add(s, "opportunity", f"Build on what the originator already has: {a.text}", CONFIRMED, list(a.basis), kind_="leverage")

    @op("Demand examination")
    def demand(self, s: Substance):
        ph = s.facts.get("phenomenon")
        if ph:
            self.inferred(s, "opportunity", f"Unmet need to address: {s.get(ph).text}", [ph], kind_="demand")

    @op("Partnership examination")
    def partners(self, s: Substance):
        for st in s.of("stakeholder"):
            if st.attrs.get("role") == "domain" and re.search(r"organi[sz]ations|agencies|employers|partners", st.text, re.I):
                self.inferred(s, "opportunity", f"Partner with {st.text.lower()}", [st.id], kind_="partnership")

    @op("Institutional examination")
    def institutional(self, s: Substance):
        for i in s.of("incentive"):
            self.inferred(s, "opportunity", f"Use incentive: {i.text}", [i.id], kind_="incentive")

    @reflex("Asset")
    def r_asset(self, s: Substance):
        have = s.of("asset")
        return (bool(have), f"{len(have)} existing asset(s) to build on" if have else "No existing assets stated; leverage opportunities cannot be identified")

    @reflex("Potentiality")
    def r_pot(self, s: Substance):
        return (all(o.status != CONFIRMED or o.attrs.get("kind_") == "leverage" for o in self.mine(s, "opportunity")), "Opportunities are potential, not established, unless they rest on stated assets")


class SWOTAnalysis(NativeMethodology):
    id = "SF-18"

    @op("Internal factor identification")
    def internal(self, s: Substance):
        for a in s.of("asset"):
            self.add(s, "strength", a.text, CONFIRMED, list(a.basis))
        for g in s.of("resource_gap") + [c for c in s.of("constraint") if c.attrs.get("source") == "resource"]:
            self.add(s, "weakness", f"Unestablished: {short(g)}", UNRESOLVED, [g.id])
        if not s.of("asset"):
            self.unresolved(s, "weakness", "No internal strengths are stated", self.intent_basis(s))

    @op("External factor identification")
    def external(self, s: Substance):
        for o in s.of("opportunity"):
            self.add(s, "swot_opportunity", o.text, o.status, [o.id])
        for r in s.of("risk"):
            if r.attrs.get("scope") == "external":
                self.add(s, "threat", r.text, r.status, [r.id])

    @op("Comparative examination")
    def compare(self, s: Substance):
        s.facts["swot"] = {k: len(self.mine(s, k)) for k in ("strength", "weakness", "swot_opportunity", "threat")}

    @reflex("Control")
    def r_control(self, s: Substance):
        bad = [t for t in self.mine(s, "threat") if s.get(t.basis[0]).attrs.get("scope") != "external"]
        return (not bad, "Threats are external factors only; internal deficiencies are weaknesses")


class SystemDynamicsMapping(NativeMethodology):
    id = "SF-19"

    @op("Component identification")
    def components(self, s: Substance):
        names = {}
        doms = set(s.facts.get("domains", []))
        links = [l for key, prof in self.domains(s) for l in prof.get("causal", [])] + [l for need, l in CROSS_LINKS if need <= doms]
        for key, prof in self.domains(s):
            for v in prof.get("variables", []):
                names.setdefault(v, key)
        for a, b, _ in links:
            names.setdefault(a, "cross")
            names.setdefault(b, "cross")
        s.facts["system_links"] = [list(l) for l in links]
        causes = {a for a, _, _ in links}
        effects = {b for _, b, _ in links}
        for v, key in names.items():
            kind = "stock" if v.lower() in STOCK_LIKE else "flow_or_rate"
            endo = v in causes and v in effects
            self.inferred(s, "system_variable", v, [self.dbasis(key) if key != "cross" else "rule:cross-domain"],
                          variable_kind=kind, endogenous=endo)

    @op("Exogenous examination")
    def exogenous(self, s: Substance):
        ex = [v.text for v in self.mine(s, "system_variable") if not v.attrs["endogenous"]]
        if ex:
            self.inferred(s, "system_boundary", "Driven from outside the modeled system: " + ", ".join(ex), [v.id for v in self.mine(s, "system_variable") if not v.attrs["endogenous"]])

    @op("Initial-condition examination")
    def initial(self, s: Substance):
        for v in [v for v in self.mine(s, "system_variable") if v.attrs["variable_kind"] == "stock"][:6]:
            self.unresolved(s, "initial_condition", f"Starting level of {v.text}", [v.id])

    @reflex("Stock")
    def r_stock(self, s: Substance):
        st = [v for v in self.mine(s, "system_variable") if v.attrs["variable_kind"] == "stock"]
        return (bool(st), f"{len(st)} accumulating quantit{'y' if len(st) == 1 else 'ies'} identified")


class CausalLoopDiagrams(NativeMethodology):
    id = "SF-20"

    @op("Causal link identification")
    def links(self, s: Substance):
        var = {v.text: v for v in s.of("system_variable")}
        graph = defaultdict(list)
        for a, b, pol in s.facts.get("system_links", []):
            if a in var and b in var:
                s.link(var[a], "causes", var[b], self.id, polarity=pol)
                graph[a].append((b, pol))
        s.facts["causal_graph"] = {k: v for k, v in graph.items()}

    @op("Cycle identification")
    def cycles(self, s: Substance):
        g = s.facts.get("causal_graph", {})
        nodes = sorted(set(g) | {b for edges in g.values() for b, _ in edges})
        found, seen = [], set()

        def dfs(start, node, path, pols):
            for nxt, pol in g.get(node, []):
                if nxt == start and len(path) >= 2:
                    key = frozenset(path)
                    if key not in seen:
                        seen.add(key)
                        found.append((list(path), pols + [pol]))
                elif nxt not in path and nodes.index(nxt) > nodes.index(start) and len(path) < 7:
                    dfs(start, nxt, path + [nxt], pols + [pol])
        for n in nodes:
            dfs(n, n, [n], [])
        s.facts["loops"] = [{"path": p, "polarities": pl} for p, pl in found]

    @op("Loop-polarity examination")
    def polarity(self, s: Substance):
        var = {v.text: v for v in s.of("system_variable")}
        for loop in s.facts.get("loops", []):
            neg = loop["polarities"].count("-")
            kind = "reinforcing" if neg % 2 == 0 else "balancing"
            loop["type"] = kind
            text = " → ".join(loop["path"] + [loop["path"][0]])
            self.inferred(s, "feedback_loop", f"{kind.capitalize()} loop: {text}", [var[n].id for n in loop["path"]], loop_type=kind)

    @reflex("Loop-closure")
    def r_closure(self, s: Substance):
        g = s.facts.get("causal_graph", {})
        ok = all(any(b == loop["path"][(i + 1) % len(loop["path"])] for b, _ in g.get(n, [])) for loop in s.facts.get("loops", []) for i, n in enumerate(loop["path"]))
        return (ok, f"{len(s.facts.get('loops', []))} loop(s); every edge of every loop exists in the causal graph")

    @reflex("Polarity")
    def r_pol(self, s: Substance):
        return (all("type" in l for l in s.facts.get("loops", [])), "Loop type follows from the parity of negative links")


class OptionsGeneration(NativeMethodology):
    id = "SF-21"

    @op("Mechanism identification")
    def mechanisms(self, s: Substance):
        if not self.undertaking(s):
            s.facts["mechanisms"] = []
            return
        mech = [(m.text, [m.id], True) for m in s.of("means", status=CONFIRMED)]
        if not mech:
            for o in [o for o in s.of("objective", status=CONFIRMED) if o.attrs.get("role") == "terminal"][:1]:
                head = re.split(r"\s+(?:into|for|to|so|in order|within|by)\s+", o.text, maxsplit=1)[0]
                mech.append((head, [o.id], True))
        for key, prof in self.domains(s)[:3]:
            for m in prof.get("means", [])[:3]:
                mech.append((m, [self.dbasis(key)], False))
        out = []
        for t, b, stated in mech:
            if T.lemmas(t) and not any(T.similarity(t, x[0]) >= 0.4 for x in out):
                out.append((t, b, stated))
        s.facts["mechanisms"] = out[:6]

    @op("Design-dimension identification")
    def dimensions(self, s: Substance):
        structures = [x for _, p in self.domains(s) for x in p.get("structures", [])][:3] or ["Independent effort", "Partnership"]
        s.facts["design_dimensions"] = {"mechanism": [m[0] for m in s.facts.get("mechanisms", [])], "structure": structures, "scale": ["Pilot", "Full launch"]}

    @op("Morphological construction")
    def construct(self, s: Substance):
        mechs = s.facts.get("mechanisms", [])
        dims = s.facts.get("design_dimensions", {})
        combos = []
        for i, (m, basis, stated) in enumerate(mechs):
            structs = dims["structure"] if stated else dims["structure"][:1]
            for st in structs:
                combos.append((m, st, "Pilot", basis, stated))
        stated = [c for c in combos if c[4]]
        if stated:
            m0, st0, _, b0, _ = stated[0]
            stated.append((m0, st0, "Full launch", b0, True))
        stated_first = stated + [c for c in combos if not c[4]]
        for m, st, sc, basis, stated in stated_first[:9]:
            text = f"{m} · {st} · {sc}"
            clash = [x for x in s.of("exclusion") if len(T.lemmas(x.text) & T.lemmas(m + " " + st)) >= 2]
            if clash:
                self.inferred(s, "excluded_option", f"{text} (conflicts with: {clash[0].text})", basis + [clash[0].id])
                continue
            self.inferred(s, "option", text, basis, mechanism=m, structure=st, scale=sc, stated_means=stated)

    @reflex("Generative breadth")
    def r_breadth(self, s: Substance):
        n = len(self.mine(s, "option"))
        return (n >= 3, f"{n} alternative(s) generated across mechanism, structure and scale")

    @reflex("Equivalence")
    def r_equiv(self, s: Substance):
        texts = [o.text.lower() for o in self.mine(s, "option")]
        return (len(texts) == len(set(texts)), "No two options are identical")


class DecisionCriteria(NativeMethodology):
    id = "SF-22"

    @op("Criterion identification")
    def criteria(self, s: Substance):
        for g in terminal_goals(s):
            self.inferred(s, "criterion", f"Advances: {g.text}", [g.id], direction="maximize", mandatory=False, key="goal")
        for cid in s.facts.get("hard_constraints", []):
            c = s.get(cid)
            self.inferred(s, "criterion", f"Satisfies: {c.text}", [c.id], direction="pass/fail", mandatory=True, key="constraint")
        for e in s.of("ethical_requirement"):
            self.inferred(s, "criterion", f"Ethically acceptable: {e.text}", [e.id], direction="pass/fail", mandatory=True, key="ethics")
        if s.of("means", status=CONFIRMED):
            self.inferred(s, "criterion", "Fidelity to the means the originator stated", [m.id for m in s.of("means", status=CONFIRMED)], direction="maximize", mandatory=False, key="fidelity")
        self.inferred(s, "criterion", "Resource demand", ["rule:standard-criteria"], direction="minimize", mandatory=False, key="cost")
        self.inferred(s, "criterion", "Risk exposure", [r.id for r in s.of("risk")][:3] or ["rule:standard-criteria"], direction="minimize", mandatory=False, key="risk")
        if s.of("preference"):
            self.inferred(s, "criterion", "Fit with stated preferences", [p.id for p in s.of("preference")], direction="maximize", mandatory=False, key="preference")

    @op("Weight examination")
    def weights(self, s: Substance):
        self.unresolved(s, "weighting", "Relative weights of the compensatory criteria are not established", [c.id for c in self.mine(s, "criterion") if not c.attrs["mandatory"]])

    @op("Threshold examination")
    def thresholds(self, s: Substance):
        for c in [c for c in self.mine(s, "criterion") if c.attrs["direction"] in ("maximize", "minimize")]:
            self.unresolved(s, "threshold", f"Minimum acceptable level for: {c.text}", [c.id])

    @reflex("Threshold")
    def r_thresh(self, s: Substance):
        return (True, f"{len(self.mine(s, 'threshold'))} threshold(s) preserved as unestablished")

    @reflex("Normative")
    def r_norm(self, s: Substance):
        eth = [c for c in self.mine(s, "criterion") if c.attrs["key"] == "ethics"]
        return (all(c.attrs["mandatory"] for c in eth), "Ethical criteria are mandatory and cannot be traded off")


class EvaluationFramework(NativeMethodology):
    id = "SF-23"

    def score(self, opt: Element, crit: Element):
        k = crit.attrs["key"]
        if k == "fidelity":
            return 2 if opt.attrs.get("stated_means") else 1
        if k == "goal":
            return None  # no option's effect on the goal can be observed before action
        if k == "cost":
            return 2 if opt.attrs.get("scale") == "Pilot" else 1
        if k == "risk":
            return 2 if opt.attrs.get("scale") == "Pilot" else 1
        return None  # preference fit and mandatory criteria cannot be verified before action

    @op("Question derivation")
    def questions(self, s: Substance):
        for c in s.of("criterion"):
            self.inferred(s, "evaluation_question", f"To what extent does each option meet: {c.text}?", [c.id])

    @op("Evidence identification")
    def matrix(self, s: Substance):
        opts, crits = s.of("option"), s.of("criterion")
        m = {}
        for o in opts:
            row = {}
            for c in crits:
                row[c.id] = self.score(o, c)
            m[o.id] = row
            known = sum(v is not None for v in row.values())
            self.inferred(s, "evaluation", f"{o.text}: {known} of {len(crits)} criteria determinable before action", [o.id], determinable=known)
        s.facts["evaluation"] = m

    @op("Evidence-gap examination")
    def gaps(self, s: Substance):
        m = s.facts.get("evaluation", {})
        for c in s.of("criterion"):
            if all(m[o].get(c.id) is None for o in m):
                self.unresolved(s, "evaluation_gap", f"No option can yet be judged on: {c.text}", [c.id])

    @reflex("Evidence")
    def r_ev(self, s: Substance):
        return (True, "Scores are rule-derived orderings (fidelity to the stated means; pilot below full launch on cost and risk), not observed results")

    @reflex("Sufficiency")
    def r_suff(self, s: Substance):
        gaps = len(self.mine(s, "evaluation_gap"))
        return (gaps < len(s.of("criterion")), f"{gaps} of {len(s.of('criterion'))} criteria cannot yet discriminate between options")


class ResourceMapping(NativeMethodology):
    id = "SF-24"

    @op("Resource identification")
    def identify(self, s: Substance):
        reqs = [(r, cat, self.dbasis(key)) for key, prof in self.domains(s) for r, cat in prof.get("resources", [])]
        reqs += [(r, cat, "domain:generic") for r, cat in (K.GENERIC["resources"] if self.undertaking(s) else [])]
        seen = set()
        for r, cat, b in reqs:
            k = frozenset(T.lemmas(r))
            if k in seen:
                continue
            seen.add(k)
            self.inferred(s, "resource_requirement", r, [b], category=cat)

    @op("Availability examination")
    def availability(self, s: Substance):
        assets = s.of("asset")
        for r in self.mine(s, "resource_requirement"):
            match = next((a for a in assets if T.similarity(a.text, r.text) > 0.15 or T.lemmas(a.text) & T.lemmas(r.text)), None)
            if match:
                self.add(s, "resource_available", f"{r.text} ← {match.text}", CONFIRMED, list(match.basis) + [r.id])
            else:
                g = self.unresolved(s, "resource_gap", f"Availability of {r.text.lower()}", [r.id], category=r.attrs["category"])
                s.link(r, "unmet_by", g, self.id)

    @reflex("Availability")
    def r_avail(self, s: Substance):
        a, g = len(self.mine(s, "resource_available")), len(self.mine(s, "resource_gap"))
        return (a > 0, f"{a} required resource(s) shown available; {g} unestablished")


class OptimizationAnalysis(NativeMethodology):
    id = "SF-25"

    @op("Objective formalization")
    def objective(self, s: Substance):
        g = terminal_goals(s)
        if g:
            self.inferred(s, "objective_function", f"Maximize progress on: {g[0].text}, subject to every mandatory criterion", [g[0].id])

    @op("Candidate examination")
    def dominance(self, s: Substance):
        m = s.facts.get("evaluation", {})
        crits = {c.id: c for c in s.of("criterion") if not c.attrs["mandatory"]}
        opts = list(m)

        def dominates(a, b):
            better = False
            for cid in crits:
                x, y = m[a].get(cid), m[b].get(cid)
                if x is None or y is None:
                    continue
                if x < y:
                    return False
                if x > y:
                    better = True
            return better
        front = [o for o in opts if not any(dominates(p, o) for p in opts if p != o)]
        dominated = [o for o in opts if o not in front]
        s.facts["pareto_front"] = front
        if front:
            self.inferred(s, "pareto_front", "Not dominated on the determinable criteria: " + "; ".join(s.get(o).text for o in front), front)
        for o in dominated:
            self.inferred(s, "dominated_option", s.get(o).text, [o])

    @op("Bound examination")
    def limits(self, s: Substance):
        missing = ["criterion weights"] + (["resource quantities"] if s.of("resource_gap") else []) + (["targets"] if s.of("target", status=UNRESOLVED) else [])
        self.unresolved(s, "optimization_limit", "A single optimum cannot be computed without: " + ", ".join(missing), [w.id for w in s.of("weighting")])

    @reflex("Feasibility")
    def r_feas(self, s: Substance):
        return (True, "Dominated options are deprioritized, not declared infeasible")


class SynthesisPlanning(NativeMethodology):
    id = "SF-26"

    @op("Constituent identification")
    def constituents(self, s: Substance):
        front = s.facts.get("pareto_front", [])
        stated = [o for o in front if s.get(o).attrs.get("stated_means")]
        lead = (stated or front or [None])[0]
        if lead:
            el = self.inferred(s, "architecture", f"Lead arrangement: {s.get(lead).text}", [lead])
            s.facts["lead_option"] = lead
        groups = defaultdict(list)
        for n in s.of("need"):
            key = next((b.split(":", 1)[1] for b in n.basis if b.startswith("domain:")), None) or "stakeholder"
            groups[key].append(n)
        for key, needs in groups.items():
            label = K.PROFILES[key]["label"] if key in K.PROFILES else ("Core management" if key == "generic" else "Beneficiary access")
            comp = self.inferred(s, "component", f"{label}: " + "; ".join(n.text for n in needs[:5]), [n.id for n in needs])
            for n in needs:
                s.link(comp, "covers", n, self.id)

    @op("Coverage examination")
    def coverage(self, s: Substance):
        needs = s.of("need")
        covered = {l.dst for l in s.links if l.rel == "covers"}
        unc = [n for n in needs if n.id not in covered]
        s.facts["need_coverage"] = round(1 - len(unc) / len(needs), 3) if needs else 0
        for n in unc:
            self.unresolved(s, "coverage_gap", f"No component covers: {n.text}", [n.id])

    @reflex("Coverage")
    def r_cov(self, s: Substance):
        return (s.facts.get("need_coverage", 0) == 1, f"{int(s.facts.get('need_coverage', 0) * 100)}% of identified needs are covered by a component")


class InnovationOpportunities(NativeMethodology):
    id = "SF-27"

    @op("Analogical examination")
    def analogies(self, s: Substance):
        for key, prof in self.domains(s):
            for name, desc in prof.get("innovations", []):
                self.inferred(s, "innovation_hypothesis", f"{name}: {desc}", [self.dbasis(key)], source_domain=key)

    @op("Combinatorial examination")
    def combine(self, s: Substance):
        doms = self.domains(s)
        for (a, pa), (b, pb) in itertools.combinations(doms[:3], 2):
            if pa.get("means") and pb.get("means"):
                self.inferred(s, "innovation_hypothesis", f"Combine “{pa['means'][0].lower()}” with “{pb['means'][-1].lower()}”", [self.dbasis(a), self.dbasis(b)], source_domain="combination")

    @reflex("Analogical")
    def r_analog(self, s: Substance):
        return (all(h.status == INFERRED for h in self.mine(s, "innovation_hypothesis")), "Transfers from other fields are hypotheses to test, not claims")


class SequencingLogic(NativeMethodology):
    id = "SF-28"

    @op("Activity identification")
    def activities(self, s: Substance):
        acts, deps = {}, {}
        for key, prof in ([("generic", K.GENERIC)] if self.undertaking(s) else []) + self.domains(s):
            for name, pre in prof.get("activities", []):
                if name not in acts:
                    acts[name] = self.dbasis(key)
                    deps[name] = list(pre)
        roots = [a for a in acts if not deps[a] and a != "Confirm scope and success measures"]
        for a in roots:
            deps[a] = ["Confirm scope and success measures"]
        domain_leaves = [a for a in acts if acts[a] != "domain:generic" and not any(a in deps[x] for x in acts)]
        if "Pilot" in deps:
            # Full launch, deployment or lease-up comes after the pilot has been evaluated, never before it.
            rollout = [a for a in domain_leaves if re.search(r"launch|deploy|lease up|maintain", a, re.I)]
            for a in rollout:
                deps[a] = [p for p in deps[a] if p in acts] + (["Evaluate results"] if "Evaluate results" in deps else [])
            deps["Pilot"] = sorted(set(deps["Pilot"] + [a for a in domain_leaves if a not in rollout]
                                       + [p for a in rollout for p in deps[a] if p != "Evaluate results"]))
        s.facts["activity_deps"] = deps
        for a, b in acts.items():
            self.inferred(s, "activity", a, [b])

    @op("Partial-order construction")
    def order(self, s: Substance):
        deps = s.facts.get("activity_deps", {})
        indeg = {a: len([p for p in ps if p in deps]) for a, ps in deps.items()}
        succ = defaultdict(list)
        for a, ps in deps.items():
            for p in ps:
                if p in deps:
                    succ[p].append(a)
        stage = {a: 0 for a in deps}
        ready = sorted(a for a, d in indeg.items() if d == 0)
        order = []
        while ready:
            a = ready.pop(0)
            order.append(a)
            for b in succ[a]:
                stage[b] = max(stage[b], stage[a] + 1)
                indeg[b] -= 1
                if indeg[b] == 0:
                    ready.append(b)
                    ready.sort()
        s.facts["sequence"] = order
        s.facts["sequence_cycle"] = [a for a in deps if a not in order]
        s.facts["stages"] = {a: stage[a] + 1 for a in order}
        acts = {e.text: e for e in self.mine(s, "activity")}
        for a in order:
            acts[a].attrs["stage"] = stage[a] + 1
            for p in deps[a]:
                if p in acts:
                    s.link(acts[p], "precedes", acts[a], self.id)

    @op("Cycle examination")
    def cycles(self, s: Substance):
        for a in s.facts.get("sequence_cycle", []):
            self.unresolved(s, "sequencing_conflict", f"{a} is caught in a circular dependency", [])

    @op("Forward examination")
    def critical(self, s: Substance):
        st = s.facts.get("stages", {})
        if st:
            n = max(st.values())
            for k in range(1, n + 1):
                names = [a for a in s.facts["sequence"] if st[a] == k]
                self.inferred(s, "stage_plan", f"Stage {k}: " + "; ".join(names), [e.id for e in self.mine(s, "activity") if e.text in names], stage=k)
            self.inferred(s, "sequence_summary", f"{len(st)} activities in {n} dependency stages; activities in the same stage can run in parallel",
                          [e.id for e in self.mine(s, "activity")][:1], stages=n)

    @reflex("Precedence")
    def r_prec(self, s: Substance):
        pos = {a: i for i, a in enumerate(s.facts.get("sequence", []))}
        ok = all(pos.get(p, -1) < pos[a] for a, ps in s.facts.get("activity_deps", {}).items() if a in pos for p in ps if p in pos)
        return (ok and not s.facts.get("sequence_cycle"), "Every prerequisite comes before the activity that needs it; the order has no cycles")


class PlaybookDevelopment(NativeMethodology):
    id = "SF-29"
    GATES = re.compile(r"validate|evaluate|pilot|test|secure", re.I)

    @op("Procedural articulation")
    def plays(self, s: Substance):
        deps = s.facts.get("activity_deps", {})
        cu = [s.get(i).text for i in s.facts.get("critical_uncertainties", [])]
        acts = {e.text: e for e in s.of("activity")}
        for i, a in enumerate(s.facts.get("sequence", []), 1):
            pre = [p for p in deps.get(a, []) if p in acts]
            text = f"Step {i} (stage {s.facts['stages'][a]}): {a}. Requires: {', '.join(pre) or 'nothing earlier'}."
            el = self.inferred(s, "play", text, [acts[a].id], step=i)
            if self.GATES.search(a):
                gate = f"Decision point after “{a}”: proceed only if the evidence answers: {cu[0] if cu else 'the critical uncertainties'}"
                d = self.inferred(s, "decision_point", gate, [el.id] + s.facts.get("critical_uncertainties", [])[:1])
                s.link(el, "gated_by", d, self.id)

    @op("Resource examination")
    def owners(self, s: Substance):
        if self.mine(s, "play"):
            self.unresolved(s, "play_owner", "Who carries out each step is not established", [p.id for p in self.mine(s, "play")][:1])

    @reflex("Sequence")
    def r_seq(self, s: Substance):
        steps = [p.attrs["step"] for p in self.mine(s, "play")]
        return (steps == sorted(steps), "Playbook steps follow the dependency order from SF-28")


class PremortemAnalysis(NativeMethodology):
    id = "SF-30"

    @op("Failure endpoint construction")
    def endpoints(self, s: Substance):
        for g in terminal_goals(s):
            self.inferred(s, "failure_scenario", f"Imagine it is later found that this was not achieved: {g.text}", [g.id], goal=g.id)

    @op("Explanation generation")
    def explain(self, s: Substance):
        for f in self.mine(s, "failure_scenario"):
            g = f.attrs["goal"]
            threats = [l.src for l in s.links if l.rel == "threatens" and l.dst == g]
            for r in threats[:6]:
                el = self.inferred(s, "failure_explanation", s.get(r).text, [r, f.id])
                s.link(el, "explains", f, self.id)

    @op("Common-cause examination")
    def common(self, s: Substance):
        by_risk = defaultdict(set)
        for l in s.links:
            if l.rel == "threatens":
                by_risk[l.src].add(l.dst)
        for r, goals in by_risk.items():
            if len(goals) > 1:
                self.inferred(s, "common_cause", f"One failure would defeat {len(goals)} goals at once: {s.get(r).text}", [r])

    @reflex("Explanatory plurality")
    def r_plural(self, s: Substance):
        counts = [len([l for l in s.links if l.rel == "explains" and l.dst == f.id]) for f in self.mine(s, "failure_scenario")]
        return (all(c >= 2 for c in counts), f"Explanations per imagined failure: {counts}")


LAYER = [ScenarioPlanning, RootCauseAnalysis, RiskAssessment, OpportunityIdentification, SWOTAnalysis, SystemDynamicsMapping,
         CausalLoopDiagrams, OptionsGeneration, DecisionCriteria, EvaluationFramework, ResourceMapping, OptimizationAnalysis,
         SynthesisPlanning, InnovationOpportunities, SequencingLogic, PlaybookDevelopment, PremortemAnalysis]
