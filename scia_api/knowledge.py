"""Evidence-first Library views. Read-only scans never change the underlying threads."""
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import re

import archive_store
import tenant_archive_store


def terms_for(text):
    terms = list(dict.fromkeys(s.strip().strip('"').strip().lower() for s in text.split('|') if s.strip()))
    if not 1 <= len(terms) <= 5 or any(len(t) < 2 or len(t) > 120 or not any(c.isalnum() for c in t) for t in terms):
        raise ValueError("Use one to five names of 2 to 120 characters separated by |")
    return terms


def stamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat()
    except (TypeError, ValueError, OverflowError):
        return ""


def sources(runtime, ws):
    yield runtime.repo.db.connect, "", True
    if runtime.legacy_data_bridge:
        if ws == 'local':
            yield archive_store._connect, "", False
        else:
            yield getattr(runtime, "tenant_archive_connect", tenant_archive_store._connect), "tenant_", True


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def catalog(runtime, ws, allowed=None, *, include_single_app=False):
    """Discover recurring named subjects and identical files without reading message bodies."""
    groups = defaultdict(dict)
    names = {}
    for connect, prefix, scoped in sources(runtime, ws):
        with connect() as db:
            schema = tables(db)
            if prefix+'conversations' not in schema:
                continue
            scope = " WHERE workspace_id=?" if scoped else ""
            threads = {}
            for cid, title, platform in db.execute(
                    f"SELECT id,title,platform FROM {prefix}conversations"+scope, [ws] if scoped else []):
                if allowed is not None and cid not in allowed:
                    continue
                threads[cid] = platform
                for word in re.findall(r"\b[A-Za-z][A-Za-z0-9_-]{3,48}\b", (title or '')[:240]):
                    if not (word.isupper() or any(ch.isupper() for ch in word[1:])):
                        continue
                    if word.lower() in {'chatgpt','claude','codex','gemini','untitled','http','https','json','html','user','assistant','openai','system'}:
                        continue
                    groups[word.lower()][cid] = platform
                    names.setdefault(word.lower(), word)
            if 'work_package_attachments' in schema:
                for cid, digest, filename in db.execute("""SELECT conversation_id,sha256,filename
                        FROM work_package_attachments WHERE workspace_id=? AND status='recovered_bytes'
                        AND length(sha256)=64""", (ws,)):
                    if cid in threads:
                        key = 'sha256:'+digest
                        groups[key][cid] = threads[cid]
                        names.setdefault(key, filename)
    out = []
    for key, hits in groups.items():
        platforms = sorted(set(hits.values()))
        file = key.startswith('sha256:')
        if (include_single_app and not file) or (len(hits) >= 2 and (file or len(platforms) >= 2)):
            out.append(dict(label=names[key], query=key if file else names[key], file=file,
                            threads=len(hits), platforms=platforms))
    return sorted(out, key=lambda x: (-len(x['platforms']), -x['threads'], x['query']))


# Language cues help readers navigate. Only the member can label a decision.
CUES = {
    'purpose': r"\b(?:original intent|purpose|goal|designed to|objective|we want|i want|reason (?:for|why))\b",
    'proposal': r"\b(?:suggest|propose|proposal|could we|what if|we should|recommend)\b",
    'decision': r"\b(?:we decided|i decided|agreed to|we chose|i chose|approved|final decision|let's go with)\b",
    'rejected': r"\b(?:we rejected|i rejected|we ruled out|i ruled out|do not proceed|don't proceed|we abandoned|we declined|was rejected|rejected (?:the|this|that)|decided against)\b",
    'final': r"\b(?:final decision|final choice|final approval|we settled on|i settled on|approved for release|we have finalized|we finalized)\b",
    'correction': r"\b(?:correction|i meant|what i meant|that is wrong|that's wrong|should have been|to clarify|i was wrong|incorrect)\b",
    'evolution': r"\b(?:evolved|grew into|changed from|originally|expanded to|we pivoted|renamed|now includes|we switched|no longer|replaced by)\b",
    'revision': r"\b(?:correction|instead of|change[ds]? (?:the|our)|replace[ds]?|supersedes?|revised|no longer|rejected)\b",
    'question': r"\?|\b(?:unresolved|open question|still need to|remains unclear)\b",
    'method': r"\b(?:framework|methodolog(?:y|ies)|procedure|step.by.step|workflow|algorithm|protocol)\b",
    'implementation': r"\b(?:implemented|deployed|committed|tested|released|shipped|verified)\b",
}
_RULES = {name:re.compile(rule,re.I) for name,rule in CUES.items()}


