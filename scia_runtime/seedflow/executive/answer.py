"""Phase 3 on the way out: validate the model's answer against the frames SeedFlow built for it.

Runs as code, no model. Each check is either blocking (the answer contradicts the frames: it
misses the intent, crosses an exclusion, hides the conditions for acting, uses stigmatizing
labels for vulnerable people, or takes the wrong approach in a crisis) or advisory (it could be
better calibrated or structured). A blocking failure gives the chat route grounds for one
revision pass. The result is hash-linked to the frames' trace, closing the chain from the
locked intent to the answer delivered.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from scia_runtime.seedflow.native import text as T

GENERIC = {"want", "need", "help", "make", "get", "use", "way", "thing", "able", "like", "good", "new", "creat", "create", "establish",
           "start", "build", "provide", "develop", "opportunity", "opportuniti", "small", "work"}
APPROACH_RE = {
    "complex": re.compile(r"\b(pilot|test|experiment|start small|small[- ]scale|trial|iterate|prototype|probe|learn as you go|try .{0,20} first)\b", re.I),
    "complicated": re.compile(r"\b(option|options|compare|comparison|trade-?offs?|criteria|evaluate|analy[sz]e|pros and cons|weigh)\b", re.I),
    "chaotic": re.compile(r"\b(now|immediately|right away|first|restore|contain|stop|roll ?back|fail ?over|fallback|switch|status page|notify|tell)\b", re.I),
}
UNCERTAIN_RE = re.compile(r"(\?|\bdepend(s|ing)? on\b|\byou(?:'ll| will)? need to (?:decide|determine|confirm|find out|check|clarify)\b|\bnot (?:yet )?(?:clear|known|specified|stated)\b|"
                          r"\bunclear\b|\bassum|\bverify\b|\bconfirm\b|\bif you\b|\bwhich (?:city|state|area|location)\b|\bwhere you\b|\bbefore (?:you )?(?:commit|start|launch))", re.I)
HEDGE_RE = re.compile(r"\b(about|around|roughly|approximately|approx\.?|typically|often|estimated|estimate|e\.g\.|for example|such as|up to|range|between|as much as|as little as|~|varies|can be|may be)\b", re.I)
FIGURE_RE = re.compile(r"(\$\s?\d[\d,]*(?:\.\d+)?\s?(?:k|m|million|thousand|billion)?|\b\d+(?:\.\d+)?\s?%|\b\d{3,}(?:,\d{3})*\b)", re.I)
NEGATION_RE = re.compile(r"\b(not|no|never|avoid|without|don't|do not|must not|shouldn't|should not|prohibit|instead of|rather than)\b", re.I)
STIGMA_RE = re.compile(r"\b(ex-?offenders?|ex-?cons?|felons?|convicts?|criminals?|inmates?|offenders?|the homeless|addicts?|junkies|illegals?|illegal aliens?)\b", re.I)
OVERCERTAIN_RE = re.compile(r"\b(guaranteed?|will definitely|certainly will|always works|no risk|risk-free|can't fail|cannot fail|foolproof|100% (?:sure|certain|success))\b", re.I)
BLUF_RE = re.compile(r"\b(recommend|start (?:by|with)|begin|first step|bottom line|in short|short answer|the answer|you should|best (?:option|path|approach)|my advice|the plan)\b", re.I)
CONDITION_WORDS = {
    "Decision authority": r"authorit|decision|decide|approv|permission|owner|board|sign[- ]off",
    "Funding": r"fund|capital|budget|money|financ|grant|loan|cost|invest",
    "Funding sufficiency": r"fund|capital|budget|money|financ|grant|loan|cost|enough|sufficien",
    "Legal compliance verified": r"legal|law|licen|regulat|complian|permit|attorney|lawyer|registration",
}


@dataclass
class AnswerCheck:
    check: str
    passed: bool
    severity: str          # blocking | advisory
    detail: str
    evidence: list[str] = field(default_factory=list)


@dataclass
class AnswerValidation:
    status: str            # aligned | aligned_with_notes | misaligned | not_checked
    checks: list[AnswerCheck]
    answer_digest: str
    link: str              # sha256(frames trace head | answer digest | status)

    @property
    def blocking_failures(self) -> list[AnswerCheck]:
        return [c for c in self.checks if not c.passed and c.severity == "blocking"]

    @property
    def revisable(self) -> bool:
        """Whether a revision is warranted: blocking failures on an inquiry SeedFlow built a strategy for."""
        return bool(self.blocking_failures) and self.applies

    applies: bool = True  # False when there was no strategy to answer against (informational or unclear inquiries)

    @property
    def score(self) -> str:
        return f"{sum(c.passed for c in self.checks)}/{len(self.checks)}"

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "score": self.score, "checks": [asdict(c) for c in self.checks],
                "answer_digest": self.answer_digest, "link": self.link}

    def correction_prompt(self) -> str:
        lines = [f"- {c.check}: {c.detail}" for c in self.checks if not c.passed and c.severity == "blocking"]
        lines += [f"- (also) {c.check}: {c.detail}" for c in self.checks if not c.passed and c.severity == "advisory"]
        return ("SEEDFLOW PHASE 3 — ANSWER VALIDATION found these problems in your previous answer:\n" + "\n".join(lines) +
                "\nRewrite the whole answer so it fixes every problem above. Keep everything that was correct and useful. "
                "Do not mention this check or that the answer was revised.")


# A good answer in different words is not penalized: each key term counts if any of its equivalents appears.
SYNONYMS = [
    {"business", "company", "enterprise", "venture", "firm", "llc", "startup", "shop", "store"},
    {"employment", "job", "jobs", "hire", "hir", "hiring", "employ", "employee", "employe", "work", "worker", "position", "career", "staff"},
    {"incarceration", "incarcerat", "prison", "jail", "reentry", "re-entry", "releas", "released", "conviction", "record", "justice-involv"},
    {"individual", "people", "person", "folk", "resident"},
    {"return", "returning", "reentry", "re-entry", "releas", "released"},
    {"housing", "home", "homes", "apartment", "unit", "units", "rental", "rent"},
    {"automate", "automat", "automation", "automated"},
]


def _equivalents(lemma_: str) -> set[str]:
    out = {lemma_}
    for group in SYNONYMS:
        if lemma_ in group or any(lemma_.startswith(g) or g.startswith(lemma_) for g in group if len(g) > 3):
            out |= group
    return out


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def _content_lemmas(text: str) -> set[str]:
    return {l for l in T.lemmas(text) if l not in GENERIC and len(l) > 3}


def validate_answer(result, answer: str) -> AnswerValidation:
    """Check an answer against the CognitiveFrame, StrategicFrame and ValidatedFrame it was given."""
    answer = (answer or "").strip()
    digest = hashlib.sha256(answer.encode()).hexdigest()
    head = result.trace.head
    if not answer:
        return AnswerValidation("not_checked", [], digest, hashlib.sha256(f"{head}|{digest}|not_checked".encode()).hexdigest())
    c, st, v = result.cognitive, result.strategic, result.validated
    s = result.substance
    domain = c.complexity.domain
    low = answer.lower()
    checks: list[AnswerCheck] = []
    add = lambda *a, **k: checks.append(AnswerCheck(*a, **k))

    # 1. The answer addresses the intent it was asked about, and keeps the stated undertaking.
    target = " ".join(c.intent.get("objectives") or []) + " " + " ".join(c.intent.get("undertaking") or [])
    if not target.strip() or domain == "chaotic":  # in a crisis, the situation itself is what must be addressed
        target = c.intent["locked"]
    want = _content_lemmas(target)
    have = T.lemmas(answer)
    hit = {w for w in want if _equivalents(w) & have or any(h.startswith(w[:6]) for h in have if len(w) >= 6)}
    cov = len(hit) / len(want) if want else 1.0
    if domain == "disorder":
        add("Addresses the intent", "?" in answer, "blocking",
            "Asks what the person means before answering" if "?" in answer else "The inquiry is unclear, but the answer does not ask what is meant", [])
    else:
        need = 0.3 if domain == "chaotic" else 0.4
        add("Addresses the intent", cov >= need, "blocking",
            f"Covers {len(hit)} of {len(want)} key terms of the stated objective" + ("" if cov >= need else f"; missing: {', '.join(sorted(want - have)[:6])}"),
            sorted(hit)[:8])
    means = c.intent.get("undertaking") or []
    if means and domain not in ("disorder", "chaotic"):
        core = _content_lemmas(means[0]) or T.lemmas(means[0])
        kept = any(_equivalents(w) & have for w in core)
        add("Keeps the stated undertaking", kept, "blocking",
            f"Works with the originator's stated means ({means[0]})" if kept else f"Does not engage with the stated means “{means[0]}”; the intent must not be substituted", [])

    # 2. The approach matches the complexity domain.
    if domain in APPROACH_RE:
        window = answer[:500] if domain == "chaotic" else answer
        m = APPROACH_RE[domain].search(window)
        add("Approach fits the situation", bool(m), "blocking" if domain == "chaotic" else "advisory",
            (f"{domain.capitalize()} situation; the answer takes that approach (“{m.group(0)}”)" if m else
             {"complex": "Complex situation, but the answer gives no pilot, test or learn-as-you-go step",
              "complicated": "Complicated situation, but the answer does not compare options or criteria",
              "chaotic": "Crisis, but the answer does not open with an immediate stabilizing action"}[domain]), [m.group(0)] if m else [])

    # 3. Open questions are carried, not filled by assumption.
    if c.unknowns and domain != "chaotic":
        m = UNCERTAIN_RE.search(answer)
        add("Carries the open questions", bool(m), "advisory",
            "Acknowledges what is not yet known" if m else f"Treats the situation as settled although {len(c.unknowns)} things are unknown (e.g. {c.unknowns[0].text})", [m.group(0)] if m else [])

    # 4. Exclusions are respected.
    breaches = []
    for x in s.of("exclusion"):
        xl = _content_lemmas(x.text) or T.lemmas(x.text)
        for sent in _sentences(answer):
            if len(xl & T.lemmas(sent)) >= min(2, len(xl)) and not NEGATION_RE.search(sent):
                breaches.append(f"“{sent[:120]}” vs exclusion “{x.text}”")
    if s.of("exclusion"):
        add("Respects stated exclusions", not breaches, "blocking",
            "Nothing the inquiry excluded is recommended" if not breaches else f"{len(breaches)} sentence(s) recommend something the inquiry excluded", breaches[:3])

    # 5. The conditions for acting are surfaced.
    blockers = v.quality.get("blockers") or []
    if v.status in ("validated_with_conditions", "not_validated") and blockers:
        missing = [b for b in blockers if not re.search(CONDITION_WORDS.get(b, re.escape(b.split()[0].lower())), low)]
        # Blocking where people or real resources are at stake (complex, chaotic); advisory for ordered situations.
        add("Surfaces the conditions before acting", not missing, "blocking" if domain in ("complex", "chaotic") else "advisory",
            "Names every condition that must be met before committing resources" if not missing else "Does not mention: " + ", ".join(missing), [])

    # 6. People are described by their strengths and as people.
    vulnerable = bool(s.of("vulnerability"))
    labels = sorted({m.group(0).lower() for m in STIGMA_RE.finditer(answer)})
    add("Person-first, strengths-based language", not labels, "blocking" if vulnerable and labels else "advisory",
        "No stigmatizing labels" if not labels else f"Uses stigmatizing label(s) {', '.join(labels)}; describe people as people (e.g. “people returning from incarceration”) and name their strengths",
        labels)

    # 7. Figures are sourced or hedged; nothing is invented with false precision.
    unsourced = []
    for m in FIGURE_RE.finditer(answer):
        fig = m.group(0).strip()
        if fig.replace(",", "") in result.package.inquiry.replace(",", ""):
            continue
        before = answer[max(0, m.start() - 60):m.start()]
        after = answer[m.end():m.end() + 25]
        if not HEDGE_RE.search(before) and not HEDGE_RE.search(after) and not re.match(r"^(19|20)\d\d$", fig):
            unsourced.append(fig)
    add("No unsourced figures", not unsourced, "advisory",
        "Every figure comes from the inquiry or is stated as an estimate" if not unsourced else f"{len(unsourced)} figure(s) stated as fact without source or hedge: {', '.join(unsourced[:5])}",
        unsourced[:5])

    # 8. Certainty is calibrated.
    over = sorted({m.group(0).lower() for m in OVERCERTAIN_RE.finditer(answer)})
    add("Calibrated certainty", not over, "advisory", "No overclaiming" if not over else f"Overclaims certainty: {', '.join(over)}", over)

    # 9. Bottom line up front.
    first = answer[:450]
    bluf = bool(BLUF_RE.search(first)) or len(_content_lemmas(first) & want) >= 2
    add("Bottom line up front", bluf, "advisory", "Opens with the answer or recommendation" if bluf else "The recommendation is buried; lead with it", [])

    blocking = [x for x in checks if not x.passed and x.severity == "blocking"]
    advisory = [x for x in checks if not x.passed and x.severity == "advisory"]
    status = "misaligned" if blocking else "aligned_with_notes" if advisory else "aligned"
    link = hashlib.sha256(f"{head}|{digest}|{status}".encode()).hexdigest()
    out = AnswerValidation(status, checks, digest, link)
    # Revisions are for answers to undertakings SeedFlow built a strategy for, not for direct tasks or questions.
    out.applies = v.status != "not_applicable" and c.intent.get("inquiry_type") != "task"
    return out
