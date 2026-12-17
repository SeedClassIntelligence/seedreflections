"""SeedFlow: make what was clarified in a conversation survive into the work.

The input is a Seed Packet: the conversation in which a request was made, questions were asked,
and the person clarified. SeedFlow does not answer. It turns that conversation into one clarified
intent that the receiving AI (SeedLink downstream) can act on, and checks that nothing the person
clarified was lost or distorted.

    Phase 1  Understand the packet   every item and its status (today, requested, discuss, deferred,
                                     excluded), every constraint, the questions still open, and anything
                                     the assistant suggested that the person never confirmed.
    Phase 2  Consolidate the intent  one statement: the original request and every later answer, with
                                     later answers overriding earlier ones and nothing added.
    Phase 3  Check against the       statuses trace to the person's own words; suggestions did not become
             conversation            requirements; conflicts that would change the work are flagged.
             (and on the way out)    check_output() verifies the finished work honored the packet.

Every item, status and constraint carries the turn and the exact quote it came from.
Standard library only; no model.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

# Which of the 43 SF methodologies each phase carries (the ones whose removal could make the
# receiving AI miss or distort what the person clarified).
COVERS = {
    "phase1": {"SF-01": "Deep Intent Mapping: what was asked", "SF-05": "Data Requirements: which questions are still open",
               "SF-06": "Boundary Definition: what is excluded", "SF-07": "Constraint Identification: what must hold throughout",
               "SF-08": "Assumption Mapping: what the person confirmed versus what the assistant assumed",
               "SF-09": "Goal Definition: what counts as done now", "SF-10": "Priority Setting: today, discuss, later, excluded",
               "SF-12": "Normalization: 'A', 'the first one' and 'it' resolved to the same item"},
    "phase2": {"SF-26": "Synthesis Planning: one coherent statement", "SF-28": "Sequencing Logic: an order the person stated",
               "SF-33": "Redundancy Analysis: the same request made twice is one request"},
    "phase3": {"SF-34": "Bias Scan: the assistant's suggestions did not become the person's intent",
               "SF-35": "Protocol Definition: must, must not, may", "SF-36": "Traceability Setup: every item cites its turn",
               "SF-37": "Readiness Scoring: anything unresolved that would change the work",
               "SF-38": "Conflict Resolution: later answers override; real contradictions are flagged",
               "SF-39": "Stakeholder Review: what the person confirmed", "SF-40": "Auditability Framework: a verifiable trace"},
}

STOP = set("""a an the and or but if of to in on at by for with from into as is are was were be been it its this that these
those i me my we our you your they them their he she his her do does did done have has had will would can could should
shall may might must not no so just also too very really please ok okay yes yeah sure all any some each one ones thing things
want need like lets let's let us go get make about up out then than there here what which who when where how why""".split())

LEAD_RE = re.compile(r"^(?:.*?\b(?:i|we)\s+(?:'d\s+|would\s+)?(?:want|need|would like|like|'d like)\s+(?:you\s+)?(?:to\s+)?|"
                     r".*?\b(?:can|could|would|will)\s+you\s+(?:please\s+)?|\s*please\s+|.*?\bhelp\s+(?:me|us)\s+(?:to\s+)?)", re.I)
EXCLUDE_RE = re.compile(r"\b(leave\b.{0,40}\balone|don'?t\s+touch|do\s+not\s+touch|skip|drop|forget(?:\s+about)?|no\s+need\s+(?:for|to)|"
                        r"out\s+of\s+scope|exclude|ignore|don'?t\s+do|do\s+not\s+do|not\s+doing|scratch|remove\b.{0,20}\bfrom\s+the\s+list|"
                        r"leave\b.{0,30}\bas\s+(?:it\s+is|is)|don'?t\s+(?:change|worry\s+about)|not\s+needed)", re.I)
DEFER_RE = re.compile(r"\b(later|for\s+now|can\s+wait|until\s+next|hold\s+off|not\s+(?:yet|now|today|right\s+now)|next\s+(?:week|time|sprint|month)|another\s+time|park|"
                      r"wait\s+on|for\s+a\s+later|down\s+the\s+road|eventually)\b", re.I)
DISCUSS_RE = re.compile(r"\b(discuss|discussion|talk\s+(?:about|through)|an\s+option|option\s+(?:i|we)|explore|consider|thoughts\s+on|"
                        r"not\s+sure|maybe|brainstorm|look\s+into|weigh|pros\s+and\s+cons|walk\s+me\s+through|go\s+over|idea)\b", re.I)
TODAY_RE = re.compile(r"\b(today|now|right\s+away|first|asap|priority|this\s+(?:morning|afternoon|evening|session)|go\s+ahead|"
                      r"start\s+(?:with|on)|proceed|do\s+(?:it|them|those|that|both)|for\s+today|get\s+(?:it|them)\s+done)\b", re.I)
