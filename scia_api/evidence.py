"""Workspace-local derived index. No message bodies stored in the search database."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import json
import re
import sqlite3

from scia_api import knowledge
from scia_api.evidence_source import read_thread

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS threads(
 tid INTEGER PRIMARY KEY, store INTEGER, cid TEXT, title TEXT, app TEXT,
 stamp TEXT, receipt TEXT, UNIQUE(store,cid));
CREATE TABLE IF NOT EXISTS passages(
 pid INTEGER PRIMARY KEY, tid INTEGER, mid TEXT, ordinal INTEGER, role TEXT,
 recorded TEXT, branch TEXT, parent TEXT, kind TEXT, digest BLOB);
CREATE INDEX IF NOT EXISTS by_thread ON passages(tid);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(body,content='',contentless_delete=1);
"""


def location(runtime, ws):
    if not ws:
        raise ValueError('Workspace required')
    source = Path(runtime.repo.db.db_path)
    key = sha256(json.dumps([source.name, ws]).encode()).hexdigest()
    return source.parent / 'evidence-v1' / (key + '.sqlite3')


@contextmanager
def connect(runtime, ws, write=False):
    path = location(runtime, ws)
    if write:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path.resolve().as_uri() + ('?mode=rwc' if write else '?mode=ro'),
                         timeout=5, uri=True)
    db.row_factory = sqlite3.Row
    try:
        if write:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)
        else:
            db.execute('BEGIN')
        yield db
    finally:
        db.close()


def replace(db, store, cid, title, app, stamp, receipt, items):
    """Caller owns transaction. Replace only derived pointers and postings."""
    row = db.execute('SELECT tid FROM threads WHERE store=? AND cid=?',(store,cid)).fetchone()
    if row:
        db.execute('DELETE FROM words WHERE rowid IN (SELECT pid FROM passages WHERE tid=?)',(row[0],))
        db.execute('DELETE FROM passages WHERE tid=?',(row[0],))
        db.execute('DELETE FROM threads WHERE tid=?',(row[0],))
    if stamp is None:
        return
    tid = db.execute('INSERT INTO threads(store,cid,title,app,stamp,receipt) VALUES(?,?,?,?,?,?)',
                     (store,cid,title,app,stamp,json.dumps(receipt))).lastrowid
    for item in items:
        pid = db.execute('INSERT INTO passages VALUES(NULL,?,?,?,?,?,?,?,?,?)',
                         (tid,item.mid,item.ordinal,item.role,item.recorded,item.branch,item.parent,
                          item.kind,sha256(item.body.encode()).digest())).lastrowid
        db.execute('INSERT INTO words(rowid,body) VALUES(?,?)',(pid,item.body))


def phrase(query):
    tokens = re.findall(r'[^\W_]+', query, re.UNICODE)
    if not tokens or len(query)>610:
        raise ValueError('Enter a search term up to 610 characters')
    return '"' + ' '.join(tokens) + '"'


def filters(allowed=None, app='', role=''):
    sql = ''
    args = []
    if allowed is not None:
        sql += ' AND cid IN (SELECT value FROM json_each(?))'
        args.append(json.dumps(list(allowed)))
    if app:
        sql += ' AND app=?'
        args.append(app)
    if role == 'human':
        sql += " AND role IN ('user','owner','human')"
    elif role:
        sql += ' AND role=?'
        args.append(role)
    return sql,args