def cues(event):
    if event['role'] not in ('user','human','assistant','model'):
        return []
    text=event['snippet']
    found=[name for name,pattern in _RULES.items() if pattern.search(text)]
    if re.search(r"\b(?:not|never|wasn't|isn't|haven't|didn't) (?:yet )?(?:a |the )?(?:final|approved|decided|rejected|settled|finalized)",text,re.I):
        found=[name for name in found if name not in ('decision','final','rejected')]
    if 'rejected' in found:
        found=[name for name in found if name not in ('decision','final')]
    return found


def history(rows):
    """Pick traceable excerpts instead of inventing a chronological narrative."""
    chosen = {}
    for e,label in rows:
        if not e['date'] or e['repeat']:
            continue
        personal = label not in ('','clear','restore')
        categories = [label] if personal else e.get('cues',[])
        for category in categories:
            if category == 'purpose' and not personal and e['role'] not in ('user','human'):
                continue
            prev = chosen.get(category)
            if prev and (prev['personal'] and not personal or
                         category == 'purpose' and prev['personal']==personal):
                continue
            chosen[category] = dict(personal=personal,category=category,passage=e)
    return sorted(chosen.values(), key=lambda x:x['passage']['date'])


def link_identity(mid, snippet):
    return 'linked:' + hashlib.sha256((mid+'\0'+snippet).encode()).hexdigest()


def scan(runtime, ws, text, allowed=None, progress=None, semantic=False, tags=None):
    pins = {cid:value for (cid,mid),value in (tags or {}).items() if not mid and value.startswith('linked:')}
    if semantic and not text.startswith('sha256:'):
        from contextlib import closing
        from scia_api.semantic import Discovery
        with closing(Discovery(runtime.repo.db.db_path, ws, terms_for(text))) as engine:
            return _scan(runtime,ws,text,allowed,progress,engine,pins)
    return _scan(runtime,ws,text,allowed,progress,None,pins)


