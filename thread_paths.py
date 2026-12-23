"""Non-destructive branch index for imported conversation trees."""
import json


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS thread_paths(
        workspace_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
        graph TEXT NOT NULL, PRIMARY KEY(workspace_id,conversation_id))""")
    watch_evidence(db, 'thread_paths')


def watch_evidence(db, table):
    """Record changes that arrive after import, without copying source content."""
    if table not in ('thread_paths', 'work_package_attachments'):
        raise ValueError('Unknown evidence source')
    db.execute("""CREATE TABLE IF NOT EXISTS evidence_versions(
        workspace_id TEXT NOT NULL, conversation_id TEXT NOT NULL, version INTEGER NOT NULL,
        PRIMARY KEY(workspace_id,conversation_id)) WITHOUT ROWID""")
    for event, ref in [('INSERT','NEW'),('UPDATE','NEW'),('DELETE','OLD')]:
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS notify_{table}_{event}
            AFTER {event} ON {table} BEGIN
            INSERT INTO evidence_versions VALUES({ref}.workspace_id,{ref}.conversation_id,1)
            ON CONFLICT(workspace_id,conversation_id) DO UPDATE SET version=version+1;
            END""")


def tree_source(raw):
    """Preserve Claude UUID edges including empty intervening turns and absent ancestors."""
    items = raw.get("chat_messages")
    if isinstance(raw.get("mapping"), dict) or not isinstance(items, list):
        return raw
    mapping = {}
    for item in items:
        if not isinstance(item, dict):
            return raw
        key = item.get("id") or item.get("uuid")
        parent = item.get("parent_source_id") or item.get("parent_message_uuid")
        if not isinstance(key, str) or not key or key in mapping or (parent and not isinstance(parent, str)):
            return raw
        mapping[key] = {"parent": parent or None, "message": item}
    if not any(n["parent"] for n in mapping.values()):
        return raw
    missing = {n["parent"] for n in mapping.values() if n["parent"]} - mapping.keys()
    for key in missing:
        mapping[key] = {"parent": None}
    return dict(mapping=mapping, current_node=raw.get("current_leaf_message_uuid"),
                absent_parents=len(missing))


def record(db, workspace, cid, raw, messages):
    db.execute("DELETE FROM thread_paths WHERE workspace_id=? AND conversation_id=?", (workspace, cid))
    raw = tree_source(raw)
    mapping = raw.get("mapping")
    if not isinstance(mapping, dict) or not mapping:
        return
    parents = {key: node.get("parent") for key, node in mapping.items() if isinstance(node, dict)}
    if not parents or not any(p is not None for p in parents.values()):
        return
    bad = any(p is not None and (not isinstance(p, str) or p not in parents) for p in parents.values())
    tips = sorted(parents.keys() - {p for p in parents.values() if isinstance(p, str)})
    current = raw.get("current_node")
    if not isinstance(current, str) or current not in parents:
        current = None
    # Without a recorded path, preserve the historical view and disclose ambiguity.
    if not current and len(tips) == 1 and not bad:
        current = tips[0]
    visited = set()
    for key in parents:
        trail = set()
        while isinstance(key, str) and key in parents and key not in visited:
            if key in trail:
                bad = True
                break
            trail.add(key)
            key = parents[key]
        visited.update(trail)
    ordinals = {m.get("node_id") or m["source_id"]: m["ordinal"] for m in messages}
    graph = dict(parents=parents, tips=tips, current=current, ordinals=ordinals, bad=bad, absent_parents=raw.get("absent_parents", 0))
    db.execute("INSERT INTO thread_paths VALUES(?,?,?)", (workspace, cid, json.dumps(graph)))