def source_body(runtime, ws, row):
    factory,prefix,scoped = list(knowledge.sources(runtime,ws))[row['store']]
    with factory() as source:
        cid,mid = row['cid'],row['mid']
        if row['kind']=='attachment':
            hit = source.execute('SELECT extracted_text FROM work_package_attachments '
                                 'WHERE workspace_id=? AND conversation_id=? AND id=?',(ws,cid,mid)).fetchone()
        elif row['kind']=='supplemental':
            hit = source.execute("""SELECT json_extract(j.value,'$.content') FROM thread_paths p,
                json_each(p.graph,'$.supplemental') j WHERE p.workspace_id=? AND p.conversation_id=?
                AND json_extract(j.value,'$.id')=?""",(ws,cid,mid)).fetchone()
        else:
            sql = f'SELECT content FROM {prefix}messages WHERE id=? AND conversation_id=?'
            hit = source.execute(sql + (' AND workspace_id=?' if scoped else ''),
                                 (mid,cid,ws) if scoped else (mid,cid)).fetchone()
    if hit and hit[0] and sha256(hit[0].encode()).digest()==row['digest']:
        return hit[0]
    return None


def search(db, runtime, ws, query, allowed=None, app='', role='', offset=0, limit=15, earliest=False):
    condition,args = filters(allowed,app,role)
    expr = phrase(query)
    sql = """ FROM words JOIN passages ON pid=words.rowid JOIN threads USING(tid)
              WHERE words MATCH ?""" + condition
    order = "recorded='',recorded,pid" if earliest else 'rank,pid'
    count,threads = db.execute('SELECT count(*),count(DISTINCT cid)'+sql,[expr,*args]).fetchone()
    result = []
    pattern = re.compile(r'[\W_]+'.join(map(re.escape,expr.strip('"').split())),re.I)
    for row in db.execute('SELECT passages.*,cid,title,app,store'+sql+' ORDER BY '+order+
                          ' LIMIT ? OFFSET ?',[expr,*args,limit,offset]):
        body = source_body(runtime,ws,row)
        if body is None:
            continue
        match = pattern.search(body)
        start = max(0,match.start()-140) if match else 0
        public = {k:row[k] for k in ('cid','mid','title','app','ordinal','role','recorded','branch','kind')}
        result.append(dict(public,snippet=body[start:start+500],offset=start))
    return dict(matches=count,threads=threads,results=result,
                stale=min(limit,max(0,count-offset))-len(result))

# Evidence tags use the existing module slugs. Multiple tags may coexist with a
# user's curated assignments. No inferred tag writes to the paid classifier.
RULES = {
    'scia': ('SCIA','SeedFlow','MIKH','Seed Class Intelligence Architecture','SeedBridge','SeedReflections','SRT1'),
    'software-and-platforms': ('database','repository','deployment','software','debugging','API endpoint','Python','TypeScript'),
    'digital-products-and-business': ('business plan','pricing','revenue','marketing','sales funnel','monetization'),
    'legal-and-litigation': ('litigation','statute','court order','lawsuit','pleading','LegalTrigger','legal motion'),
    'civic-and-reentry': ('reentry','nonprofit','housing assistance','community coalition','civic','grant proposal'),
    'healthcare-and-wellness': ('healthcare','medical','wellness','patient','diagnosis'),
    'education': ('curriculum','lesson plan','teacher','students','learning objectives'),
    'research': ('hypothesis','research paper','research study','literature review','methodology'),
    'client': ('client meeting','client proposal','customer feedback','client requirements'),
    'personal-life-and-relationships': ('my family','my spouse','my daughter','my son','personal life'),
}
SCHEMA += """
CREATE TABLE IF NOT EXISTS tags(tid INTEGER, module TEXT, pid INTEGER, hits INTEGER,
 PRIMARY KEY(tid,module)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_module ON tags(module,tid);
CREATE TRIGGER IF NOT EXISTS clear_tags AFTER DELETE ON threads
 BEGIN DELETE FROM tags WHERE tid=OLD.tid; END;
"""


def classify(db):
    """Evaluate every indexed passage. Retain an exact supporting message per edge."""
    for module, names in RULES.items():
        expr = ' OR '.join(phrase(n) for n in names)
        db.execute("""INSERT OR REPLACE INTO tags
            SELECT tid,?,min(pid),count(*) FROM words JOIN passages ON pid=words.rowid
            WHERE words MATCH ? GROUP BY tid""",(module,expr))