CONSTRAINT_RE = re.compile(r"\b(keep|preserve|maintain|retain|don'?t\s+(?:change|rename|modify|delete|remove|move|alter|break)|"
                           r"do\s+not\s+(?:change|rename|modify|delete|remove|move|alter|break)|never|always|must|make\s+sure|"
                           r"without\s+(?:changing|renaming|breaking|touching)|no\s+(?:renaming|changes\s+to)|under|no\s+more\s+than|"
                           r"at\s+most|max(?:imum)?|limit(?:ed)?\s+to|only\s+use|stick\s+to)\b", re.I)
PREFER_RE = re.compile(r"\b(prefer|preferably|ideally|if\s+possible|i'?d\s+rather)\b", re.I)
CORRECT_RE = re.compile(r"\b(actually|instead|i\s+meant|change\s+of\s+plan|scratch\s+that|on\s+second\s+thought|correction|wait,)\b", re.I)
SUGGEST_RE = re.compile(r"\b(i\s+(?:could|can|suggest|recommend|would\s+suggest)|we\s+could|how\s+about|should\s+i|want\s+me\s+to|"
                        r"i'?ll\s+also|consider\s+adding|it\s+might\s+(?:help|be\s+worth)|you\s+might\s+(?:also\s+)?want)\b", re.I)
AFFIRM_RE = re.compile(r"^\s*(yes|yeah|yep|sure|ok(?:ay)?|sounds\s+good|go\s+ahead|do\s+that|please\s+do|good\s+idea|let'?s\s+do\s+(?:it|that))\b", re.I)
ORDER_RE = re.compile(r"\b(first|then|after\s+that|before|finally|next)\b", re.I)
ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4, "sixth": 5, "1st": 0, "2nd": 1, "3rd": 2, "4th": 3}
STATUS_ORDER = ["today", "requested", "discuss", "deferred", "excluded"]
STATUS_LABEL = {"today": "Do today", "requested": "Do", "discuss": "Discuss only (do not act on it)",
                "deferred": "Later (not now)", "excluded": "Leave alone (do not change)"}

# On the way out
DONE_RE = re.compile(r"\b(i'?ve|i\s+have|done|completed|implemented|built|created|added|updated|changed|fixed|wrote|written|deployed|"
                     r"here\s+is|here's|i\s+will\s+now|i'?ll\s+now|going\s+ahead|finished|set\s+up|refactored|rewrote|migrated)\b", re.I)
CHANGE_RE = re.compile(r"\b(changed|modified|updated|edited|deleted|removed|refactored|rewrote|rewritten|renamed|touched|fixed|improved|"
                       r"cleaned|replaced|moved|reorganized|reformatted|migrated|adjusted)\b", re.I)
NEGATED_RE = re.compile(r"\b(not|n't|never|untouched|left\s+(?:\w+\s+)?alone|unchanged|as[- ]is|no\s+changes?|without\s+(?:changing|touching))\b", re.I)
DISCUSS_OUT_RE = re.compile(r"\b(discuss|option|could|would\s+you|should\s+we|pros|cons|consider|if\s+you\s+want|let\s+me\s+know|"
                            r"thoughts|trade-?offs?|we\s+can\s+talk|up\s+to\s+you|decide|proposal|propose)\b", re.I)


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9'_.-]*", s.lower())


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and re.search(r"(ss|x|z|ch|sh)es$", w):
        return w[:-2]
    for suf in ("ing", "ed", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf) and not w.endswith("ss"):
            return w[: -len(suf)]
    return w


def _lemmas(s: str) -> set[str]:
    return {_stem(w.strip("'.-")) for w in _words(s) if w not in STOP and len(w.strip("'.-")) > 1}


def _clean(s: str) -> str:
    return " ".join(s.strip(" ,;:.-\n\t").split())


@dataclass
class Turn:
    index: int
    role: str
    text: str


@dataclass
class Quote:
    turn: int
    text: str


@dataclass
class Item:
    id: str
    text: str
    origin: Quote
    status: str = "requested"
    status_quote: Quote | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    by_assistant: bool = False      # introduced by the assistant, not the person
    confirmed: bool = True


@dataclass
class Constraint:
    text: str
    quote: Quote
    protected: str
    forbidden: list[str]


@dataclass
class Question:
    text: str
    turn: int
    answered: bool
    answer: Quote | None = None


@dataclass
class Flag:
    severity: str                   # blocking | note
    kind: str
    detail: str
    turns: list[int]