def _scan(runtime, ws, text, allowed, progress, engine, pins):
    restored = {}
    terms = terms_for(text)
    digest = terms[0][7:] if re.fullmatch(r'sha256:[0-9a-f]{64}', terms[0]) else None
    pattern = re.compile(r'(?<!\w)(?:'+'|'.join(map(re.escape, sorted(terms,key=len,reverse=True)))+r')(?!\w)', re.I)
    events, seen, files = [], set(), defaultdict(list)
    scanned = 0
    for store, (connect, prefix, scoped) in enumerate(sources(runtime, ws)):
        with connect() as db:
            schema = tables(db)
            if prefix+'messages' not in schema:
                continue
            where = " WHERE workspace_id=?" if scoped else ""
            info = {cid:(title,platform) for cid,title,platform in db.execute(
                f"SELECT id,title,platform FROM {prefix}conversations"+where, [ws] if scoped else [])
                if allowed is None or cid in allowed}
            if 'work_package_attachments' in schema:
                for cid, filename, sha, status in db.execute("""SELECT conversation_id,filename,sha256,status
                        FROM work_package_attachments WHERE workspace_id=?""", (ws,)):
                    if cid not in info:
                        continue
                    files[cid].append((filename,sha,status))
                    if digest and digest == sha and status == 'recovered_bytes' and cid not in seen:
                        seen.add(cid)
                        title, platform = info[cid]
                        events.append(dict(cid=cid, mid='', title=title, platform=platform, date='',
                            role='file', snippet=filename, reason='Identical file bytes', ordinal=-1, repeat=False))
            if digest:
                continue

            for branch, cid, mid, ordinal, role, when, body in message_rows(
                    db,prefix,scoped,ws,schema,info,allowed):
                scanned += 1
                if progress and scanned % (25 if engine else 500) == 0:
                    progress(scanned)
                if cid in pins and cid not in restored:
                    from scia_api.semantic import windows
                    for i, snippet in enumerate(windows(body)):
                        if link_identity(mid,snippet) == pins[cid]:
                            title,platform = info[cid]
                            restored[cid] = dict(cid=cid,mid=mid,ordinal=ordinal,role=role,date=stamp(when),
                                title=title,platform=platform,snippet=snippet,reason=text,offset=i*480,
                                repeat=False,semantic=True,confirmed=True,
                                store=store, supplemental=branch, body_hash=hashlib.sha256(body.encode()).hexdigest())
                            break
                if engine:
                    previous = engine.best.get(cid)
                    engine.consider(cid,mid,ordinal,role,stamp(when),body,*info[cid])
                    if previous is not engine.best.get(cid):
                        engine.best[cid].update(store=store, supplemental=branch,
                                                body_hash=hashlib.sha256(body.encode()).hexdigest())
                lower = body.lower()
                if not any(t in lower for t in terms):
                    continue
                hit = pattern.search(body)
                if not hit or (cid,mid) in seen:
                    continue
                seen.add((cid,mid))
                title, platform = info[cid]
                events.append(dict(cid=cid, mid=mid, title=title, platform=platform,
                    date=stamp(when), role=role or 'unknown', ordinal=ordinal,
                    snippet=body[max(0,hit.start()-100):hit.end()+200], reason=hit.group(),
                    store=store, supplemental=branch, offset=max(0,hit.start()-100),
                    body_hash=hashlib.sha256(body.encode()).hexdigest(),
                    fingerprint=hashlib.sha256(body.strip().encode()).digest()))
                if len(events) > 20000:
                    raise ValueError("Over 20,000 matches. Narrow the subject or choose a project.")
    events.sort(key=lambda x: (x['date'] or '9999Z', x['cid'], x['ordinal'], x['mid']))
    repeats = set()
    for e in events:
        key = e.pop('fingerprint', None)
        if key:
            e['repeat'] = key in repeats
            repeats.add(key)
    shared = defaultdict(set)
    for cid in {e['cid'] for e in events}:
        for _, sha, status in files[cid]:
            if sha and status == 'recovered_bytes':
                shared[sha].add(cid)
    for e in events:
        e['files'] = len(files[e['cid']])
        e['shared'] = sorted({name for name, sha, status in files[e['cid']]
                              if status == 'recovered_bytes' and len(shared[sha]) > 1})[:3]
    result = dict(events=events, scanned=scanned)
    if engine or restored:
        exact = {e['cid'] for e in events}
        result['candidates'] = [e for cid,e in restored.items() if cid not in exact]
        if engine:
            result['candidates'] += engine.finish(exact | set(restored),allowed is None)
            result['index'] = engine.stats
        for e in result['candidates']:
            e['files'] = len(files[e['cid']])
            e['shared'] = sorted({name for name,sha,status in files[e['cid']]
                                   if status=='recovered_bytes' and sha and sha in shared})[:3]
    result['anchors'] = {cid:{sha:name for name,sha,status in items if sha and status=='recovered_bytes'}
                         for cid,items in files.items()}
    for e in events + result.get('candidates',[]):
        e['cues'] = cues(e)
    return result