def catalog(db, allowed=None):
    cond,args = filters(allowed)
    counts = dict(db.execute("""SELECT coalesce(module,'unassigned'),count(DISTINCT cid)
        FROM threads LEFT JOIN tags USING(tid)
        WHERE EXISTS(SELECT 1 FROM passages p WHERE p.tid=threads.tid)""" + cond + ' GROUP BY module',args))
    threads = db.execute('SELECT count(DISTINCT cid) FROM threads WHERE 1'+cond,args).fetchone()[0]
    searchable = db.execute("""SELECT count(DISTINCT cid) FROM threads WHERE
        EXISTS(SELECT 1 FROM passages p WHERE p.tid=threads.tid)"""+cond,args).fetchone()[0]
    return dict(threads=threads, searchable=searchable, empty=threads-searchable,
                modules=counts, method='local phrase matches')


def neighborhood(db, allowed=None, module='', query='', app='', role='', offset=0, limit=15,
                 subjects=None):
    """Project an evidence-backed graph. Shared mentions never imply shared authorship."""
    cond,args = filters(allowed,app,role)
    if module=='unassigned':
        cond += ' AND NOT EXISTS(SELECT 1 FROM tags t WHERE t.tid=threads.tid)'
    elif module and not query and not role:
        cond += ' AND pid IN (SELECT pid FROM tags WHERE module=?)'
        args.append(module)
    elif module:
        cond += ' AND EXISTS(SELECT 1 FROM tags t WHERE t.tid=threads.tid AND t.module=?)'
        args.append(module)
    join = ''
    if query:
        join = ' JOIN words ON words.rowid=pid'
        cond += ' AND words MATCH ?'
        args.append(phrase(query))
    scope = ('WITH hits AS (SELECT tid,cid,app,min(pid) AS anchor,count(*) AS n '
             'FROM threads JOIN passages USING(tid)' + join + ' WHERE 1'+cond+' GROUP BY tid) ')
    platforms = dict(db.execute(scope+'SELECT app,count(DISTINCT cid) FROM hits GROUP BY app',args))
    related = dict(db.execute(scope+"""SELECT module,count(DISTINCT cid) FROM hits
        JOIN tags USING(tid) GROUP BY module ORDER BY 2 DESC""",args))
    nodes = []
    for r in db.execute(scope+"""SELECT h.cid,h.app,title,h.n,mid,ordinal,branch,role,recorded,kind,pid,
        (SELECT group_concat(module) FROM tags WHERE tid=h.tid) AS labels FROM hits h
        JOIN threads ON threads.tid=h.tid JOIN passages ON pid=h.anchor
        ORDER BY h.n DESC,h.tid LIMIT ? OFFSET ?""",[*args,limit,offset]):
        nodes.append(dict(r))
    graph = dict(platforms=platforms,modules=related,nodes=nodes,relation='co-occurrence')
    if subjects:
        ids = {r[0] for r in db.execute(scope+'SELECT cid FROM hits',args)} if cond else allowed
        graph['subjects'] = subjects(ids)
    return graph


SCHEMA += """
CREATE TABLE IF NOT EXISTS embeddings(pid INTEGER, start INTEGER, vector BLOB,
 PRIMARY KEY(pid,start)) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS clear_embeddings AFTER DELETE ON passages
 BEGIN DELETE FROM embeddings WHERE pid=OLD.pid; END;
"""


def embed(db, tid, items, encoder):
    if encoder is None:
        return
    np = encoder.np
    pids = db.execute('SELECT pid FROM passages WHERE tid=? ORDER BY pid',(tid,))
    for (pid,),item in zip(pids,items,strict=True):
        for start in range(0,len(item.body),1920):
            vec = encoder.encode([item.body[start:start+2048]])[0]
            data = np.rint(vec * 127).astype(np.int8).tobytes()
            db.execute('INSERT INTO embeddings VALUES(?,?,?)',(pid,start,data))
            if start+2048 >= len(item.body):
                break