def project(db, workspace, cid, branch=None, around=None, hosted=False):
    row = db.execute("SELECT graph FROM thread_paths WHERE workspace_id=? AND conversation_id=?",
                     (workspace, cid)).fetchone()
    if not row:
        return None
    graph = json.loads(row[0])
    tips, current = graph["tips"], graph["current"]
    info = dict(options=tips, active=current, selected=None, warning=None)
    extra = graph.get("supplemental", [])
    info["_extra"] = extra
    if graph["bad"]:
        info["warning"] = "The export has broken parent links. Showing all recorded messages."
        return info, None
    if branch is None and around:
        hit = (db.execute("SELECT ordinal FROM tenant_messages WHERE workspace_id=? AND conversation_id=? AND id=?",
                          (workspace, cid, around)) if hosted else
               db.execute("SELECT ordinal FROM messages WHERE conversation_id=? AND id=?", (cid, around))).fetchone()
        if not hit:
            hit = next(((m["ordinal"],) for m in extra if m["id"] == around), None)
        if hit:
            target = next((k for k, v in graph["ordinals"].items() if v == hit[0]), None)
            node = current
            while node and node != target:
                node = graph["parents"][node]
            if target and not node:
                branch = target
                if not current:
                    info["warning"] = "Showing the path to this message. The export did not select an active branch."
    if branch is not None and branch not in graph["parents"]:
        raise ValueError("Unknown branch")
    node = branch or current
    if not node:
        info["warning"] = "No active branch was recorded. Showing all messages until you choose a branch."
        return info, None
    if graph.get("versions"):
        info["versions"] = True
        info["warning"] = "The stored message differs from the retained import. Both versions are preserved."
    if graph.get("absent_parents"):
        info["warning"] = "Some parent messages are absent from the export. Only recorded turns are shown."
    info["selected"] = node
    if current and current not in tips:
        tips.insert(0, current)
    if node not in tips:
        tips.append(node)
    order = []
    while node:
        if node in graph["ordinals"]:
            order.append(graph["ordinals"][node])
        node = graph["parents"][node]
    if not order:
        info["warning"] = "The selected path contains no readable messages."
    return info, order[::-1]


def page(db, workspace, cid, conversation, offset, limit, around, branch, hosted=False):
    projection = project(db, workspace, cid, branch, around, hosted)
    if not projection:
        return None
    info, order = projection
    extra = info.pop("_extra")
    table = "tenant_messages" if hosted else "messages"
    where = "conversation_id=?" + (" AND workspace_id=?" if hosted else "")
    args = (cid, workspace) if hosted else (cid,)
    if order is None:
        order = [r[0] for r in db.execute(f"SELECT ordinal FROM {table} WHERE {where} ORDER BY ordinal", args)]
        order.extend(m["ordinal"] for m in extra)
    off = max(0, int(offset or 0))
    if around:
        hit = db.execute(f"SELECT ordinal FROM {table} WHERE {where} AND id=?", (*args, around)).fetchone()
        if not hit:
            hit = next(((m["ordinal"],) for m in extra if m["id"] == around), None)
        if hit and hit[0] in order:
            off = max(0, order.index(hit[0]) - limit // 2)
    selected = order[off:off+limit]
    marks = ",".join("?" for _ in selected)
    rows = {r["ordinal"]: dict(r) for r in db.execute(
        f"SELECT * FROM {table} WHERE {where} AND ordinal IN ({marks})", (*args, *selected))} if selected else {}
    rows.update({m["ordinal"]: m for m in extra})
    return dict(conversation=dict(conversation), messages=[rows[i] for i in selected],
                branch=info, total_messages=len(order), offset=off, limit=limit,
                has_prev=off > 0, has_next=off + len(selected) < len(order))


def full(db, workspace, cid, conversation, rows):
    items = [dict(row) for row in rows]
    result = dict(conversation=dict(conversation), messages=items)
    projection = project(db, workspace, cid)
    if projection:
        info, order = projection
        items.extend(info.pop("_extra"))
        result["branch"] = info
        if order is not None:
            indexed = {m["ordinal"]: m for m in items}
            result["messages"] = [indexed[i] for i in order]
    return result