def neighbors(data, topic, tags, cid, mid):
    """Rank other threads by verifiable anchors. No transitive project membership."""
    excluded = {c for (c,m),v in tags.items() if not m and v == 'separate'}
    all_hits = [e for e in data['events'] + data.get('candidates',[]) if e['cid'] not in excluded]
    origin = next((e for e in all_hits if (e['cid'],e['mid'])==(cid,mid)),None)
    if not origin:
        return []
    ignored = set(re.findall(r'\w+',topic.lower())) | set(
        'there would their these where about which should could other through please using '
        'first again really those after before because would being available going'.split())

    def tokens(e):
        return set(re.findall(r'\b[^\W\d_][\w-]{4,48}\b',e['snippet'].lower())) - ignored

    files = data.get('anchors',{})
    base = files.get(cid,{})
    words = tokens(origin)
    counts = defaultdict(set)
    for e in all_hits:
        for word in words & tokens(e):
            counts[word].add(e['cid'])
    cutoff = max(2,len({e['cid'] for e in all_hits})//8)
    rare = {w for w in words if 1<len(counts[w])<=cutoff}
    best = {}
    for e in all_hits:
        other = e['cid']
        if other==cid:
            continue
        reasons = []
        overlap = sorted(set(base) & files.get(other,{}).keys())
        if overlap:
            reasons.append('Identical file bytes · '+base[overlap[0]])
        same = len(origin['snippet'])>=50 and origin['snippet']==e['snippet']
        terms = sorted(rare & tokens(e),key=lambda t:(len(counts[t]),t))
        if same:
            reasons.append('Same excerpt · possible copy')
        elif len(terms)>=2:
            reasons.append('Shared terms · '+', '.join(terms[:4]))
        if not reasons:
            continue
        rank = (bool(overlap), e['platform']!=origin['platform'], not same, len(terms))
        if other not in best or rank > best[other][0]:
            confirmed = tags.get((other,''))==link_identity(e['mid'],e['snippet'])
            best[other] = rank,dict(e,connections=reasons,confirmed=confirmed)
    return [row for _,row in sorted(best.values(),key=lambda pair:pair[0],reverse=True)[:6]]


def evidence_page(data, tags, *, offset=0, limit=12, budget=8000, platform='', role='', newest=False):
    """Complete message records only. Every item carries the exact jump target."""
    import json
    excluded = {cid for (cid,mid),label in tags.items() if label == 'separate'}
    platforms = defaultdict(set)
    rows = []
    approved = [e for e in data.get('candidates',[])
                if tags.get((e['cid'],'')) == link_identity(e['mid'], e['snippet'])]
    for e in data['events'] + approved:
        if e['cid'] in excluded or (platform and e['platform'] != platform) or (role and e['role'] != role):
            continue
        platforms[e['platform']].add(e['cid'])
        rows.append(e)
    if approved:
        rows.sort(key=lambda e:(e['date'] or '9999Z',e['cid'],e['ordinal']))
    dated = [e for e in rows if e['date']]
    if newest:
        rows = list(reversed(dated)) + [e for e in rows if not e['date']]
    result = dict(scope="Stored branches, exact names and personally confirmed connections. Platform identifies the source app only. "
                  "An earliest dated mention cannot establish authorship, adoption or original intent. "
                  "Labels are user annotations. Repeats are identical text. Follow next_offset for more.",
                  total_matching_threads=len({e['cid'] for e in rows}), matching_messages=len(rows),
                  undated=len(rows)-len(dated), repeated=sum(e['repeat'] for e in rows),
                  platforms_represented={p:len(ids) for p,ids in platforms.items()},
                  earliest_dated=dated[0]['date'] if dated else None, latest_dated=dated[-1]['date'] if dated else None,
                  passages=[], offset=offset, next_offset=None)
    def fits():
        return len(json.dumps(result,ensure_ascii=False)) <= budget
    if not fits():
        result['platform_count'] = len(platforms)
        result['platforms_represented'] = {}
    for e in rows[offset:offset+limit]:
        mark = tags.get((e['cid'],e['mid']), '')
        result['passages'].append(dict(conversation_id=e['cid'], message_id=e['mid'],
            message_ordinal=e['ordinal'], title=e['title'][:160], platform=e['platform'], role=e['role'],
            match='confirmed connection' if e.get('semantic') else 'literal',
            date=e['date'], verbatim_excerpt=e['snippet'], repeated=e['repeat'],
            wording_clues=e.get('cues',[]),
            personal_label='' if mark in ('clear','restore') else mark))
        end = offset+len(result['passages'])
        result['next_offset'] = end if end < len(rows) else None
        if not fits():
            result['passages'].pop()
            if not result['passages']:
                return {'error':'The message identifier or source metadata exceeds the tool budget. Open Connected work.'}
            result['next_offset'] = end-1
            break
    return result


def message_rows(db, prefix, scoped, ws, schema, info, allowed):
    """Stream only permitted normal and recovered turns for tracing and cataloging."""
    if not info:
        return
    selection = " WHERE workspace_id=?" if scoped else ""
    args = [ws] if scoped else []
    branch_selection = " WHERE p.workspace_id=?"
    branch_args = [ws]
    if allowed is not None:
        members = json.dumps(list(info))
        predicate = "conversation_id IN (SELECT value FROM json_each(?))"
        selection += (" AND " if scoped else " WHERE ") + predicate
        args.append(members)
        branch_selection += " AND p." + predicate
        branch_args.append(members)
    for row in db.execute(f"""SELECT conversation_id,id,ordinal,role,created_at,content
                               FROM {prefix}messages"""+selection, args):
        if row[0] in info and row[5]:
            yield (False,*row)
    if 'thread_paths' in schema:
        for row in db.execute("""SELECT conversation_id,json_extract(j.value,'$.id'),
                json_extract(j.value,'$.ordinal'),json_extract(j.value,'$.role'),
                json_extract(j.value,'$.created_at'),json_extract(j.value,'$.content')
                FROM thread_paths p JOIN json_each(p.graph,'$.supplemental') j"""
                              + branch_selection, branch_args):
            if row[0] in info and row[5]:
                yield (True,*row)