def similar(db, runtime, ws, query, encoder, allowed=None, app='', role='', limit=10, module=''):
    """Bounded memory cosine scan of persisted vectors. One suggestion per thread."""
    np = encoder.np
    q = encoder.encode([query])[0]
    cond,args = filters(allowed,app,role)
    if module=='unassigned':
        cond += ' AND NOT EXISTS(SELECT 1 FROM tags t WHERE t.tid=threads.tid)'
    elif module:
        cond += ' AND EXISTS(SELECT 1 FROM tags t WHERE t.tid=threads.tid AND t.module=?)'
        args.append(module)
    rows = db.execute("""SELECT pid,start,vector,cid FROM embeddings JOIN passages USING(pid)
        JOIN threads USING(tid) WHERE 1""" + cond,args)
    best = {}
    while batch := rows.fetchmany(1024):
        mat = np.frombuffer(b''.join(r[2] for r in batch),dtype=np.int8).reshape(-1,256).astype(np.float32)
        scores = (mat*q).sum(axis=1) / np.maximum(1,np.linalg.norm(mat,axis=1))
        for i in np.flatnonzero(scores>=0.30):
            pid,start,_,cid = batch[int(i)]
            best[cid] = max(best.get(cid,(0,0,0)),(float(scores[i]),pid,start))
    out = []
    for score,pid,start in sorted(best.values(),reverse=True)[:limit]:
        row = db.execute('SELECT * FROM passages JOIN threads USING(tid) WHERE pid=?',(pid,)).fetchone()
        body = source_body(runtime,ws,row)
        if body is not None:
            fields = {k:row[k] for k in ('cid','mid','ordinal','title','app','recorded','role','branch','kind')}
            out.append(dict(fields,score=round(score,4),offset=start,snippet=body[start:start+500],
                            relation='suggestion'))
    return out


def source_revision(runtime, ws, imported):
    """Include branch repairs and recovered files that create no new import."""
    if not imported:
        return ''
    changes = []
    for store,(factory,_,_) in enumerate(knowledge.sources(runtime,ws)):
        with factory() as source:
            if 'evidence_versions' in knowledge.tables(source):
                n = source.execute('SELECT sum(version) FROM evidence_versions WHERE workspace_id=?',
                                   (ws,)).fetchone()[0]
                if n:
                    changes.append((store,n))
    return imported if not changes else sha256(json.dumps([imported,changes]).encode()).hexdigest()


def inventory(runtime, ws):
    """Fingerprint committed thread and attachment metadata without reading bodies."""
    result = {}
    for store,(factory,prefix,scoped) in enumerate(knowledge.sources(runtime,ws)):
        with factory() as source:
            tables = knowledge.tables(source)
            if prefix+'conversations' not in tables:
                continue
            assets = {}
            versions = {}
            if 'evidence_versions' in tables:
                versions = dict(source.execute('SELECT conversation_id,version FROM evidence_versions '
                                               'WHERE workspace_id=?',(ws,)))
            if 'work_package_attachments' in tables:
                for cid,n,updated,last in source.execute("""SELECT conversation_id,count(*),max(updated_at),
                        max(rowid) FROM work_package_attachments WHERE workspace_id=? GROUP BY conversation_id""",(ws,)):
                    assets[cid] = [n,updated,last]
            where = ' WHERE workspace_id=?' if scoped else ''
            for row in source.execute(f"""SELECT id,title,platform,import_id,updated_at,message_count
                FROM {prefix}conversations"""+where,(ws,) if scoped else ()):
                cid,title,app = row[:3]
                stamp = sha256(json.dumps([list(row),assets.get(cid),versions.get(cid)]).encode()).hexdigest()
                result[store,cid] = (title,app,stamp)
    return result