@dataclass
class SeedPacket:
    turns: list[Turn]
    items: list[Item]
    constraints: list[Constraint]
    preferences: list[Quote]
    questions: list[Question]
    order: list[str]
    statement: str
    flags: list[Flag]
    readiness: str                  # ready | ready_with_notes | needs_clarification
    trace: list[dict[str, str]]

    def by_status(self, status: str) -> list[Item]:
        return [i for i in self.items if i.status == status and i.confirmed]

    @property
    def blocking(self) -> list[Flag]:
        return [f for f in self.flags if f.severity == "blocking"]

    def verify(self) -> bool:
        return self.trace == _trace(self)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["verified"] = self.verify()
        d["covers"] = COVERS
        return d

    def handoff(self) -> str:
        """The refined packet for the receiving AI."""
        L = []
        L.append("CLARIFIED INTENT (SeedFlow consolidated the whole conversation; act on this, not on any single message):")
        L.append(self.statement)
        L.append("")
        for st in STATUS_ORDER:
            for it in self.by_status(st):
                src = it.status_quote or it.origin
                L.append(f"- [{STATUS_LABEL[st]}] {it.text}  (turn {src.turn}: “{src.text}”)")
        for c in self.constraints:
            L.append(f"- [Must hold throughout] {c.text}  (turn {c.quote.turn}: “{c.quote.text}”)")
        for p in self.preferences:
            L.append(f"- [Preference, not a requirement] {p.text}  (turn {p.turn})")
        uncon = [i for i in self.items if not i.confirmed]
        for i in uncon:
            L.append(f"- [Suggested by the assistant, NOT confirmed — do not act on it] {i.text}  (turn {i.origin.turn})")
        if self.order:
            L.append("- [Order the person stated] " + " → ".join(self.order))
        open_q = [q for q in self.questions if not q.answered]
        for q in open_q:
            L.append(f"- [Still open — ask, do not assume] {q.text}")
        for f in self.flags:
            L.append(f"- [{'BLOCKING' if f.severity == 'blocking' else 'Note'}: {f.kind}] {f.detail}")
        L.append("")
        L.append(f"Readiness: {self.readiness.replace('_', ' ')}.")
        return "\n".join(L)


# ---------------------------------------------------------------------------------------------
# Phase 1 — understand the packet
# ---------------------------------------------------------------------------------------------
def _clauses(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?;])\s+|\n+|,\s*(?=(?:but|and\s+(?:i|we|please|leave|keep|don'?t|do\s+not|skip)|leave|keep|don'?t|skip)\b)"
                     r"|\s+and\s+(?=(?:leave|skip|keep|hold\s+off|don'?t|do\s+not|discuss|drop|ignore|forget|do\s+(?:the|it|that))\b)", text, flags=re.I)
    return [p.strip() for p in parts if p and p.strip()]


def _split_items(clause: str) -> list[str]:
    body = LEAD_RE.sub("", clause, count=1) if LEAD_RE.match(clause) else clause
    if ":" in body:  # "three things: a, b and c"
        body = body.split(":", 1)[1]
    body = re.split(r"\s+(?:so\s+that|because|in\s+order\s+to)\s+", body, maxsplit=1)[0]
    # Commas separate list items. A bare "and" separates items only when it starts a new action
    # ("fix X and add Y") or joins short labels ("A and B") — not inside one task ("SQL injection and hardening gaps").
    parts = []
    for seg in re.split(r",\s*(?:and\s+|or\s+)?", body):
        bits = re.split(r"\s+and\s+", seg)
        cur = bits[0]
        for b in bits[1:]:
            new_object = re.match(r"(?:the|a|an|my|our|your|their|its|this|that)\s", b, re.I) and len(b.split()) <= 5
            if b.split() and (_is_action(b) or new_object or (len(cur.split()) <= 2 and len(b.split()) <= 2)):
                parts.append(cur)
                # "update the logo and the footer": the second object inherits the verb
                cur = f"{cur.split()[0]} {b}" if new_object and not _is_action(b) and _is_action(cur) else b
            else:
                cur = f"{cur} and {b}"
        parts.append(cur)
    parts = [re.sub(r"^(?:a|an|the)\s+", "", _clean(p).rstrip("?!"), flags=re.I) for p in parts if _clean(p)]
    return parts if len(parts) >= 2 else ([_clean(body)] if _clean(body) else [])


