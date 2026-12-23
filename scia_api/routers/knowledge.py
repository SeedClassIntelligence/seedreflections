"""Personal Library views. No prompt, external provider or write to original evidence."""
import sqlite3
import logging
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Timer, Event
from time import monotonic
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from scia_api import knowledge, topic_catalog, auto_topics, subject_index
from scia_api.deps import get_runtime, require_authenticated
from scia_api.routers.projects import get_project_store

router = APIRouter(prefix="/archive/knowledge")
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="library")
_semantic_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="library-semantic")
_jobs = {}
_lock = Lock()


def scope(runtime, session, project):
    if not session.user_id or not session.workspace_id:
        raise HTTPException(403, "A workspace member is required")
    allowed = get_project_store(runtime).list_conversation_ids(session.workspace_id, project) if project else None
    return (id(runtime), session.workspace_id, session.user_id, project), allowed


def marks(runtime, key, topic=None, change=None):
    with runtime.repo.db.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS library_marks(
            ws TEXT, member TEXT, project TEXT, topic TEXT, cid TEXT, mid TEXT, label TEXT,
            PRIMARY KEY(ws,member,project,topic,cid,mid))""")
        if change:
            db.execute("INSERT OR REPLACE INTO library_marks VALUES(?,?,?,?,?,?,?)", (*key[1:],topic,*change))
        if topic is None:
            return [r[0] for r in db.execute("""SELECT topic FROM library_marks
                WHERE ws=? AND member=? AND project=? AND label='saved' ORDER BY topic""", key[1:])]
        return {(cid,mid):label for cid,mid,label in db.execute("""SELECT cid,mid,label FROM library_marks
                WHERE ws=? AND member=? AND project=? AND topic=?""", (*key[1:],topic))}


class RequestView(BaseModel):
    project: str = Field('', max_length=180)
    query: str = Field('', max_length=610)
    job: str = Field('', max_length=40)
    offset: int = Field(0, ge=0)
    platform: str = Field('', max_length=120)
    role: str = Field('', max_length=120)
    mode: str = 'threads'
    cue: str = ''
    folder: str = Field('',max_length=210)
    module: str = Field('',max_length=40)
    chronological: bool = False
    hide_repeats: bool = False
    semantic: bool = False
    broader: bool = False
    change: str = ''
    cid: str = Field('', max_length=512)
    mid: str = Field('', max_length=512)


def automatic_status(runtime, session, project, allowed, search='', start=0, coverage='all'):
    automatic = None
    organizer = getattr(runtime,'import_organizer',None)
    if organizer:
        ws = session.workspace_id
        try:
            current = topic_catalog.current_revision(runtime,ws)
            last = auto_topics.state(runtime,ws)
            if current:
                if current == last.get('revision'):
                    with topic_catalog.connect(runtime) as db:
                        rows=subject_index.subjects(db,topic_catalog.workspace_owner(ws),allowed,search,start,25,scope=coverage)
                    automatic = dict(status='ready',topics=[r['name'] for r in rows[:24]],
                                     subjects=rows[:24],more=len(rows)>24,
                                     count=last['subject_count'] if allowed is None else None,
                                     threads=last['threads'] if allowed is None else len(allowed), built=last['built'])
                else:
                    organizer.wake.set()
                    automatic = dict(status='retrying' if organizer.status(ws)=='retrying' else 'organizing',
                                     checked=organizer.records_checked(ws) if allowed is None else None)
        except (OSError,sqlite3.Error):
            logging.exception('Could not read automatic topic status')
            automatic = dict(status='retrying')
    return automatic


@router.get("")
def suggestions(project: str = '', session=Depends(require_authenticated), runtime=Depends(get_runtime),
                search: str = '', start: int = 0, status_only: bool = False, coverage: str = 'all'):
    key, allowed = scope(runtime, session, project)
    if len(search)>180 or start<0 or coverage not in ('all','recurring','across'):
        raise HTTPException(422, 'Invalid suggestion filter')
    automatic = automatic_status(runtime,session,project,allowed,search,start,coverage)
    if status_only:
        return dict(automatic=automatic)
    groups = knowledge.catalog(runtime, session.workspace_id, allowed)
    if search.strip():
        groups = [g for g in groups if search.strip().casefold() in str(g['label']).casefold()]
    topics = [g for g in groups if not g['file']]
    files = [g for g in groups if g['file']]
    with _lock:
        recent = next((dict(job=jid, topic=j['topic'], scanned=j['scanned'], done=j['future'].done())
                       for jid,j in _jobs.items()
                       if j['key']==key and j['allowed']==allowed and j['semantic']
                       and not j['cancel'].is_set() and (not j['future'].done() or
                       (monotonic()-j['last']<=900 and j['future'].exception() is None))), None)
    try:
        indexed = topic_catalog.recent(runtime,key,allowed,search,start,limit=25,personal_only=automatic is not None)
    except (OSError,sqlite3.Error):
        logging.exception("Could not list indexed topics")
        indexed = []
    return dict(recent=recent, automatic=automatic, indexed=indexed[:24], saved=marks(runtime,key), topics=topics[start:start+24], files=files[start:start+24],
                topic_count=len(topics), file_count=len(files), more=bool(automatic and automatic.get("more")) or len(indexed)>24 or max(len(topics),len(files))>start+24)


def expire(jid):
    with _lock:
        job = _jobs.get(jid)
        if not job:
            return
        remaining = 900 - (monotonic() - job['last'])
        if remaining <= 0 and job['future'].done():
            del _jobs[jid]
            return
        timer = Timer(max(10, remaining), expire, args=(jid,))
        timer.daemon = True
        timer.start()


def submit(runtime, key, allowed, topic, semantic=False, organize=False):
    with _lock:
        for jid, job in list(_jobs.items()):
            if job['future'].done() and monotonic()-job['last'] > 900:
                del _jobs[jid]
        for jid, job in list(_jobs.items()):
            if job['key'] == key and job['semantic'] == semantic:
                if job['future'].done():
                    del _jobs[jid]
                elif organize == job['organize'] and topic == job['topic'] and allowed == job['allowed'] and not job['cancel'].is_set():
                    job['last'] = monotonic()
                    return jid
                else:
                    raise HTTPException(409, "Another trace is running. Wait for it to finish.")
        if len(_jobs) >= 6:
            finished = [jid for jid, job in _jobs.items() if job['future'].done()]
            if finished:
                del _jobs[min(finished, key=lambda jid: _jobs[jid]['last'])]
        if len(_jobs) >= 6:
            raise HTTPException(429, "Library is busy. Try again in a few minutes.")
        jid = uuid4().hex
        job = dict(key=key, organize=organize, semantic=semantic, topic=topic, last=monotonic(), allowed=allowed, scanned=0)
        tags = marks(runtime,key,topic)
        job['cancel'] = Event()

        def progress(n):
            job['scanned'] = n
            if job['cancel'].is_set():
                raise InterruptedError('Trace stopped')

        pool = _semantic_pool if semantic else _pool
        def run():
            if organize:
                names = [g['query'].lower() for g in knowledge.catalog(runtime,key[1],allowed)
                         if not g['file']]
                previous = set(topic_catalog.recent(runtime,key,allowed,limit=-1))
                names = [name for name in names if name not in previous]
                return topic_catalog.organize(runtime,key,allowed,names,progress)
            revision=topic_catalog.current_revision(runtime,key[1])
            result=knowledge.scan(runtime,key[1],topic,allowed,progress,semantic,tags)
            if not job['cancel'].is_set() and not result.get('catalog_error'):
                topic_catalog.remember(runtime,key,allowed,topic,result,revision)
            for e in result['events'] + result.get('candidates',[]):
                e.pop('body_hash',None)
            return result

        job['future'] = pool.submit(run)
        # Allow a reader to return after a long first index, even if the tab closed.
        def completed(_):
            job['last'] = monotonic()
        job['future'].add_done_callback(completed)
        _jobs[jid] = job
    expire(jid)
    return jid


@router.post("")
def trace(body: RequestView, session=Depends(require_authenticated), runtime=Depends(get_runtime)):
    key, allowed = scope(runtime,session,body.project)
    if not body.job:
        if body.mode == 'organize':
            return dict(job=submit(runtime,key,allowed,'',organize=True),running=True,scanned=0)
        try:
            topic = ' | '.join(knowledge.terms_for(body.query))
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
        if body.mode == 'cards':
            if body.module and body.module not in topic_catalog.MODULES:
                raise HTTPException(422,'Unknown module')
            if body.cue and body.cue not in topic_catalog.GROUPS:
                raise HTTPException(422,'Unknown topic group')
            try:
                cards=topic_catalog.page(runtime,key,allowed,topic,marks(runtime,key,topic),
                                         group=body.cue,offset=body.offset,platform=body.platform,
                                         module=body.module,folder=body.folder,chronological=body.chronological)
                if body.change:
                    if body.change not in (*topic_catalog.GROUPS,'clear') or not body.mid or not cards or not any(
                            r['cid']==body.cid and r['mid']==body.mid for r in cards['items']):
                        raise HTTPException(422,'Select a visible passage before changing its label')
                    marks(runtime,key,topic,(body.cid,body.mid,body.change))
                    return dict(updated=True)
            except (sqlite3.Error,OSError):
                logging.exception('Index unavailable. Use the full trace.')
                cards=None
            return dict(cards=cards)
        return dict(job=submit(runtime,key,allowed,topic,body.semantic), running=True, scanned=0)
    with _lock:
        job = _jobs.get(body.job)
        if not job or job['key'] != key or job['allowed'] != allowed or (job['future'].done() and monotonic()-job['last'] > 900):
            raise HTTPException(404,"This view expired or the project changed. Trace it again.")
        job['last'] = monotonic()
    if body.change=='stop':
        job['cancel'].set()
        job['future'].cancel()
        return dict(stopped=True)
    if job['cancel'].is_set():
        raise HTTPException(409,"Trace stopped. Run it again to use the cached work.")
    if not job['future'].done():
        return dict(running=True, queued=not job['future'].running(), scanned=job['scanned'])
    try:
        data = job['future'].result()
    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc).startswith('Over 20,000'):
            raise HTTPException(422,str(exc)) from None
        if isinstance(exc,(ImportError,FileNotFoundError)) and job['semantic']:
            raise HTTPException(503,"Local semantic encoder missing. Use Trace topic for exact matches.") from None
        raise HTTPException(503,"Trace failed. No partial results shown. Retry the search.") from None
    if job['organize']:
        return dict(running=False,**data)
    topic = job['topic']
    candidates = data.get('candidates', [])
    def identity(e):
        return knowledge.link_identity(e['mid'],e['snippet'])

    change = None
    if body.change:
        if body.change in ('saved','unsave'):
            change = ('','',body.change)
        elif body.change in ('link','unlink'):
            candidate = next((e for e in candidates if e['cid']==body.cid and e['mid']==body.mid),None)
            if not candidate:
                raise HTTPException(422,'Select a suggested passage')
            change = (body.cid,'',identity(candidate) if body.change=='link' else 'restore')
        elif body.change in ('separate','restore','continues','revises','contradicts','implements',
                             'quotes',*topic_catalog.GROUPS,'clear') and any(
                e['cid']==body.cid and e['mid']==body.mid for e in data['events'] + candidates):
            change = (body.cid,'' if body.change in ('separate','restore') else body.mid,body.change)
        else:
            raise HTTPException(422,"Unknown link or action")
    tags = marks(runtime,key,topic,change)
    rows, counts, platforms, roles = [], Counter(), {}, set()
    undated = repeats = 0
    categories = Counter()
    highlights = {}
    visible = defaultdict(set)
    hidden = {cid for (cid,mid),label in tags.items() if label=='separate'}
    inferred = [dict(e,confirmed=tags.get((e['cid'],''))==identity(e)) for e in candidates]
    suggestions = [e for e in inferred if not e['confirmed'] and e['cid'] not in hidden] if 'index' in data else []
    weaker = sum(1 for e in suggestions if e.get('exploratory'))
    if not body.broader:
        suggestions = [e for e in suggestions if not e.get('exploratory')]
    linked = [e for e in inferred if e['confirmed']]
    if body.mode == 'neighbors':
        visible_data = dict(data, candidates=linked + suggestions)
        return dict(items=knowledge.neighbors(visible_data,topic,tags,body.cid,body.mid))
    if body.mode == 'related':
        pool = suggestions
    elif body.mode == 'linked':
        pool = linked
    elif body.mode == 'separate':
        pool = data['events'] + inferred
    else:
        pool = data['events'] + linked
        if linked:
            pool.sort(key=lambda e:(e['date'] or '9999Z',e['cid'],e['ordinal']))
    for e in pool:
        cid = e['cid']
        platforms.setdefault(e['platform'],set()).add(cid)
        roles.add(e['role'])
        label = tags.get((cid,e['mid']),'')
        if (cid in hidden) != (body.mode == 'separate'):
            continue
        if body.role and e['role'] != body.role:
            continue
        if body.hide_repeats and e['repeat']:
            continue
        if body.mode == 'marked' and label in ('','clear','restore'):
            continue
        categories.update(e.get('cues',[]))
        if body.cue and body.cue not in e.get('cues',[]):
            continue
        visible[e['platform']].add(cid)
        if body.platform and e['platform'] != body.platform:
            continue
        if e['date'] and body.mode != 'related':
            if e['role'] in ('user','human'):
                highlights.setdefault('Earliest dated user match', e)
            highlights['Latest dated match'] = e
            if label in ('decision','question','revises','contradicts'):
                title = {'revises':'revision','contradicts':'contradiction'}.get(label,label)
                highlights['Latest labeled '+title] = e
        undated += int(not e['date'])
        repeats += int(e['repeat'])
        counts[cid] += 1
        if counts[cid]>1 and body.mode in ('threads','separate'):
            continue
        rows.append((e,label))
    if body.mode == 'brief':
        history = knowledge.history(rows)
        rows = [(dict(x['passage'],section=x['category'],personal=x['personal']),
                 x['category'] if x['personal'] else '') for x in history]
    return dict(running=False, catalog_error=data.get('catalog_error',False), categories=dict(categories), semantic='index' in data, index=data.get('index',{}),
                suggested=len(suggestions), weaker=weaker, linked=len(linked), highlights=highlights, distribution={k:len(v) for k,v in visible.items()}, topic=topic, scanned=data['scanned'], matches=sum(counts.values()),
                threads=len(counts), undated=undated, repeats=repeats, total=len(rows), saved=tags.get(('',''))=='saved',
                platforms={p:len(ids) for p,ids in platforms.items()}, roles=sorted(roles),
                items=[dict(e,label=label,occurrences=counts[e['cid']]) for e,label in rows[body.offset:body.offset+20]])

@router.post('/explore')
def explore(body: RequestView, session=Depends(require_authenticated), runtime=Depends(get_runtime)):
    from scia_api import evidence
    _, allowed = scope(runtime, session, body.project)
    if body.module and body.module not in (*evidence.RULES,'unassigned'):
        raise HTTPException(422,'Unknown module')
    if body.query.strip():
        try:
            evidence.phrase(body.query)
        except ValueError as error:
            raise HTTPException(422,str(error)) from error
    try:
        data = evidence.explorer(runtime,session.workspace_id,allowed,body)
        worker = getattr(runtime,'import_organizer',None)
        if not data['ready'] and worker:
            state = worker.evidence_status.get(session.workspace_id,{})
            data['progress'] = state if allowed is None else {'state':state.get('state')}
        return data
    except (OSError,sqlite3.Error,ImportError,ValueError) as error:
        logging.exception('Evidence explorer unavailable')
        raise HTTPException(503,'Index unavailable. Your original conversations remain in Library.') from error