def build(runtime, ws, revision, encoder=None, progress=None, *, defer_vectors=False):
    """Resumable per-thread checkpoints. Readers require the published revision."""
    from scia_api.semantic_model import REVISION
    import shutil
    sources = list(knowledge.sources(runtime,ws))
    current = inventory(runtime,ws)
    version = REVISION if encoder else 'lexical'
    with connect(runtime,ws,True) as db:
        old = dict(db.execute('SELECT * FROM meta'))
        stamps = {(s,c):v for s,c,v in db.execute('SELECT store,cid,stamp FROM threads')}
        changed = [k for k,v in current.items() if stamps.get(k)!=v[2] or old.get('model')!=version]
        with db:
            db.execute("INSERT OR REPLACE INTO meta VALUES('revision','')")
            db.execute("INSERT OR REPLACE INTO meta VALUES('model',?)",(version,))
            # Never mix model versions when resuming after a crash.
            if old.get('model')!=version:
                db.execute("UPDATE threads SET stamp=''")
            for store,cid in stamps.keys()-current.keys():
                replace(db,store,cid,'','',None,None,[])
        for n,(store,cid) in enumerate(changed):
            if progress:
                progress(n,len(changed))
            if n%20==0 and shutil.disk_usage(location(runtime,ws).parent).free < 1024**3:
                raise OSError('Less than 1 GiB free for local indexing')
            factory,prefix,scoped = sources[store]
            title,app,stamp = current[store,cid]
            with factory() as source:
                receipt,items = read_thread(source,prefix,scoped,ws,knowledge.tables(source),cid)
            with db:
                replace(db,store,cid,title,app,stamp,receipt,items)
                tid = db.execute('SELECT tid FROM threads WHERE store=? AND cid=?',(store,cid)).fetchone()[0]
                if not defer_vectors:
                    embed(db,tid,items,encoder)
        if inventory(runtime,ws)!=current:
            raise InterruptedError('Imports changed during indexing')
        with db:
            if changed or not old.get('revision'):
                classify(db)
            db.execute("INSERT OR REPLACE INTO meta VALUES('revision',?)",(revision,))
            db.execute("INSERT OR REPLACE INTO meta VALUES('vectors',?)",
                       ('waiting' if encoder and defer_vectors else 'ready' if encoder else 'off',))
        return len(changed)


def finish_vectors(runtime, ws, revision, encoder, progress):
    """Yield between threads on cancellation. No partial semantic results."""
    import shutil
    from scia_api.semantic_model import REVISION
    sources = list(knowledge.sources(runtime,ws))
    with connect(runtime,ws,True) as db:
        def check():
            meta = dict(db.execute('SELECT * FROM meta'))
            if meta.get('revision')!=revision or meta.get('model')!=REVISION:
                raise InterruptedError('The active index changed')
        check()
        pending = list(db.execute("""SELECT tid,store,cid FROM threads
            WHERE EXISTS (SELECT 1 FROM passages p WHERE p.tid=threads.tid AND
            NOT EXISTS (SELECT 1 FROM embeddings v WHERE v.pid=p.pid))"""))
        for n,(tid,store,cid) in enumerate(pending):
            progress(n,len(pending))
            if n%20==0 and shutil.disk_usage(location(runtime,ws).parent).free < 1024**3:
                raise OSError('Less than 1 GiB free for local vectors')
            factory,prefix,scoped = sources[store]
            with factory() as source:
                _,items = read_thread(source,prefix,scoped,ws,knowledge.tables(source),cid)
            with db:
                db.execute('BEGIN IMMEDIATE')
                check()
                stored = db.execute('SELECT mid,digest FROM passages WHERE tid=? ORDER BY pid',(tid,))
                if [tuple(r) for r in stored]!=[(i.mid,sha256(i.body.encode()).digest()) for i in items]:
                    raise InterruptedError('Source changed during embedding')
                embed(db,tid,items,encoder)
        with db:
            db.execute('BEGIN IMMEDIATE')
            check()
            db.execute("INSERT OR REPLACE INTO meta VALUES('vectors','ready')")


