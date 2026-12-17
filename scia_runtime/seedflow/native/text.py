"""Dependency-free language analysis for the native methodologies.

Every extractor returns character spans into the original inquiry, so anything marked
confirmed can be traced to the exact words it came from.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

STOP = set("""a an the and or but if then else of to in on at by for with from into onto over under about as is are was
were be been being am do does did doing have has had having i me my we our us you your they them their it its this that
these those there here who whom whose which what when where why how so such than too very can could should would will
shall may might must not no nor only own same just also more most other some any each few all both up down out off
again further once because while until whether although though also via per within without across around through
during before after above below between against among upon toward towards s t ll re ve d m""".split())

VAGUE = {
    "affordable": "the affordability standard and for whom", "sustainable": "what must be sustained and for how long",
    "scalable": "the intended scale", "quality": "the quality standard", "better": "the baseline it improves on",
    "effective": "the effectiveness measure", "efficient": "the efficiency measure", "successful": "the success condition",
    "success": "the success condition", "impact": "the impact measure", "support": "the kind and extent of support",
    "opportunities": "the number and kind of opportunities", "opportunity": "the kind of opportunity",
    "community": "which community", "communities": "which communities", "some": "the quantity", "many": "the quantity",
    "several": "the quantity", "few": "the quantity", "soon": "the timeframe", "quickly": "the timeframe",
    "large": "the size", "small": "the size", "significant": "the threshold of significance", "fair": "the fairness standard",
    "safe": "the safety standard", "meaningful": "what counts as meaningful", "reasonable": "the reasonableness standard",
    "appropriate": "the standard of appropriateness", "innovative": "the baseline for novelty", "best": "the comparison set",
    "help": "the form of help", "improve": "the baseline and measure of improvement", "reduce": "the baseline and target",
    "increase": "the baseline and target", "good": "the standard", "low-cost": "the cost ceiling", "cheap": "the cost ceiling",
    "fast": "the time standard", "secure": "the security standard", "robust": "the robustness standard", "local": "the locality",
}

POPULATION_HEADS = ("people", "individuals", "persons", "families", "youth", "students", "residents", "communities",
                    "community", "veterans", "women", "men", "children", "kids", "seniors", "elders", "workers",
                    "employees", "customers", "clients", "patients", "members", "citizens", "neighbors", "tenants",
                    "owners", "entrepreneurs", "artists", "farmers", "learners", "users", "parents", "survivors",
                    "immigrants", "refugees", "adults", "teens", "girls", "boys", "households")

VERB_SUFFIX = ("ate", "ize", "ise", "ify", "en")
COMMON_VERBS = set("""establish create build start launch open develop design make run grow scale provide offer deliver
help support train teach hire employ house fund finance raise secure acquire buy purchase rent lease rehabilitate renovate
reduce increase improve expand reach serve connect organize plan write draft prepare analyze research study assess evaluate
measure track test pilot implement deploy integrate automate manage operate coordinate partner negotiate apply file register
incorporate form lead mentor recruit place sell market promote publish produce manufacture grow cultivate restore protect
prevent stop end eliminate address solve fix transform convert move migrate document map identify understand find choose
decide compare learn get become set give take keep turn bring put send share host organize mobilize advocate educate
displace evict exclude harm use hold own need want""".split())

LEAD_RE = re.compile(
    r"\b(?:(?:i|we)\s*(?:'d|would)?\s*(?:really\s+)?(?:want|wants|need|needs|would like|like|plan|plans|hope|intend|aim|"
    r"am trying|are trying|am looking|are looking|am going|are going|wish)\s+(?:to\s+)?|help\s+(?:me|us)\s+(?:to\s+)?|"
    r"how\s+(?:do|can|should|could|would)\s+(?:i|we)\s+|i'm\s+trying\s+to\s+|we're\s+trying\s+to\s+|"
    r"(?:my|our)\s+(?:goal|aim|objective|plan|mission)\s+is\s+to\s+)", re.I)
PURPOSE_RE = re.compile(r"\b(?:so that|so|in order to|with the goal of|aiming to|in hopes of|because|since|to help)\s+([^.;!?]+)", re.I)
CLAUSE_END = r"(?=,?\s+(?:but|and|or)\s+(?:i|we|they|it|you|our|my)\b|,\s*but\b|[.;!?]|$)"
REQUIRE_RE = re.compile(r"\b(?:must|needs? to|has to|have to|required to|is required|are required|shall|should|it is essential)\b(.*?)" + CLAUSE_END, re.I)
EXCLUDE_RE = re.compile(r"\b(?:without|must not|mustn't|should not|shouldn't|cannot|can't|do not want to|do not want|don't want to|don't want|never|avoid|avoiding|no)\s+(.*?)(?=,|\s+(?:but|and)\s+(?:i|we|they)\b|[.;!?]|$)", re.I)
PREFER_RE = re.compile(r"\b(?:prefer(?:ably)?|ideally|rather than|would rather|if possible|preferably)\s*(.*?)" + CLAUSE_END, re.I)
MEANS_RE = re.compile(r"\b(?:by|through|via|using)\s+([^.;!?,]+)", re.I)
REL_RE = re.compile(r"^(?P<head>.+?)\s+(?:that|which|who)\s+(?P<verb>[a-z]+s?)\s+(?P<rest>.+)$", re.I)
HAVE_RE = re.compile(r"\b(?:i|we)\s+(?:already\s+)?(?:have|own|run|operate|manage|hold|control|lead)\s+((?:[^.;!?,]|[.,](?=\d))+)", re.I)
LOC_RE = re.compile(r"\b(?:in|at|across|throughout|near|around)\s+((?:the\s+)?[A-Z][\w'-]+(?:(?:\s|,\s?)(?:[A-Z][\w'-]+|of|the))*)")
NUM_RE = re.compile(r"(?:\$\s?\d[\d,]*(?:\.\d+)?\s?(?:k|m|million|thousand|billion)?|\b\d[\d,]*(?:\.\d+)?\s?(?:%|percent|k\b|million|thousand|billion)?(?:\s+(?:[a-z]+(?:\s+[a-z]+)?))?)", re.I)
TIME_RE = re.compile(r"\b(?:by|before|within|in|over|for|starting|until|next)\s+(?:the\s+)?(?:next\s+)?(?:\d+\s+)?(?:days?|weeks?|months?|years?|quarters?|q[1-4]|january|february|march|april|may|june|july|august|september|october|november|december|spring|summer|fall|autumn|winter|20\d\d)\b(?:\s+20\d\d)?", re.I)
COND_RE = re.compile(r"\b(?:if|when|unless|once|provided that|as long as)\s+([^.;!?,]+)", re.I)
HEDGE_RE = re.compile(r"\b(?:maybe|perhaps|might|possibly|probably|i think|i guess|not sure|somehow|kind of|sort of)\b", re.I)


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    text: str

    @property
    def basis(self) -> str:
        return f"span:{self.start}-{self.end}"


def clean(s: str) -> str:
    return " ".join(s.strip(" ,;:-").split())


def span_of(text: str, m: re.Match, group: int = 0) -> Span:
    a, b = m.span(group)
    raw = text[a:b]
    lead = len(raw) - len(raw.lstrip(" ,;:-"))
    trail = len(raw.rstrip(" ,;:-"))
    return Span(a + lead, a + trail, clean(raw))


def find(text: str, needle: str) -> Span | None:
    i = text.lower().find(needle.lower())
    return Span(i, i + len(needle), text[i:i + len(needle)]) if i >= 0 else None


def sentences(text: str) -> list[Span]:
    out, start = [], 0
    for m in re.finditer(r"[.!?]+(?:\s+|$)|\n+", text):
        seg = text[start:m.start()].strip()
        if seg:
            a = text.index(seg, start)
            out.append(Span(a, a + len(seg), seg))
        start = m.end()
    tail = text[start:].strip()
    if tail:
        a = text.index(tail, start)
        out.append(Span(a, a + len(tail), tail))
    return out


def words(s: str) -> list[str]:
    return re.findall(r"[a-z][a-z'-]*", s.lower())


def lemma(w: str) -> str:
    w = w.lower().strip("'-")
    for suf, rep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if len(w) > len(suf) + 3 and w.endswith(suf) and not w.endswith("ss"):
            return w[: -len(suf)] + rep
    return w


def lemmas(s: str) -> set[str]:
    return {lemma(w) for w in words(s) if w not in STOP and len(w) > 2}


def similarity(a: str, b: str) -> float:
    x, y = lemmas(a), lemmas(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def verb_forms(w: str) -> set[str]:
    w = w.lower()
    out = {w, lemma(w)}
    if w.endswith("ies"):
        out.add(w[:-3] + "y")
    if w.endswith("es"):
        out |= {w[:-2], w[:-1]}
    if w.endswith("s"):
        out.add(w[:-1])
    if w.endswith("ed"):
        out |= {w[:-2], w[:-1]}
    if w.endswith("ing"):
        out |= {w[:-3], w[:-3] + "e"}
    return out


def is_verb(w: str) -> bool:
    forms = verb_forms(w)
    return bool(forms & COMMON_VERBS) or any(len(f) > 5 and f.endswith(VERB_SUFFIX) for f in forms)


def split_coordinated(span: Span) -> list[Span]:
    """Split "build X and train Y" into two verb phrases; keep "X and Y" noun pairs together."""
    parts, cur = [], span.start
    for m in re.finditer(r",?\s+and\s+|,\s+", span.text):
        after = span.text[m.end():].split(" ", 1)[0]
        if is_verb(after):
            seg = span.text[cur - span.start:m.start()]
            parts.append(Span(cur, cur + len(seg), clean(seg)))
            cur = span.start + m.end()
    seg = span.text[cur - span.start:]
    parts.append(Span(cur, cur + len(seg), clean(seg)))
    return [p for p in parts if p.text]


def head_noun_phrase(s: str) -> str:
    s = re.split(r"\s+(?:that|which|who|for|to|by|with|so)\s+", s, maxsplit=1)[0]
    ws = s.split()
    if ws and is_verb(ws[0]):
        ws = ws[1:]
    if ws and ws[0].lower() in ("a", "an", "the", "my", "our", "some", "new"):
        ws = ws[1:]
    return clean(" ".join(ws[:6]))


def population_spans(text: str) -> list[Span]:
    pat = re.compile(r"\b(?:(?:[a-z-]+\s){0,4})(?:" + "|".join(POPULATION_HEADS) + r")\b(?:\s+(?:who|returning|from|with|in|experiencing|living|leaving|re-entering|reentering|exiting|impacted|affected|facing)\b[^.;!?,]*)?", re.I)
    out = []
    for m in pat.finditer(text):
        sp = span_of(text, m)
        ws = sp.text.split()
        heads = [i for i, w in enumerate(ws) if w.lower() in POPULATION_HEADS]
        hi = heads[0] if heads else len(ws)
        cut = max([i + 1 for i, w in enumerate(ws[:hi]) if w.lower() in STOP or is_verb(w)] + [0])
        ws = ws[cut:]
        if ws:
            t = " ".join(ws)
            a = text.find(t, sp.start)
            out.append(Span(a, a + len(t), t))
    return out


def vague_terms(text: str) -> list[tuple[Span, str]]:
    out = []
    for w, needs in VAGUE.items():
        for m in re.finditer(rf"\b{re.escape(w)}\b", text, re.I):
            out.append((Span(m.start(), m.end(), text[m.start():m.end()]), needs))
    return sorted(out, key=lambda x: x[0].start)


def quantities(text: str) -> list[Span]:
    return [span_of(text, m) for m in NUM_RE.finditer(text) if re.search(r"\d", m.group(0))]


def time_expressions(text: str) -> list[Span]:
    return [span_of(text, m) for m in TIME_RE.finditer(text)]


def locations(text: str) -> list[Span]:
    out = []
    for m in LOC_RE.finditer(text):
        sp = span_of(text, m, 1)
        if sp.text.split()[0].lower() not in ("i", "my", "our", "the") or len(sp.text.split()) > 1:
            out.append(sp)
    return out
