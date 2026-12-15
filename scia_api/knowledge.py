"""Evidence-first Library views. Read-only scans never change the underlying threads."""
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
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
            yield tenant_archive_store._connect, "tenant_", True


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def catalog(runtime, ws, allowed=None):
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
        if len(hits) >= 2 and (file or len(platforms) >= 2):
            out.append(dict(label=names[key], query=key if file else names[key], file=file,
                            threads=len(hits), platforms=platforms))
    return sorted(out, key=lambda x: (-len(x['platforms']), -x['threads'], x['query']))


def scan(runtime, ws, text, allowed=None, progress=None, semantic=False):
    if semantic and not text.startswith('sha256:'):
        from contextlib import closing
        from scia_api.semantic import Discovery
        with closing(Discovery(runtime.repo.db.db_path, ws, terms_for(text))) as engine:
            return _scan(runtime,ws,text,allowed,progress,engine)
    return _scan(runtime,ws,text,allowed,progress,None)


def _scan(runtime, ws, text, allowed, progress, engine):
    terms = terms_for(text)
    digest = terms[0][7:] if re.fullmatch(r'sha256:[0-9a-f]{64}', terms[0]) else None
    pattern = re.compile(r'(?<!\w)(?:'+'|'.join(map(re.escape, sorted(terms,key=len,reverse=True)))+r')(?!\w)', re.I)
    events, seen, files = [], set(), defaultdict(list)
    scanned = 0
    for connect, prefix, scoped in sources(runtime, ws):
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

            def rows():
                yield from db.execute(f"""SELECT conversation_id,id,ordinal,role,created_at,content
                                           FROM {prefix}messages"""+where, [ws] if scoped else [])
                if 'thread_paths' in schema:
                    yield from db.execute("""SELECT conversation_id,json_extract(j.value,'$.id'),
                        json_extract(j.value,'$.ordinal'),json_extract(j.value,'$.role'),
                        json_extract(j.value,'$.created_at'),json_extract(j.value,'$.content')
                        FROM thread_paths p JOIN json_each(p.graph,'$.supplemental') j WHERE workspace_id=?""", (ws,))

            for cid, mid, ordinal, role, when, body in rows():
                if cid not in info or not body:
                    continue
                scanned += 1
                if progress and scanned % 500 == 0:
                    progress(scanned)
                if engine:
                    engine.consider(cid,mid,ordinal,role,stamp(when),body,*info[cid])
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
    if engine:
        result['candidates'] = engine.finish({e['cid'] for e in events},allowed is None)
        result['index'] = engine.stats
        for e in result['candidates']:
            e['files'] = len(files[e['cid']])
            e['shared'] = sorted({name for name,sha,status in files[e['cid']]
                                   if status=='recovered_bytes' and sha and sha in shared})[:3]
    return result


def evidence_page(data, tags, *, offset=0, limit=12, budget=8000, platform='', role='', newest=False):
    """Complete message records only. Every item carries the exact jump target."""
    import json
    excluded = {cid for (cid,mid),label in tags.items() if label == 'separate'}
    platforms = defaultdict(set)
    rows = []
    for e in data['events']:
        if e['cid'] in excluded or (platform and e['platform'] != platform) or (role and e['role'] != role):
            continue
        platforms[e['platform']].add(e['cid'])
        rows.append(e)
    dated = [e for e in rows if e['date']]
    if newest:
        rows = list(reversed(dated)) + [e for e in rows if not e['date']]
    result = dict(scope="Stored branches and exact names. Platform identifies the source app only. "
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
            date=e['date'], verbatim_excerpt=e['snippet'], repeated=e['repeat'],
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