def _extract_items(turns: list[Turn]) -> list[Item]:
    items: list[Item] = []
    for t in turns:
        if t.role != "user":
            continue
        bullets = [m.group(1) for m in re.finditer(r"^\s*(?:[-*•]|\d+[.)])\s+(.+)$", t.text, re.M)]
        if bullets:
            new = bullets
        elif not items:
            first = next((c for c in _clauses(t.text) if not CONSTRAINT_RE.search(c) or LEAD_RE.match(c)), t.text)
            new = _split_items(first)
        else:
            m = re.search(r"\b(?:also|and\s+also|additionally|plus|one\s+more\s+thing:?)\s+(?:please\s+)?(?:add\s+|do\s+|include\s+)?(.+?)(?:[.!?]|$)", t.text, re.I)
            new = _split_items(m.group(1)) if m and not EXCLUDE_RE.search(m.group(1)) else []
        for n in new:
            if any(_lemmas(n) and _lemmas(n) == _lemmas(i.text) for i in items):
                continue  # SF-33: the same request made twice is one request
            items.append(Item(f"I{len(items) + 1}", n, Quote(t.index, n)))
    return items


GENERIC_VERBS = {"add", "fix", "update", "make", "build", "create", "write", "do", "change", "set", "get", "use", "put", "run", "help",
                 "improve", "finish", "start", "new", "thing", "one"}


def _key(text: str) -> set[str]:
    return _lemmas(text) - GENERIC_VERBS


