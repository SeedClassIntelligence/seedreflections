"""Local topic maintenance for committed imports. No model calls or writes to sources."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import zlib
from threading import Event, Lock, Thread

from scia_api import knowledge, subject_index, topic_catalog as catalog

LOG = logging.getLogger(__name__)


def inventory(runtime, ws):
    """Only conversation metadata. Each source import changes the affected import IDs."""
    found = {}
    for store, (factory, prefix, scoped) in enumerate(knowledge.sources(runtime, ws)):
        with factory() as db:
            if prefix+'conversations' not in knowledge.tables(db):
                continue
            where = ' WHERE workspace_id=?' if scoped else ''
            for row in db.execute(f"""SELECT id,import_id,platform,title,updated_at,message_count
                                    FROM {prefix}conversations"""+where, (ws,) if scoped else ()):
                found.setdefault(row[0], []).append([store, *row[1:]])
    return {cid:sha256(json.dumps(rows).encode()).hexdigest() for cid,rows in found.items()}


def state(runtime, ws, *, details=False):
    with catalog.connect(runtime) as db:
        if db is None or 'automatic' not in knowledge.tables(db):
            return {}
        columns = '*' if details else 'revision,built,report'
        row = db.execute(f'SELECT {columns} FROM automatic WHERE owner=?',
                         (catalog.workspace_owner(ws),)).fetchone()
        if not row:
            return {}
        result = dict(json.loads(row['report']), revision=row['revision'], built=row['built'])
        if result.get('version') != subject_index.VERSION:
            result['revision']=''
        if details:
            result['inventory'] = json.loads(row['inventory'])
        return result


def _store_thread(db, shared, cid, app, turns, refs):
    tid=db.execute('INSERT INTO subject_threads(owner,cid,app,turns) VALUES(?,?,?,?)',
                   (shared,cid,app,turns)).lastrowid
    db.executemany("INSERT INTO subject_terms VALUES(?,?,?)",
                   ((name,tid,bytes.fromhex(data)) for name,data in refs.items()))


def refresh(runtime, ws, revision, progress=None):
    before = state(runtime, ws, details=True)
    if before.get('revision') == revision:
        return None
    current = inventory(runtime, ws)
    prior = before.get('inventory', {}) if before.get('revision') else {}
    changed = {cid for cid in prior.keys() | current.keys() if prior.get(cid) != current.get(cid)}
    shared = catalog.workspace_owner(ws)
    # No writer lock on the catalog during the potentially long source read.
    staged=[]
    scanned=0
    for cid,app,turns,refs,n in subject_index.stage(runtime,ws,changed,progress):
        staged.append((cid,app,turns,zlib.compress(json.dumps(
            {k:v.hex() for k,v in refs.items()}).encode(),1)))
        scanned+=n
    if progress:
        progress(scanned)
    built = datetime.now(timezone.utc).isoformat(timespec='seconds')
    with catalog.connect(runtime, True) as db:
        old=db.execute('SELECT built FROM automatic WHERE owner=?',(shared,)).fetchone()
        if (old[0] if old else None)!=before.get('built'):
            raise InterruptedError('Concurrent update')
        # Retire only the previous automatic cache. Personal indexes and marks
        # are stored under separate owners and are never rewritten here.
        if not before.get('revision'):
            for table in ('cards','topic_stamps'):
                db.execute(f'DELETE FROM {table} WHERE topic_id IN (SELECT id FROM topics WHERE owner=?)',(shared,))
            db.execute('DELETE FROM topics WHERE owner=?',(shared,))
            changed.update(r[0] for r in db.execute('SELECT cid FROM subject_threads WHERE owner=?',(shared,)))
        for cid in changed:
            db.execute('DELETE FROM subject_terms WHERE tid IN (SELECT tid FROM subject_threads WHERE owner=? AND cid=?)',(shared,cid))
            db.execute('DELETE FROM subject_threads WHERE owner=? AND cid=?',(shared,cid))
        for cid,app,turns,refs in staged:
            _store_thread(db,shared,cid,app,turns,json.loads(zlib.decompress(refs)))
        addresses,subjects=subject_index.rank_directory(db,shared)
        report=dict(version=subject_index.VERSION,subject_count=subjects,
                    addresses=addresses,scanned=scanned,
                    changed=len(changed),threads=len(current))
        db.execute('INSERT OR REPLACE INTO automatic VALUES(?,?,?,?,?)',
                   (shared,revision,built,json.dumps(current),json.dumps(report)))
    if catalog.current_revision(runtime, ws) != revision:
        raise InterruptedError('Import changed while organizing')
    return report


class ImportOrganizer:
    """One worker per app. Reconcile missed imports on startup and between notifications."""
    def __init__(self, runtime, interval=30):
        self.runtime = runtime
        self.interval = interval
        self.wake = Event()
        self.stop = Event()
        self.lock = Lock()
        self.statuses = {}
        self.progress = {}
        self.evidence_status = {}
        self.thread = Thread(target=self._run, name='library-imports', daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join()

    def status(self, ws):
        with self.lock:
            return self.statuses.get(ws, 'waiting')

    def _set(self, ws, status):
        with self.lock:
            self.statuses[ws] = status

    def records_checked(self, ws):
        with self.lock:
            return self.progress.get(ws, 0)

    def _progress(self, ws, n):
        with self.lock:
            self.progress[ws] = n
        if self.stop.is_set():
            raise InterruptedError('Stopping organizer')

    def reconcile(self):
        for ws,revision in catalog.import_revisions(self.runtime).items():
            if self.stop.is_set():
                break
            try:
                if state(self.runtime, ws).get('revision') != revision:
                    self._set(ws, 'organizing')
                    self._progress(ws,0)
                    refresh(self.runtime, ws, revision, lambda n:self._progress(ws,n))
                self._set(ws, 'ready')
            except InterruptedError:
                self._set(ws, 'waiting')
            except Exception:
                self._set(ws, 'retrying')
                LOG.exception('Automatic topics delayed. Will retry without changing the archive.')
            if self.stop.is_set():
                break
            try:
                from scia_api import evidence
                self._evidence(ws,evidence.source_revision(self.runtime,ws,revision))
            except InterruptedError:
                self.evidence_status[ws] = dict(state='waiting')
            except Exception:
                self.evidence_status[ws] = dict(state='retrying')
                LOG.exception('Evidence index delayed. Source records are unaffected.')

    def _evidence(self, ws, revision):
        from scia_api import evidence
        from scia_api.semantic_model import Encoder, REVISION, directory, FILES
        model_ready = all((directory()/file).is_file() for file in FILES)
        resume = False
        if evidence.location(self.runtime,ws).is_file():
            with evidence.connect(self.runtime,ws) as db:
                if 'meta' in knowledge.tables(db):
                    meta = dict(db.execute('SELECT * FROM meta'))
                    if meta.get('revision') == revision and meta.get('model')==(REVISION if model_ready else 'lexical'):
                        resume = model_ready and meta.get('vectors')=='waiting'
                        if not resume and meta.get('vectors'):
                            self.evidence_status[ws] = dict(state='ready')
                            return
        encoder = None
        if model_ready:
            try:
                encoder = Encoder()
            except (OSError,ValueError,ImportError):
                LOG.warning('Local model unavailable. Retaining lexical search.',exc_info=True)
        def progress(done,total):
            if self.stop.is_set():
                raise InterruptedError('Stopping evidence worker')
            self.evidence_status[ws] = dict(state='indexing',done=done,total=total)
        if not resume:
            evidence.build(self.runtime,ws,revision,encoder,progress,defer_vectors=True)
        if encoder:
            from time import monotonic
            deadline = monotonic()+20
            def on_vector(done,total):
                if self.stop.is_set() or self.wake.is_set() or monotonic()>deadline:
                    self.wake.set()
                    raise InterruptedError('Yielding to import notifications')
                self.evidence_status[ws] = dict(state='embedding',done=done,total=total)
            evidence.finish_vectors(self.runtime,ws,revision,encoder,on_vector)
        self.evidence_status[ws] = dict(state='ready')

    def _run(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.reconcile()
            except Exception:
                LOG.exception('Could not check for committed imports. Will retry.')
            self.wake.wait(self.interval)
