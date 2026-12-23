"""Read-only adapters for the searchable archive. Preserve alternate paths and gaps."""
from dataclasses import dataclass
import json


@dataclass
class Passage:
    mid: str
    ordinal: int
    role: str
    recorded: str
    body: str
    branch: str
    parent: str = ''
    kind: str = 'message'


def paths(graph):
    if not graph:
        return {}
    parents = graph.get('parents', {})
    current = graph.get('current')
    active = set()
    node = current
    while node and node in parents and node not in active:
        active.add(node)
        node = parents[node]
    uncertain = graph.get('bad') or not current or node
    by_order = {}
    for key, ordinal in graph.get('ordinals', {}).items():
        label = 'unresolved' if uncertain or ordinal in by_order else (
            'active' if key in active else 'alternate')
        by_order[ordinal] = (label, parents.get(key) or '')
    return by_order


def read_thread(db, prefix, scoped, ws, tables, cid):
    """Return a receipt and all stored passages without trusting sequence as ancestry."""
    graph = {}
    if 'thread_paths' in tables:
        r = db.execute('SELECT graph FROM thread_paths WHERE workspace_id=? AND conversation_id=?',
                       (ws, cid)).fetchone()
        if r:
            graph = json.loads(r[0])
    labels = paths(graph)
    where = 'conversation_id=?' + (' AND workspace_id=?' if scoped else '')
    args = (cid, ws) if scoped else (cid,)
    rows = db.execute(f'SELECT id,ordinal,role,created_at,content FROM {prefix}messages '
                      f'WHERE {where} ORDER BY ordinal,id', args)
    receipt = dict(messages=0, blanks=0, gaps=0, supplemental=0, attachments=0,
                   missing_files=0, absent_parents=graph.get('absent_parents', 0),
                   broken=bool(graph.get('bad')), branches=len(graph.get('tips', [])))
    items = []

    def add(mid, ordinal, role, date, text, kind):
        state, parent = labels.get(ordinal, ('unresolved' if graph else 'linear', ''))
        if not text or not text.strip():
            receipt['blanks'] += 1
        else:
            items.append(Passage(mid, ordinal, role or 'unknown', date or '', text, state, parent, kind))

    for mid, ordinal, role, date, text in rows:
        if ordinal != receipt['messages']:
            receipt['gaps'] = 1
        receipt['messages'] += 1
        add(mid, ordinal, role, date, text, 'message')
    for m in graph.get('supplemental', []):
        receipt['supplemental'] += 1
        add(m['id'], m['ordinal'], m.get('role'), m.get('created_at'), m.get('content'), 'supplemental')
    if 'work_package_attachments' in tables:
        for fid, ordinal, date, text, status in db.execute(
                'SELECT id,message_ordinal,created_at,extracted_text,status FROM work_package_attachments '
                'WHERE workspace_id=? AND conversation_id=?', (ws, cid)):
            receipt['attachments'] += 1
            receipt['missing_files'] += status.startswith('reference_only')
            if text and text.strip():
                add(fid, ordinal, 'document', date, text, 'attachment')
    return receipt, items