def available(db, runtime, ws):
    from scia_api.topic_catalog import current_revision
    revision = dict(db.execute('SELECT * FROM meta')).get('revision')
    return bool(revision and revision==source_revision(runtime,ws,current_revision(runtime,ws)))


def recurring(runtime, ws, ids):
    """Scope dynamic subjects to the matching set before ranking or counting."""
    from scia_api import subject_index, topic_catalog
    with topic_catalog.connect(runtime) as catalog_db:
        if catalog_db is None or 'automatic' not in knowledge.tables(catalog_db):
            return []
        shared = topic_catalog.workspace_owner(ws)
        stamp = catalog_db.execute('SELECT revision FROM automatic WHERE owner=?',(shared,)).fetchone()
        if not stamp or stamp[0]!=topic_catalog.current_revision(runtime,ws):
            return []
        return subject_index.subjects(catalog_db,shared,ids,limit=16,scope='recurring')


def explorer(runtime, ws, allowed, body):
    if not location(runtime,ws).is_file():
        return dict(ready=False)
    with connect(runtime,ws) as db:
        if not available(db,runtime,ws):
            return dict(ready=False)
        data = catalog(db,allowed)
        query = body.query.strip()
        opts = dict(allowed=allowed,app=body.platform,role=body.role,module=body.module)
        graph = neighborhood(db,query=query,offset=body.offset,limit=16,
                             subjects=lambda ids:recurring(runtime,ws,ids),**opts)
        # Resolve bodies only for the visible page. Never send unrelated thread text.
        if query or body.module or body.role=='document':
            for node in graph['nodes'][:15]:
                row = db.execute("""SELECT passages.*,store,cid FROM passages JOIN threads USING(tid)
                    WHERE pid=?""",(node['pid'],)).fetchone()
                source = source_body(runtime,ws,row) if row else None
                if source:
                    terms = [query] if query else RULES.get(body.module,[])
                    pattern = '|'.join(r'[\W_]+'.join(map(re.escape,phrase(t).strip('"').split())) for t in terms)
                    match = re.search(pattern,source,re.I) if pattern else None
                    start = max(0,match.start()-120) if match else 0
                    node.update(snippet=source[start:start+400],offset=start)
        more = len(graph['nodes'])>15
        graph['nodes'] = graph['nodes'][:15]
        suggestions = []
        vector_state = dict(db.execute('SELECT * FROM meta')).get('vectors')
        has_vectors = vector_state=='ready' and bool(db.execute('SELECT 1 FROM embeddings LIMIT 1').fetchone())
        if query and body.semantic and has_vectors:
            from scia_api.semantic_model import Encoder
            suggestions = similar(db,runtime,ws,query,Encoder(),**opts)
        return dict(ready=True,graph=graph,more=more,semantic=has_vectors,
                    vector_state=vector_state,suggestions=suggestions,**data)


def packet(runtime, ws, query, allowed, limit=8, human=False, earliest=False):
    """Bounded excerpts for search_archive. Never present a hit as verified authorship."""
    import logging
    if not query.strip() or '"' in query or not location(runtime,ws).is_file():
        return None
    try:
        with connect(runtime,ws) as db:
            if not available(db,runtime,ws):
                return None
            page = search(db,runtime,ws,query,allowed,role='human' if human else '',
                          earliest=earliest,limit=limit)
            if page['stale']:
                return None
            return dict(query=query,match_kind='token_phrase',total_matches=page['threads'],
                        matching_passages=page['matches'],showing=len(page['results']),
                        notice=('Excerpts across all branches. Cite message IDs. Speaker labels do not prove '
                                'authorship or model identity. An early mention does not prove original intent. '
                                'Check corrections and distinguish alternate or unresolved branches.'),
                        results=[dict(r,conversation_id=r['cid'],message_id=r['mid'],platform=r['app'],
                                      date=r['recorded']) for r in page['results']])
    except (OSError,sqlite3.Error,ValueError):
        logging.warning('Evidence unavailable for archive search',exc_info=True)
        return None

