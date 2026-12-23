"""Verify numbered documents from stored bodies, independently of LLM sampling."""
import re
from scia_api import evidence

_POSITION = re.compile(r"(?im)^\s*[*# ]*position[*: ]+(\d{1,3})\s+of\s+(\d{1,3})\b")
_TITLE = re.compile(r"(?im)^#{1,5}\s+([A-Z]{2,12})-(\d{1,3})\s+[^\n]{2,160}$")


def requested(prompt):
    if not re.search(r"\b(?:seed[\s-]?flow|methodologies|numbered collection)\b", prompt, re.I):
        return None
    m = re.search(r"\b(\d{1,3})\s+(?:seed[\s-]?flow\s+)?(?:methodologies|documents|parts|methods|methodology|entries)\b", prompt, re.I)
    seed = bool(re.search(r"\bseed[\s-]?flow\b", prompt, re.I))
    if not m and seed and re.search(r"\ball\b.*\bmethodologies\b", prompt, re.I):
        return 43
    return int(m[1]) if m and 2 <= int(m[1]) <= 200 else None


def collect(runtime, ws, prompt, allowed=None):
    total = requested(prompt)
    if not total or not evidence.location(runtime, ws).is_file():
        return None
    with evidence.connect(runtime, ws) as db:
        if not evidence.available(db, runtime, ws):
            return None
        return scan(db, runtime, ws, prompt, allowed, total)


def scan(db, runtime, ws, prompt, allowed, total):
    clause, args = evidence.filters(allowed)
    seed = bool(re.search(r"\bseed[\s-]?flow\b", prompt, re.I))
    expr = f'position AND "of {total}"'
    if seed:
        expr += ' AND (seedflow OR "seed flow")'
    sql = """SELECT passages.*,store,cid,title,app FROM words JOIN passages
        ON words.rowid=pid JOIN threads USING(tid)
        WHERE words MATCH ? AND kind='message' AND branch IN ('active','linear')""" + clause
    groups = {}
    for row in db.execute(sql, (expr, *args)):
        body = evidence.source_body(runtime, ws, row)
        if not body:
            continue
        head = body[:800]
        if seed and not re.search(r'\bseed[\s-]?flow\b', head, re.I):
            continue
        title = _TITLE.search(head)
        pos = _POSITION.search(head)
        if not title or not pos or int(pos[2]) != total or int(title[2]) != int(pos[1]):
            continue
        n = int(pos[1])
        if not 1 <= n <= total or len(body[pos.end():].strip()) < 500:
            continue
        key = (row['tid'], title[1].upper())
        group = groups.setdefault(key, dict(cid=row['cid'], title=row['title'], entries={}, duplicates=set()))
        if n in group['entries']:
            group['duplicates'].add(n)
        group['entries'][n] = (row['ordinal'], title[0].lstrip('# '), len(body))
    if not groups:
        return None
    # Never join positions from distinct threads or across alternate versions.
    def rank(g):
        return (len(g['entries']), bool(g['title'] and g['title'].casefold() in prompt.casefold()))
    group = max(groups.values(), key=rank)
    if sum(rank(g) == rank(group) for g in groups.values()) > 1:
        return None
    entries = group['entries']
    missing = sorted(set(range(1, total+1)) - entries.keys())
    lines = [f"**Numbered documents in {group['title']} · {len(entries)}/{total} positions found**",
             "Checked source text, matching headings and positions. Original export completeness is unknown."]
    if missing:
        lines.append("Missing positions — " + ", ".join(map(str, missing)))
    if group['duplicates']:
        lines.append("Ambiguous positions excluded below — " + ", ".join(map(str, sorted(group['duplicates']))))
    ordinals = []
    for n in sorted(entries.keys() - group['duplicates']):
        ordinal, name, size = entries[n]
        ordinals.append(ordinal)
        lines.append(f"- {name} · #{ordinal} · {size:,} characters")
    return dict(cid=group['cid'], title=group['title'], ordinals=ordinals, text="\n".join(lines))