def _matches(item: Item, clause: str, others: Iterable[Item] = ()) -> bool:
    """SF-12: does the clause name this item? Short labels must appear verbatim; longer items must share at
    least half their distinctive words, and at least one word no other item shares (so 'page' alone does not
    tell 'the landing page' from 'the pricing page')."""
    if len(item.text) <= 3 or len(item.text.split()) == 1 and item.text[:1].isupper() and len(item.text) <= 12:
        return re.search(rf"(?<![\w-]){re.escape(item.text)}(?![\w-])", clause) is not None
    il = _key(item.text) or _lemmas(item.text)
    cl = _lemmas(clause)
    if not il:
        return False
    hit = {a for a in il for b in cl if a == b or (len(a) >= 5 and len(b) >= 5 and a[:5] == b[:5])}
    shared = set().union(*[(_key(o.text) or _lemmas(o.text)) for o in others if o is not item]) if others else set()
    unique = hit - shared
    return bool(unique) and len(hit) >= max(1, -(-len(il) // 2) if len(il) <= 3 else len(il) // 2)


def _same_request(a: str, b: str) -> bool:
    ka, kb = _key(a) or _lemmas(a), _key(b) or _lemmas(b)
    return bool(ka and kb) and len(ka & kb) / len(ka | kb) >= 0.5


def _resolve(items: list[Item], clause: str, recent: list[Item], assigned: set[str]) -> list[Item]:
    """SF-12: which items a clause refers to — by name, ordinal, 'both', 'all', 'the rest', or 'it'."""
    low = clause.lower()
    found = [i for i in items if _matches(i, clause, items)]
    for word, idx in ORDINALS.items():
        if re.search(rf"\bthe\s+{word}\b(?:\s+one)?", low) and idx < len(items):
            found.append(items[idx])
    if re.search(r"\bthe\s+last\s+one\b|\bthe\s+last\s+(?:item|thing)\b", low) and items:
        found.append(items[-1])
    if re.search(r"\b(the\s+rest|the\s+others|everything\s+else|the\s+remaining|anything\s+else)\b", low):
        found += [i for i in items if i.id not in assigned and i not in found]
    elif re.search(r"\b(all\s+of\s+(?:them|it)|everything|all\s+(?:four|three|five|of\s+those)|each\s+of\s+them)\b", low):
        found += items
    if not found and re.search(r"\bboth\b", low) and len(recent) >= 2:
        found += recent[-2:]
    if not found and re.search(r"\b(it|that\s+one|that|this\s+one|this)\b", low) and recent:
        found.append(recent[-1])
    out = []
    for i in found:
        if i not in out:
            out.append(i)
    return out


def _status_of(clause: str) -> str | None:
    # "skip it for now" / "leave it until next week" is a deferral, not an exclusion.
    if DEFER_RE.search(clause) and not re.search(r"\b(never|at\s+all|entirely|completely|permanently)\b", clause, re.I):
        return "deferred"
    if EXCLUDE_RE.search(clause):
        return "excluded"
    if DISCUSS_RE.search(clause):
        return "discuss"
    if TODAY_RE.search(clause):
        return "today"
    return None


def _constraint_from(clause: str, turn: int) -> Constraint | None:
    m = CONSTRAINT_RE.search(clause)
    if not m:
        return None
    obj = _clean(clause[m.end():])
    obj = re.split(r"\s+(?:but|and\s+(?:i|we))\s+", obj)[0]
    verb = m.group(0).lower()
    forbidden = ["rename", "change", "modify", "delete", "remove", "replace", "move", "alter"]
    if "rename" in verb or re.search(r"\b(file\s*names?|filenames?|names?)\b", obj, re.I):
        forbidden = ["rename"] + [f for f in forbidden if f != "rename"]
    text = re.sub(r"^(?:and|but|also|please|so)\s+", "", _clean(clause), flags=re.I)
    text = text[:1].upper() + text[1:]
    return Constraint(text, Quote(turn, _clean(clause)), obj or text, forbidden)


def understand(turns: list[Turn]) -> tuple[list[Item], list[Constraint], list[Quote], list[Question], list[str], list[Flag]]:
    items = _extract_items(turns)
    constraints: list[Constraint] = []
    prefs: list[Quote] = []
    questions: list[Question] = []
    order: list[str] = []
    flags: list[Flag] = []
    recent: list[Item] = []
    assigned: set[str] = set()
    first_user = next((t.index for t in turns if t.role == "user"), 0)

    for t in turns:
        if t.role == "assistant":
            for q in re.findall(r"[^.?!\n]*\?", t.text):
                if _clean(q):
                    questions.append(Question(_clean(q), t.index, False))
            for sent in re.split(r"(?<=[.!?])\s+|\n+", t.text):
                if re.search(r"\b(which|what|whether|when|where|how)\b", sent, re.I):
                    continue  # a question about the request is not a new proposal
                if SUGGEST_RE.search(sent) and not sent.strip().endswith("?") or re.search(r"\b(want\s+me\s+to|should\s+i)\b", sent, re.I):
                    m = re.search(r"\b(?:add|also|include|build|create|use|switch\s+to|implement|set\s+up|make|rewrite|write)\s+(.+?)(?:[.?!]|$)", sent, re.I)
                    if m and len(_key(m.group(1))) >= 2 and not any(_same_request(i.text, m.group(1)) for i in items):
                        it = Item(f"S{sum(1 for i in items if i.by_assistant) + 1}", _clean(m.group(1)), Quote(t.index, _clean(sent)),
                                  status="requested", by_assistant=True, confirmed=False)
                        items.append(it)
            continue

        # Person's turn: answers to the questions asked just before it.
        prev_q = [q for q in questions if q.turn == t.index - 1 and not q.answered]
        reply_l = _lemmas(t.text)
        for q in prev_q:
            ql = _lemmas(q.text) - {"change", "anything", "need", "constraint", "start", "before"}
            shared = {a for a in ql for b in reply_l if a == b or (len(a) >= 4 and len(b) >= 4 and (a.startswith(b[:4]) or b.startswith(a[:4])))}
            names = [i for i in items if _matches(i, q.text) and _matches(i, t.text)]
            if shared or names or AFFIRM_RE.match(t.text) or len(prev_q) == 1:
                q.answered, q.answer = True, Quote(t.index, _clean(t.text)[:200])
        # Confirming an assistant suggestion.
        if AFFIRM_RE.match(t.text):
            for s in [i for i in items if i.by_assistant and not i.confirmed and i.origin.turn == t.index - 1]:
                if len(prev_q) <= 1 or _matches(s, t.text):
                    s.confirmed = True
                    s.history.append({"turn": t.index, "event": "confirmed by the person", "quote": _clean(t.text)[:160]})
        is_correction = bool(CORRECT_RE.search(t.text))
        for clause in _clauses(t.text):
            if AFFIRM_RE.match(clause):
                pend = [i for i in items if i.by_assistant and not i.confirmed and i.origin.turn == t.index - 1]
                for sgg in pend:
                    if _key(sgg.text) & _key(clause) or (len(pend) == 1 and len(clause.split()) <= 6):
                        sgg.confirmed = True
                        sgg.status = "today" if TODAY_RE.search(clause) else "requested"
                        sgg.status_quote = Quote(t.index, clause)
                        sgg.history.append({"turn": t.index, "event": "confirmed by the person", "quote": clause})
                        assigned.add(sgg.id)
            refs = _resolve([i for i in items if i.confirmed or i.by_assistant], clause, recent, assigned)
            refs = [r for r in refs if r.confirmed or _matches(r, clause, items)]
            status = _status_of(clause)
            if refs and status and not (t.index == first_user and status == "today" and not TODAY_RE.search(clause)):
                for r in refs:
                    if r.by_assistant and not r.confirmed:
                        r.confirmed = True
                        r.history.append({"turn": t.index, "event": "taken up by the person", "quote": clause})
                    if r.status_quote and r.status_quote.turn == t.index and r.status != status and not is_correction:
                        flags.append(Flag("blocking", "contradiction", f"“{r.text}” is both {r.status} and {status} in the same message: “{clause}”", [t.index]))
                    elif r.status_quote and r.status != status:
                        r.history.append({"turn": t.index, "event": f"{r.status} → {status} (later answer overrides)", "quote": clause})
                    r.status, r.status_quote = status, Quote(t.index, clause)
                    assigned.add(r.id)
                recent = [r for r in recent if r not in refs] + refs
                continue
            if refs:
                recent = [r for r in recent if r not in refs] + refs
            if PREFER_RE.search(clause):
                prefs.append(Quote(t.index, clause))
                continue
            # A constraint can apply to everything ("keep all filenames") or to one item ("keep it under a page").
            is_item_list = t.index == first_user and any(i.origin.turn == t.index and i.origin.text in clause for i in items)
            if not is_item_list:
                c = _constraint_from(clause, t.index)
                if c and not any(_lemmas(c.text) == _lemmas(x.text) for x in constraints):
                    if refs and len(refs) < len([i for i in items if i.confirmed]):
                        c.text = f"{c.text} (applies to: {', '.join(r.text for r in refs)})"
                    constraints.append(c)
            if ORDER_RE.search(clause) and len(refs) >= 2:
                order = [r.text for r in refs]
        # "Should I do all four now?" / "Which first?" are answered by the statuses the person just gave.
        if any(i.status_quote and i.status_quote.turn == t.index for i in items):
            for q in [q for q in questions if q.turn == t.index - 1 and not q.answered]:
                if re.search(r"\b(which|all|first|now|today|priority|order|both|each|these|them)\b", q.text, re.I):
                    q.answered, q.answer = True, Quote(t.index, _clean(t.text)[:200])
    return items, constraints, prefs, questions, order, flags


# ---------------------------------------------------------------------------------------------
# Phase 2 — consolidate the intent
# ---------------------------------------------------------------------------------------------
def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


VERBS = GENERIC_VERBS | {"refactor", "design", "draft", "remove", "rewrite", "implement", "deploy", "test", "review", "migrate", "rename",
                         "delete", "clean", "redo", "rework", "plan", "research", "setup", "integrate", "launch", "edit", "translate", "organize"}


def _is_action(t: str) -> bool:
    w = t.split()[0].lower() if t.split() else ""
    return w in VERBS or _stem(w) in VERBS


def _object(t: str) -> str:
    """'update the README' → 'the README'; 'D' → 'D'."""
    return " ".join(t.split()[1:]) if _is_action(t) and len(t.split()) > 1 else t


def consolidate(items: list[Item], constraints: list[Constraint], prefs: list[Quote], order: list[str]) -> str:
    live = [i for i in items if i.confirmed]
    parts = []
    lc = lambda t: t[:1].lower() + t[1:] if t[:2] != t[:2].upper() else t
    for st in ("today", "requested", "discuss", "deferred", "excluded"):
        names = [i.text for i in live if i.status == st]
        if not names:
            continue
        if st in ("today", "requested"):
            plain = [n for n in names if not _is_action(n)]
            acts = ([f"do {_join(plain)}"] if plain else []) + [lc(n) for n in names if _is_action(n)]
            parts.append(_join(acts) + (" today" if st == "today" else ""))
        elif st == "discuss":
            parts.append(f"discuss {_join([_object(n) for n in names])} (talk it through; do not act on it)")
        elif st == "deferred":
            parts.append(f"hold {_join([_object(n) for n in names])} for later")
        else:
            parts.append(f"leave {_join([_object(n) for n in names])} alone")
    s = "; ".join(parts)
    s = (s[:1].upper() + s[1:]) if s else "No actionable request could be identified"
    if constraints:
        s += ", and throughout: " + "; ".join(c.text.rstrip(".") for c in constraints)
    if order:
        s += f". Order: {' then '.join(order)}"
    if prefs:
        s += ". Preferences (not requirements): " + "; ".join(p.text.rstrip(".") for p in prefs)
    return s + "."


# ---------------------------------------------------------------------------------------------
# Phase 3 — check the packet against the conversation
# ---------------------------------------------------------------------------------------------
def check(turns: list[Turn], items: list[Item], constraints: list[Constraint], questions: list[Question], flags: list[Flag]) -> tuple[list[Flag], str]:
    flags = list(flags)
    roles = {t.index: t.role for t in turns}
    for i in items:
        if i.status_quote and roles.get(i.status_quote.turn) != "user":
            flags.append(Flag("blocking", "attribution", f"The status of “{i.text}” comes from the assistant, not the person", [i.status_quote.turn]))
        if i.by_assistant and not i.confirmed:
            flags.append(Flag("note", "unconfirmed suggestion", f"The assistant suggested “{i.text}”; the person never confirmed it, so it is not part of the intent", [i.origin.turn]))
        for h in i.history:
            if "overrides" in h["event"]:
                flags.append(Flag("note", "override", f"“{i.text}”: {h['event']} — “{h['quote']}”", [h["turn"]]))
    for c in constraints:
        for i in [i for i in items if i.confirmed and i.status in ("today", "requested")]:
            verbs = {_stem(w) for w in _words(i.text)}
            if any(_stem(f) in verbs for f in c.forbidden) and (_lemmas(i.text) & _lemmas(c.protected) or not _lemmas(c.protected)):
                flags.append(Flag("blocking", "conflict", f"“{i.text}” would break the constraint “{c.text}”", [i.origin.turn, c.quote.turn]))
    act = [i for i in items if i.confirmed and i.status in ("today", "requested")]
    for q in questions:
        if not q.answered:  # a question about something the person excluded or deferred is moot
            gone = [i for i in items if i.status in ("excluded", "deferred") and _key(i.text) & _key(q.text)]
            if gone:
                q.answered, q.answer = True, Quote(gone[0].status_quote.turn if gone[0].status_quote else q.turn, f"moot: {gone[0].text} is {gone[0].status}")
                continue
        if not q.answered and any(_lemmas(q.text) & _lemmas(i.text) for i in act):
            flags.append(Flag("blocking", "open question", f"Unanswered and it affects the work: “{q.text}”", [q.turn]))
        elif not q.answered:
            flags.append(Flag("note", "open question", f"Unanswered: “{q.text}”", [q.turn]))
    if not act and not any(i.status == "discuss" for i in items):
        flags.append(Flag("blocking", "no work", "Nothing is left to do or discuss after the clarifications", []))
    readiness = "needs_clarification" if any(f.severity == "blocking" for f in flags) else "ready_with_notes" if flags else "ready"
    return flags, readiness


def _trace(p) -> list[dict[str, str]]:
    def h(obj) -> str:
        return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()
    conv = h([asdict(t) for t in p.turns])
    p1 = h([[asdict(i) for i in p.items], [asdict(c) for c in p.constraints], [asdict(q) for q in p.questions]])
    p2 = h([p.statement, p.order, [asdict(x) for x in p.preferences]])
    p3 = h([[asdict(f) for f in p.flags], p.readiness])
    out, prev = [], conv
    for name, d in (("phase1", p1), ("phase2", p2), ("phase3", p3)):
        prev = hashlib.sha256(f"{prev}|{name}|{d}".encode()).hexdigest()
        out.append({"phase": name, "digest": prev})
    return [{"phase": "conversation", "digest": conv}] + out


def build_packet(conversation: Iterable[dict[str, str]] | str) -> SeedPacket:
    """conversation: [{"role": "user"|"assistant", "content": "..."}, ...] in order, or a single request string."""
    if isinstance(conversation, str):
        conversation = [{"role": "user", "content": conversation}]
    turns = [Turn(n, (m.get("role") or "user").lower(), str(m.get("content") or m.get("text") or "")) for n, m in enumerate(conversation, 1)
             if (m.get("role") or "user").lower() in ("user", "assistant") and str(m.get("content") or m.get("text") or "").strip()]
    if not any(t.role == "user" for t in turns):
        raise ValueError("a Seed Packet needs at least one message from the person")
    items, constraints, prefs, questions, order, flags = understand(turns)
    statement = consolidate(items, constraints, prefs, order)
    flags, readiness = check(turns, items, constraints, questions, flags)
    p = SeedPacket(turns, items, constraints, prefs, questions, order, statement, flags, readiness, [])
    p.trace = _trace(p)
    return p


# ---------------------------------------------------------------------------------------------
# Phase 3 on the way out — did the work honor the packet?
# ---------------------------------------------------------------------------------------------
@dataclass
class OutputViolation:
    kind: str
    item: str
    detail: str
    evidence: str = ""
    severity: str = "blocking"      # blocking: the work contradicts a clarification; note: worth a look


@dataclass
class OutputCheck:
    status: str                     # honored | violated
    violations: list[OutputViolation]
    covered: list[str]
    link: str

    @property
    def blocking(self) -> list[OutputViolation]:
        return [x for x in self.violations if x.severity == "blocking"]

    def correction_prompt(self) -> str:
        return ("SEEDFLOW CHECK: your response does not honor what the person clarified:\n" +
                "\n".join(f"- {v.detail}" for v in self.violations) +
                "\nRedo the response so it honors every clarification. Keep everything that was correct. Do not mention this check.")

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "violations": [asdict(v) for v in self.violations], "covered": self.covered, "link": self.link}


def _sents(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def check_output(packet: SeedPacket, output: str, changes: Iterable[dict[str, str]] = ()) -> OutputCheck:
    """Check a response or a piece of work against the packet. `changes` may list file operations,
    e.g. {"op": "rename", "from": "a.txt", "to": "b.txt"} or {"op": "edit", "path": "..."}."""
    out = output or ""
    sents = _sents(out)
    v: list[OutputViolation] = []
    covered = []
    mention = lambda i: [s for s in sents if _matches(i, s, packet.items)]
    todo = packet.by_status("today") + packet.by_status("requested")
    # Asking before doing is what clarification is for: a response that asks questions is not missing the work.
    asking = any(s.rstrip().endswith("?") for s in sents)
    for i in todo:
        if mention(i):
            covered.append(i.text)
        else:  # with one request, the work itself rarely names it; with several, a silent omission is the failure SeedFlow exists to catch
            v.append(OutputViolation("missing", i.text, f"“{i.text}” was to be done but the response does not address it",
                                     severity="blocking" if len(todo) >= 2 and not asking else "note"))
    for i in packet.by_status("discuss"):
        for s in mention(i):
            if DONE_RE.search(s) and not DISCUSS_OUT_RE.search(s):
                v.append(OutputViolation("discussion treated as assignment", i.text, f"“{i.text}” was only to be discussed, but the response acts on it", s[:160]))
                break
    for i in packet.by_status("excluded") + packet.by_status("deferred"):
        for s in mention(i):
            if (CHANGE_RE.search(s) or DONE_RE.search(s)) and not NEGATED_RE.search(s):
                label = "left alone" if i.status == "excluded" else "held for later"
                v.append(OutputViolation(f"{i.status} item acted on", i.text, f"“{i.text}” was to be {label}, but the response acts on it", s[:160]))
                break
    for i in [i for i in packet.items if not i.confirmed]:
        for s in mention(i):
            if DONE_RE.search(s) and not DISCUSS_OUT_RE.search(s):
                v.append(OutputViolation("unconfirmed suggestion acted on", i.text, f"“{i.text}” was the assistant's own suggestion, never confirmed, but the response does it", s[:160]))
                break
    for c in packet.constraints:
        objs = _lemmas(c.protected)
        for s in sents:
            verbs = {_stem(w) for w in _words(s)}
            if any(w.startswith(f[:5]) for f in c.forbidden[:1] for w in _words(s)) and (objs & _lemmas(s) or "rename" in c.forbidden[:1] and re.search(r"\b(file|name)", s, re.I)) and not NEGATED_RE.search(s):
                v.append(OutputViolation("constraint broken", c.text, f"The response breaks the constraint “{c.text}”", s[:160]))
                break
        for ch in changes:
            if ch.get("op") == "rename" and ch.get("from") != ch.get("to") and "rename" in c.forbidden:
                v.append(OutputViolation("constraint broken", c.text, f"Renamed {ch.get('from')} → {ch.get('to')}, but the constraint is “{c.text}”"))
    for ch in changes:
        path = ch.get("path") or ch.get("from") or ""
        for i in packet.by_status("excluded"):
            if _matches(i, path.replace("/", " ").replace("_", " "), packet.items):
                v.append(OutputViolation("excluded item acted on", i.text, f"{ch.get('op', 'changed')} {path}, which belongs to “{i.text}” (leave alone)"))
    digest = hashlib.sha256(out.encode()).hexdigest()
    status = "violated" if any(x.severity == "blocking" for x in v) else "honored_with_notes" if v else "honored"
    link = hashlib.sha256(f"{packet.trace[-1]['digest']}|{digest}|{status}".encode()).hexdigest()
    return OutputCheck(status, v, covered, link)


# ---------------------------------------------------------------------------------------------
# Command line
#   python seedflow.py conversation.json                   → the clarified intent
#   python seedflow.py conversation.json --check "text"    → also check a response against it
#   python seedflow.py conversation.json --json            → everything as JSON
# conversation.json: [{"role": "user"|"assistant", "content": "..."}, ...] in order
# ---------------------------------------------------------------------------------------------
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="SeedFlow three-phase filter")
    ap.add_argument("conversation", help="JSON file: [{role, content}, ...] in order")
    ap.add_argument("--check", default=None, help="a response or work summary to check against the clarified intent")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    with open(a.conversation, encoding="utf-8") as fh:
        packet = build_packet(json.load(fh))
    chk = check_output(packet, a.check) if a.check is not None else None
    if a.json:
        print(json.dumps({"packet": packet.to_dict(), **({"check": chk.to_dict()} if chk else {})}, indent=1, ensure_ascii=False, default=str))
        return 0
    print(packet.handoff())
    if chk:
        print(f"\nCHECK: {chk.status}")
        for v in chk.violations:
            print(f"  - [{v.severity}] {v.detail}")
        if chk.blocking:
            print("\n" + chk.correction_prompt())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
