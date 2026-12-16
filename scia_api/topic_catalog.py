"""SeedReflections topic catalog. Derived passage addresses only, never source text."""
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
from pathlib import Path
import sqlite3

from scia_api import knowledge, subject_index

LOG = logging.getLogger(__name__)
LIMIT = 128 * 1024**2
GROUPS = subject_index.CATEGORIES + ('origin','other')
MODULES = {
    'intent': ('origin','purpose','proposal'),
    'development': ('evolution','revision','correction','question'),
    'decisions': ('decision','rejected','final'),
    'delivery': ('method','implementation'),
    'context': ('other',),
}
LABELS = {'revises':'revision', 'implements':'implementation', 'contradicts':'revision'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS automatic(
    owner BLOB PRIMARY KEY, revision TEXT, built TEXT, inventory TEXT, report TEXT);
CREATE TABLE IF NOT EXISTS topic_stamps(topic_id INTEGER PRIMARY KEY, revision TEXT);
CREATE TABLE IF NOT EXISTS topics(
    id INTEGER PRIMARY KEY, owner BLOB, topic TEXT, access BLOB, built TEXT,
    UNIQUE(owner,topic));
CREATE TABLE IF NOT EXISTS cards(
    topic_id INTEGER, cid TEXT, mid TEXT, store INTEGER, supplemental INTEGER,
    ordinal INTEGER, role TEXT, recorded TEXT, app TEXT, start INTEGER, width INTEGER,
    digest BLOB, cues TEXT, repeated INTEGER, pin TEXT,
    PRIMARY KEY(topic_id,cid,mid)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS chronology ON cards(topic_id,recorded,cid,ordinal);
"""


def owner(key):
    # runtime identity is process-local. Only the workspace, member and project persist.
    if not key[1] or not key[2]:
        raise ValueError("A workspace and member are required")
    return sha256(json.dumps(key[1:]).encode()).digest()


def access(allowed):
    return sha256(json.dumps(None if allowed is None else sorted(allowed)).encode()).digest()


@contextmanager
def connect(runtime, write=False):
    source = Path(runtime.repo.db.db_path)
    path = source.parent / 'topic-catalog' / (source.name+'.addresses-v1.sqlite3')
    if not write and not path.exists():
        yield None
        return
    if write:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    url = path.resolve().as_uri() + ('?mode=rwc' if write else '?mode=ro')
    db = sqlite3.connect(url, uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    try:
        if write:
            size = db.execute('PRAGMA page_size').fetchone()[0]
            db.execute(f'PRAGMA max_page_count={LIMIT//size}')
            db.executescript(SCHEMA + subject_index.SCHEMA)
            db.execute('BEGIN IMMEDIATE')
        else:
            db.execute('BEGIN')
        yield db
        db.commit()
    finally:
        db.close()


def replace(db, key, allowed, topic, events, *, auto=False, revision=""):
    """Publish a complete generation atomically. Never change source records or marks."""
    ident = owner(key)
    # An automatic name pass must not replace a curated trace or confirmed connections.
    existing = db.execute("SELECT id FROM topics WHERE owner=? AND topic=?", (ident,topic)).fetchone()
    if existing and auto:
        return False
    built = datetime.now(timezone.utc).isoformat(timespec='seconds')
    db.execute("""INSERT INTO topics(owner,topic,access,built) VALUES (?,?,?,?)
                ON CONFLICT(owner,topic) DO UPDATE SET access=excluded.access,built=excluded.built""",
               (ident,topic,access(allowed),built))
    tid = db.execute("SELECT id FROM topics WHERE owner=? AND topic=?", (ident,topic)).fetchone()[0]
    db.execute('INSERT OR REPLACE INTO topic_stamps VALUES(?,?)',(tid,revision))
    db.execute('DELETE FROM cards WHERE topic_id=?', (tid,))
    insert_cards(db,tid,events)
    return True


def insert_cards(db,tid,events):
    def rows():
        for e in events:
            pin = knowledge.link_identity(e['mid'],e['snippet']) if e.get('semantic') else ''
            yield (tid,e['cid'],e['mid'],e['store'],int(e['supplemental']),e['ordinal'],
                   e['role'],e['date'],e['platform'],e['offset'],len(e['snippet']),
                   bytes.fromhex(e['body_hash']),','.join(e['cues']),int(e['repeat']),pin)
    db.executemany("INSERT INTO cards VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows())


def remember(runtime, key, allowed, topic, result, revision=None):
    if not result.get('events') and not result.get('candidates'):
        return
    if topic.startswith('sha256:'):
        return
    try:
        with connect(runtime,True) as db:
            replace(db,key,allowed,topic,result['events']+result.get('candidates',[]),
                    revision=current_revision(runtime,key[1]) if revision is None else revision)
    except (sqlite3.Error,OSError):
        LOG.warning('Topic catalog unavailable; keeping the full trace.', exc_info=True)
        result['catalog_error'] = True


def workspace_owner(ws):
    # A domain distinct from every personal key. Only literal, archive-derived names.
    return sha256(b"workspace-topics/"+ws.encode()).digest()


def owners(key, allowed):
    personal = owner(key)
    shared = workspace_owner(key[1]) if allowed is None and not key[3] else personal
    return personal,shared


def import_revisions(runtime, only=None):
    """A committed import row is the durable notification, including after restart."""
    revisions = {}
    def collect(factory, table, scoped, store):
        with factory() as db:
            if table not in knowledge.tables(db):
                return
            where = ' WHERE workspace_id=?' if scoped and only else ''
            params = (only,) if scoped and only else ()
            scope = 'workspace_id' if scoped else "'local'"
            # SQLite returns the ID from the unique maximum rowid in each group.
            sql = f'SELECT {scope},count(*),max(rowid),id FROM {table}{where} GROUP BY 1'
            for ws,count,last,uid in db.execute(sql,params):
                if ws and (not only or ws==only):
                    revisions.setdefault(ws,[]).append((store,count,last,uid))
    collect(runtime.repo.db.connect, 'imports', True, 'unified')
    if runtime.legacy_data_bridge:
        if only=='local' or (not only and getattr(runtime,'mode',None)=='local'):
            collect(knowledge.archive_store._connect, 'imports', False, 'local')
        else:
            collect(getattr(runtime,'tenant_archive_connect',knowledge.tenant_archive_store._connect),
                    'tenant_imports',True,'hosted')
    return {ws:sha256(json.dumps(rows).encode()).hexdigest() for ws,rows in revisions.items()}


def current_revision(runtime,ws):
    return import_revisions(runtime,ws).get(ws,'')


def recent(runtime, key, allowed, search='', start=0, limit=24, *, personal_only=False):
    with connect(runtime) as db:
        if db is None:
            return []
        personal,shared = owners(key,allowed)
        return [r[0] for r in db.execute("""SELECT topic FROM topics WHERE owner IN (?,?) AND access=?
            AND instr(topic,?)>0 GROUP BY topic ORDER BY max(built) DESC,topic LIMIT ? OFFSET ?""",
            (personal,personal if personal_only else shared,access(allowed),search.strip().lower(),limit,start))]


def _read(conn, prefix, scoped, ws, row):
    cid, mid = row['cid'], row['mid']
    where = " AND workspace_id=?" if scoped else ""
    args = (ws,) if scoped else ()
    thread = conn.execute(f"SELECT title,platform FROM {prefix}conversations WHERE id=?"+where,
                          (cid,)+args).fetchone()
    if not thread or thread[1]!=row['app']:
        return None
    if row['supplemental']:
        msg = conn.execute("""SELECT json_extract(j.value,'$.role'),json_extract(j.value,'$.created_at'),
                  json_extract(j.value,'$.content'),json_extract(j.value,'$.ordinal')
                  FROM thread_paths p JOIN json_each(p.graph,'$.supplemental') j
                  WHERE p.workspace_id=? AND p.conversation_id=? AND json_extract(j.value,'$.id')=?""",
                  (ws,cid,mid)).fetchone()
    else:
        msg = conn.execute(f"""SELECT role,created_at,content,ordinal FROM {prefix}messages
                  WHERE conversation_id=? AND id=? AND ordinal=?"""+where,
                  (cid,mid,row['ordinal'])+args).fetchone()
    if not msg or not msg[2] or msg[3]!=row['ordinal'] or (msg[0] or 'unknown')!=row['role']:
        return None
    if knowledge.stamp(msg[1])!=row['recorded'] or sha256(msg[2].encode()).digest()!=row['digest']:
        return None
    start=row['start']
    snippet=msg[2][start:start+row['width']]
    if row['pin'] and knowledge.link_identity(mid,snippet)!=row['pin']:
        return None
    return dict(cid=cid,mid=mid,title=thread[0] or '',platform=thread[1],ordinal=msg[3],
                role=row['role'],date=row['recorded'],offset=start,snippet=snippet,
                supplemental=bool(row['supplemental']),repeat=bool(row['repeated']),
                confirmed=bool(row['pin']),match='confirmed connection' if row['pin'] else 'literal')


def _context(conn,prefix,scoped,ws,e):
    """Unconfirmed nearby turns stay separate. Never infer a reply on another branch."""
    if e['supplemental']:
        return []
    where = " AND workspace_id=?" if scoped else ""
    args = (ws,) if scoped else ()
    rows = conn.execute(f"""SELECT id,ordinal,role,created_at,substr(content,1,600)
            FROM {prefix}messages WHERE conversation_id=? AND ordinal BETWEEN ? AND ?"""
            +where+" ORDER BY ordinal LIMIT 2",(e['cid'],e['ordinal']+1,e['ordinal']+2)+args)
    nearby=[]
    for mid,num,role,date,body in rows:
        if role not in ('user','human') or not body:
            continue
        signals=[g for g in knowledge.cues(dict(role=role,snippet=body))
                 if g in ('revision','evolution','correction','rejected','final','decision')]
        if signals:
            nearby.append(dict(cid=e['cid'],mid=mid,ordinal=num,role=role,date=knowledge.stamp(date),
                               snippet=body,signals=signals))
    return nearby


def page(runtime,key,allowed,topic,tags,*,group='',offset=0,limit=12,platform='',role='',newest=False,chronological=False,folder='',module=''):
    """Return None for a miss, stale address or changed scope so callers can widen safely."""
    with connect(runtime) as db:
        if db is None:
            return None
        personal,shared=owners(key,allowed)
        if 'topic_stamps' not in knowledge.tables(db):
            return None
        revision=current_revision(runtime,key[1])
        meta=db.execute('''SELECT t.* FROM topics t JOIN topic_stamps s ON s.topic_id=t.id
                           WHERE owner IN (?,?) AND topic=? AND access=? AND s.revision=?
                           ORDER BY owner=? DESC LIMIT 1''',
                        (personal,shared,topic,access(allowed),revision,personal)).fetchone()
        if meta:
            direction = 'DESC' if newest else 'ASC'
            rows=db.execute(f"""SELECT * FROM cards WHERE topic_id=?
                ORDER BY recorded {direction},cid,ordinal,mid""",(meta['id'],))
        else:
            if 'subject_terms' not in knowledge.tables(db):
                return None
            ws_owner=workspace_owner(key[1])
            meta=db.execute('SELECT built FROM automatic WHERE owner=? AND revision=?',
                            (ws_owner,revision)).fetchone()
            if not meta:
                return None
            rows=sorted(subject_index.addresses(db,ws_owner,allowed,topic),
                        key=lambda r:(r['recorded'] or '9999Z',r['cid'],r['ordinal'],r['mid']))
            seen=set()
            for r in rows:
                r['repeated']=r['digest'] in seen
                seen.add(r['digest'])
            if newest:
                rows.reverse()
        pins={cid:v for (cid,mid),v in tags.items() if not mid and v.startswith('linked:')}
        counts={g:0 for g in GROUPS}
        ordered=[]
        platforms={}
        memberships={}
        project_counts={}
        if not key[3] and allowed is None:
            with runtime.repo.db.connect() as primary:
                if 'project_conversations' in knowledge.tables(primary):
                    for cid,pid in primary.execute("SELECT conversation_id,project_id FROM project_conversations WHERE workspace_id=?",(key[1],)):
                        memberships.setdefault(cid,[]).append('project:'+pid)
        module_counts={name:0 for name in MODULES}
        first_purpose=None
        latest_final=None
        last_challenge=None
        confirmed_origins=0
        confirmed_finals=0
        for r in rows:
            cid=r['cid']
            if (allowed is not None and cid not in allowed) or tags.get((cid,''))=='separate':
                continue
            if r['pin']:
                if pins.get(cid)!=r['pin']:
                    continue
                pins.pop(cid)
            if role and role!=r['role']:
                continue
            projects=['project:'+key[3]] if key[3] else memberships.get(cid,['unassigned'])
            for pid in projects:
                project_counts[pid]=project_counts.get(pid,0)+1
            if folder and folder not in projects:
                continue
            platforms[r['app']]=platforms.get(r['app'],0)+1
            if platform and platform!=r['app']:
                continue
            label=tags.get((cid,r['mid']),'')
            if label in ('clear','restore'):
                label=''
            groups=[LABELS.get(label,label)] if label else r['cues'].split(',')
            groups=[g for g in groups if g in counts] or ['other']
            for name,children in MODULES.items():
                if any(g in children for g in groups):
                    module_counts[name]+=1
            if module and not any(g in MODULES[module] for g in groups):
                continue
            for g in groups:
                counts[g]+=1
            if group and group not in groups:
                continue
            ordered.append((r,label,groups))
            if chronological:
                if label=='origin':
                    confirmed_origins+=1
                if label=='final':
                    confirmed_finals+=1
                if r['recorded'] and not r['repeated'] and r['role'] in ('user','human'):
                    when=r['recorded']
                    if 'purpose' in groups and (not first_purpose or when<first_purpose):
                        first_purpose=when
                    if 'final' in groups and (not latest_final or when>latest_final):
                        latest_final=when
                    if any(g in groups for g in ('rejected','revision','correction','evolution')):
                        last_challenge=max(when,last_challenge or '')
        if pins or not ordered:
            return None
        # A seat for each kind of evidence before repeated or automated mentions.
        def priority(item):
            r,label,groups=item
            human=r['role'] in ('user','human')
            if label or r['pin']:
                return 0
            if r['repeated']:
                return 5
            if human and groups!=['other']:
                return 1
            return 2 if human else 3 if r['role'] in ('assistant','model') else 4
        if not newest and not chronological:
            # Preserve the first dated purpose and latest correction before ranking by source.
            landmarks={}
            for item in ordered:
                r,label,groups=item
                if not r['recorded'] or r['repeated'] or r['role'] not in ('human','user'):
                    continue
                for g in groups:
                    if g=='other':
                        continue
                    if g not in ('purpose','origin') or g not in landmarks:
                        landmarks[g]=item
            ordered.sort(key=lambda item:(priority(item),not item[0]['recorded']))
            front=[]
            for g in GROUPS:
                chosen=landmarks.get(g)
                if chosen and chosen not in front:
                    front.append(chosen)
            # Prevent one prolific app from occupying the entire first page.
            apps={item[0]['app'] for item in front}
            for item in ordered:
                r=item[0]
                if r['app'] not in apps and priority(item)<4:
                    front.append(item)
                    apps.add(r['app'])
            seen={(item[0]['cid'],item[0]['mid']) for item in front}
            ordered=front+[item for item in ordered if (item[0]['cid'],item[0]['mid']) not in seen]
        elif chronological:
            ordered.sort(key=lambda item:(item[0]['recorded'] or '9999Z',item[0]['cid'],item[0]['ordinal'],item[0]['mid']))
        selected=ordered[offset:offset+limit]
        sources=list(knowledge.sources(runtime,key[1]))
        items=[]
        with ExitStack() as stack:
            dbs={}
            for row,label,groups in selected:
                store=row['store']
                if store>=len(sources):
                    return None
                factory,prefix,scoped=sources[store]
                if store not in dbs:
                    dbs[store]=stack.enter_context(factory())
                record=_read(dbs[store],prefix,scoped,key[1],row)
                if not record:
                    return None
                record.update(label=label,groups=groups,nearby=_context(dbs[store],prefix,scoped,key[1],record))
                items.append(record)
        end=offset+len(items)
        timeline=None
        if chronological:
            # Links into this exact filtered order. Suggestions never overrule member labels.
            milestones={}
            for index,(r,label,categories) in enumerate(ordered):
                if not r['recorded'] or (not label and (r['repeated'] or r['role'] not in ('user','human'))):
                    continue
                for category in categories:
                    if category=='other':
                        continue
                    prior=milestones.get(category)
                    if prior and ((prior['marked'] and not label) or
                                  (category in ('purpose','origin') and prior['marked']==bool(label))):
                        continue
                    milestones[category]=dict(stage=category,marked=bool(label),date=r['recorded'],
                                              offset=index,cid=r['cid'],mid=r['mid'])
            timeline=dict(milestones=sorted(milestones.values(),key=lambda m:m['offset']),
                          first_dated_user_purpose=first_purpose,marked_origins=confirmed_origins,
                          marked_finals=confirmed_finals,latest_user_final_wording=latest_final,
                          later_change=bool(latest_final and last_challenge and last_challenge>latest_final))
        return dict(topic=topic,built=meta['built'],total=len(ordered),counts=counts,platforms=platforms,
                    projects=project_counts,modules={m:dict(count=module_counts[m],children=children)
                                                     for m,children in MODULES.items() if module_counts[m]},
                    history=timeline,items=items,next_offset=end if end<len(ordered) else None)


def collect(runtime,ws,allowed,names,progress=None):
    """One pass over the permitted corpus, with bounded, reversible topic projections."""
    import re
    rules={name:re.compile(r'(?<!\w)'+re.escape(name)+r'(?!\w)',re.I)
           for name in names if 2<=len(name)<=120}
    items={name:{} for name in rules}
    singles={name for name in rules if re.fullmatch(r'\w+',name)}
    multi=rules.keys()-singles
    words=re.compile(r'\w+')
    scanned=total=0
    skipped=[]
    if not rules:
        return {},0,[]
    for store,(factory,prefix,scoped) in enumerate(knowledge.sources(runtime,ws)):
        with factory() as db:
            schema=knowledge.tables(db)
            if prefix+'messages' not in schema:
                continue
            info={cid:app for cid,app in db.execute(
                f'SELECT id,platform FROM {prefix}conversations'+(' WHERE workspace_id=?' if scoped else ''),
                [ws] if scoped else []) if allowed is None or cid in allowed}
            for branch,cid,mid,num,role,date,body in knowledge.message_rows(
                    db,prefix,scoped,ws,schema,info,allowed):
                scanned+=1
                if progress and scanned%250==0:
                    progress(scanned)
                lowered=body.lower()
                digest=None
                candidates=rules
                if len(singles)>20:
                    candidates=sorted(multi | {m[0] for m in words.finditer(lowered) if m[0] in singles})
                for name in candidates:
                    rule=rules[name]
                    if name in skipped or name not in lowered or (cid,mid) in items[name]:
                        continue
                    hit=rule.search(body)
                    if not hit:
                        continue
                    if len(items[name])>=20000 or total>=50000:
                        skipped.append(name)
                        total-=len(items[name])
                        items[name].clear()
                        continue
                    start=max(0,hit.start()-100)
                    digest=digest or sha256(body.encode()).hexdigest()
                    e=dict(store=store,supplemental=branch,cid=cid,mid=mid,ordinal=num,
                           platform=info[cid],role=role or 'unknown',date=knowledge.stamp(date),
                           offset=start,body_hash=digest,snippet=body[start:hit.end()+200])
                    e['cues']=knowledge.cues(e)
                    items[name][cid,mid]=e
                    total+=1
    if progress:
        progress(scanned)
    return items,scanned,skipped


def organize(runtime,key,allowed,names,progress=None):
    revision=current_revision(runtime,key[1])
    items,scanned,skipped=collect(runtime,key[1],allowed,names,progress)
    saved=[]
    with connect(runtime,True) as db:
        for name,events in items.items():
            if not events:
                continue
            seen=set()
            for e in sorted(events.values(),key=lambda x:(x['date'] or '9999Z',x['cid'],x['ordinal'])):
                e['repeat']=e['body_hash'] in seen
                seen.add(e['body_hash'])
            if replace(db,key,allowed,name,events.values(),auto=True,revision=revision):
                saved.append(name)
    return dict(organized=saved,scanned=scanned,skipped=skipped)


def packet(runtime,key,allowed,topic,tags,budget,limit=12,offset=0,**filters):
    """Verified excerpts and distinct contextual turns for any workspace tool consumer."""
    data=page(runtime,key,allowed,topic,tags,limit=max(1,min(30,limit)),offset=offset,**filters)
    if not data or not data['items']:
        return None
    result=dict(scope='Indexed topic preview only. Refresh with full_history for exhaustive or current evidence. '
                      'Wording and nearby turns are clues, never proof of intent or adoption. '
                      'Platform is a source app, not model attribution.',
                order='evidence priority',indexed_at=data['built'],topic=topic,
                matching_messages=data['total'],offset=offset,next_offset=None,passages=[])
    for e in data['items']:
        result['passages'].append(dict(conversation_id=e['cid'],message_id=e['mid'],
            message_ordinal=e['ordinal'],platform=e['platform'],title=e['title'][:160],role=e['role'],
            start=e['offset'],date=e['date'],match=e['match'],supplemental=e['supplemental'],
            personal_label=e['label'],groups=e['groups'],verbatim_excerpt=e['snippet'],
            repeated=e['repeat'],nearby_unconfirmed=e['nearby']))
        end=offset+len(result['passages'])
        result['next_offset']=end if end<data['total'] else None
        if len(json.dumps(result,ensure_ascii=False))>budget:
            result['passages'].pop()
            if not result['passages']:
                return None
            result['next_offset']=end-1
            break
    return result
