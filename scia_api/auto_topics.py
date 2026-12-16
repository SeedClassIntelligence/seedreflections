"""Local topic maintenance for committed imports. No model calls or writes to sources."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
from threading import Event, Lock, Thread

from scia_api import knowledge, topic_catalog as catalog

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
        if details:
            result['inventory'] = json.loads(row['inventory'])
        return result


def _drop(db, tid):
    # Only disposable automatic addresses. Personal topics, marks and sources live elsewhere.
    db.execute('DELETE FROM cards WHERE topic_id=?', (tid,))
    db.execute('DELETE FROM topic_stamps WHERE topic_id=?', (tid,))
    db.execute('DELETE FROM topics WHERE id=?', (tid,))


def _publish(db, ws, revision, before, current, names, batches, changed, scanned, skipped):
    shared = catalog.workspace_owner(ws)
    prior = db.execute('SELECT revision FROM automatic WHERE owner=?', (shared,)).fetchone()
    if (prior[0] if prior else None) != before.get('revision'):
        raise InterruptedError('Another organizer already advanced this workspace')
    built = datetime.now(timezone.utc).isoformat(timespec='seconds')
    old = dict(db.execute('SELECT topic,id FROM topics WHERE owner=?', (shared,)))
    # A new name needs history. An established name only needs updated conversations.
    for topic, tid in old.items():
        if topic not in names or topic in skipped:
            _drop(db, tid)
        elif changed:
            db.execute("""DELETE FROM cards WHERE topic_id=? AND cid IN
                        (SELECT value FROM json_each(?))""", (tid,json.dumps(sorted(changed))))
    total = 0
    indexed = []
    for topic in names:
        if topic in skipped:
            continue
        tid = old.get(topic)
        rows = batches.get(topic, {})
        kept = db.execute('SELECT count(*) FROM cards WHERE topic_id=?', (tid,)).fetchone()[0]
        count = kept + len(rows)
        if not count or count > 20000:
            if count:
                skipped.append(topic)
            if tid:
                _drop(db, tid)
            continue
        if not tid:
            tid = db.execute('INSERT INTO topics(owner,topic,access,built) VALUES(?,?,?,?)',
                             (shared,topic,catalog.access(None),built)).lastrowid
        else:
            db.execute('UPDATE topics SET built=? WHERE id=?', (built,tid))
        db.execute('INSERT OR REPLACE INTO topic_stamps VALUES(?,?)', (tid,revision))
        catalog.insert_cards(db, tid, rows.values(), compact=True)
        if rows or changed:
            # Only digests and positions are read here, never the historical message bodies.
            seen = set()
            updates = []
            for digest,cid,mid,repeat in db.execute("""SELECT digest,cid,mid,repeated FROM cards
                    WHERE topic_id=? ORDER BY recorded='',recorded,cid,ordinal,mid""", (tid,)):
                if repeat != (digest in seen):
                    updates.append((int(digest in seen),tid,cid,mid))
                seen.add(digest)
            db.executemany('UPDATE cards SET repeated=? WHERE topic_id=? AND cid=? AND mid=?', updates)
        total += count
        indexed.append(topic)
    report = dict(topics=indexed, skipped=skipped, names=names, addresses=total,
                  scanned=scanned, changed=len(changed), threads=len(current))
    db.execute('INSERT OR REPLACE INTO automatic VALUES(?,?,?,?,?)',
               (shared,revision,built,json.dumps(current),json.dumps(report)))
    return report


def refresh(runtime, ws, revision, progress=None):
    before = state(runtime, ws, details=True)
    if before.get('revision') == revision:
        return None
    current = inventory(runtime, ws)
    prior = before.get('inventory', {})
    changed = {cid for cid in prior.keys() | current.keys() if prior.get(cid) != current.get(cid)}
    groups = knowledge.catalog(runtime, ws, include_single_app=True)
    names = [g['query'].lower() for g in groups if not g['file']][:12]
    # A previously oversized term must not force another full read on every sync.
    previous = set(before.get('names', ()))
    oversized = [name for name in names if name in before.get('skipped', ())]
    new = [name for name in names if name not in previous]
    existing = [name for name in names if name in previous and name not in oversized]
    batches, scanned, skipped = catalog.collect(runtime, ws, None, new, progress, compact=True)
    skipped.extend(oversized)
    if changed and existing:
        delta, n, broad = catalog.collect(runtime, ws, changed, existing, progress, compact=True)
        batches.update(delta)
        scanned += n
        skipped.extend(broad)
    if progress:
        progress(scanned)
    # Keep work under the revision it started with even if another import arrived.
    # Readers require the current revision. The next pass catches up by delta.
    with catalog.connect(runtime, True) as db:
        report = _publish(db,ws,revision,before,current,names,batches,changed,scanned,skipped)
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

    def _progress(self, _):
        if self.stop.is_set():
            raise InterruptedError('Stopping organizer')

    def reconcile(self):
        for ws,revision in catalog.import_revisions(self.runtime).items():
            if self.stop.is_set():
                break
            try:
                if state(self.runtime, ws).get('revision') != revision:
                    self._set(ws, 'organizing')
                    refresh(self.runtime, ws, revision, self._progress)
                self._set(ws, 'ready')
            except InterruptedError:
                self._set(ws, 'waiting')
            except Exception:
                self._set(ws, 'retrying')
                LOG.exception('Automatic topics delayed. Will retry without changing the archive.')

    def _run(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.reconcile()
            except Exception:
                LOG.exception('Could not check for committed imports. Will retry.')
            self.wake.wait(self.interval)
