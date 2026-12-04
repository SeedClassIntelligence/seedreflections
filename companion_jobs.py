"""Durable, workspace-scoped jobs for the optional local agent companion.

This store records intent and lifecycle events. It neither launches a runner nor
authorizes an action; those boundaries belong to the pairing and API layers.
"""
import json
import os
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from scia_runtime.profiles import validate_profile_and_scope
from scia_store.runner_registry import validate_runner_and_scope

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("SEED_REFLECTIONS_DATA_DIR", ROOT / "data")) / "companion_jobs.db"
MAX_PROMPT = 20000
MAX_EVENT_BYTES = 16384
TRANSITIONS = {
    "queued": frozenset({"running", "cancelled", "expired"}),
    "running": frozenset({"needs_input", "completed", "failed", "cancelled", "expired"}),
    "needs_input": frozenset({"running", "failed", "cancelled", "expired"}),
    "completed": frozenset(), "failed": frozenset(), "cancelled": frozenset(), "expired": frozenset(),
}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS companion_jobs(
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            device_id TEXT NOT NULL, seed_id TEXT, conversation_id TEXT NOT NULL, prompt TEXT NOT NULL,
            runner TEXT NOT NULL, state TEXT NOT NULL, grant_id TEXT, artifact_id TEXT,
            grant_expires_at TEXT, draft_text TEXT, source_message INTEGER, error TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            generation INTEGER NOT NULL DEFAULT 0,
            capability_scope TEXT NOT NULL DEFAULT 'archive_read_draft',
            profile_id TEXT NOT NULL DEFAULT 'archive_analyst');
        CREATE INDEX IF NOT EXISTS companion_jobs_workspace
            ON companion_jobs(workspace_id, created_at DESC);
        CREATE TABLE IF NOT EXISTS companion_job_events(
            job_id TEXT NOT NULL REFERENCES companion_jobs(id) ON DELETE CASCADE,
            sequence INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
            created_at TEXT NOT NULL, PRIMARY KEY(job_id, sequence));
        CREATE TABLE IF NOT EXISTS companion_job_reads(
            job_id TEXT NOT NULL REFERENCES companion_jobs(id) ON DELETE CASCADE,
            message_ordinal INTEGER NOT NULL, read_at TEXT NOT NULL,
            PRIMARY KEY(job_id, message_ordinal));
    """)
    cols = {row[1] for row in db.execute("PRAGMA table_info(companion_jobs)")}
    if "capability_scope" not in cols:
        db.execute("ALTER TABLE companion_jobs ADD COLUMN capability_scope TEXT NOT NULL DEFAULT 'archive_read_draft'")
    if "profile_id" not in cols:
        db.execute("ALTER TABLE companion_jobs ADD COLUMN profile_id TEXT NOT NULL DEFAULT 'archive_analyst'")
    return db


def _job(row):
    return dict(row) if row is not None else None


def create(workspace_id, owner_id, device_id, conversation_id, prompt, *, seed_id=None, runner="openmausbot", capability_scope="archive_read_draft", profile_id="archive_analyst"):
    if not all(isinstance(value, str) and value.strip() for value in
               (workspace_id, owner_id, device_id, conversation_id, prompt)):
        raise ValueError("Workspace, owner, paired device, selected conversation, and prompt are required")
    if len(prompt) > MAX_PROMPT or any(len(value) > 200 for value in
                                   (workspace_id, owner_id, device_id, conversation_id)):
        raise ValueError("Unsupported prompt or identifier size")
    runner_id, validated_scope = validate_runner_and_scope(runner, capability_scope)
    validated_profile = validate_profile_and_scope(profile_id, validated_scope)
    if seed_id is not None and (not isinstance(seed_id, str) or not seed_id.strip() or len(seed_id) > 200):
        raise ValueError("Invalid idea ID")
    now = _now()
    job = {"id": uuid.uuid4().hex, "workspace_id": workspace_id, "owner_id": owner_id,
           "device_id": device_id,
           "seed_id": seed_id, "conversation_id": conversation_id, "prompt": prompt,
           "runner": runner_id, "state": "queued", "grant_id": None, "artifact_id": None,
           "grant_expires_at": None, "draft_text": None, "source_message": None,
           "error": None, "created_at": now, "updated_at": now, "generation": 0,
           "capability_scope": validated_scope, "profile_id": validated_profile.id}
    with closing(_connect()) as db, db:
        db.execute("""INSERT INTO companion_jobs(
                       id, workspace_id, owner_id, device_id, seed_id, conversation_id,
                       prompt, runner, state, grant_id, artifact_id, grant_expires_at,
                       draft_text, source_message, error, created_at, updated_at, generation,
                       capability_scope, profile_id
                   ) VALUES(:id,:workspace_id,:owner_id,:device_id,:seed_id,
                   :conversation_id,:prompt,:runner,:state,:grant_id,:artifact_id,:grant_expires_at,:draft_text,:source_message,:error,
                   :created_at,:updated_at,:generation,:capability_scope,:profile_id)""", job)
        db.execute("INSERT INTO companion_job_events VALUES(?,?,?,?,?)",
                   (job["id"], 1, "queued", "{}", now))
    return job


def get(workspace_id, job_id):
    with closing(_connect()) as db:
        return _job(db.execute("SELECT * FROM companion_jobs WHERE id=? AND workspace_id=?",
                               (job_id, workspace_id)).fetchone())


def list_jobs(workspace_id, limit=30, *, owner_id=None):
    limit = max(1, min(int(limit), 100))
    with closing(_connect()) as db:
        if owner_id is None:
            rows = db.execute("""SELECT * FROM companion_jobs WHERE workspace_id=?
                        ORDER BY created_at DESC, id DESC LIMIT ?""", (workspace_id, limit))
        else:
            rows = db.execute("""SELECT * FROM companion_jobs WHERE workspace_id=? AND owner_id=?
                        ORDER BY created_at DESC, id DESC LIMIT ?""", (workspace_id, owner_id, limit))
        return [_job(row) for row in rows]


def next_queued(workspace_id, owner_id, device_id):
    with closing(_connect()) as db:
        return _job(db.execute("""SELECT * FROM companion_jobs WHERE workspace_id=?
            AND owner_id=? AND device_id=? AND state='queued'
            ORDER BY created_at, id LIMIT 1""", (workspace_id, owner_id, device_id)).fetchone())


def active_for_device(workspace_id, owner_id, device_id):
    with closing(_connect()) as db:
        rows = db.execute("""SELECT * FROM companion_jobs WHERE workspace_id=? AND owner_id=?
            AND device_id=? AND state IN ('queued','running','needs_input')""",
            (workspace_id, owner_id, device_id))
        return [_job(row) for row in rows]


def overdue_grants(workspace_id=None):
    now=_now()
    with closing(_connect()) as db:
        if workspace_id is None:
            rows=db.execute("""SELECT * FROM companion_jobs WHERE state IN ('running','needs_input')
                AND grant_expires_at IS NOT NULL AND grant_expires_at<=?""",(now,))
        else:
            rows=db.execute("""SELECT * FROM companion_jobs WHERE workspace_id=?
                AND state IN ('running','needs_input') AND grant_expires_at IS NOT NULL
                AND grant_expires_at<=?""",(workspace_id,now))
        return [_job(row) for row in rows]


def by_grant(workspace_id, grant_id):
    with closing(_connect()) as db:
        return _job(db.execute("""SELECT * FROM companion_jobs WHERE workspace_id=? AND grant_id=?""",
                               (workspace_id, grant_id)).fetchone())


def record_read(workspace_id, grant_id, conversation_id, ordinals):
    """Persist message numbers returned by the server's MCP read, not client claims."""
    if not isinstance(ordinals, list) or not ordinals or any(type(value) is not int or value < 0 for value in ordinals):
        return False
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT id,generation FROM companion_jobs WHERE workspace_id=? AND grant_id=?
            AND conversation_id=? AND state='running'""", (workspace_id, grant_id, conversation_id)).fetchone()
        if not row:
            return False
        latest=db.execute("""SELECT kind,payload FROM companion_job_events WHERE job_id=?
            ORDER BY sequence DESC LIMIT 1""", (row["id"],)).fetchone()
        if not latest or latest["kind"]!="permission_decision" or \
                json.loads(latest["payload"]).get("behavior")!="allow":
            return False
        now = _now()
        db.executemany("""INSERT OR IGNORE INTO companion_job_reads VALUES(?,?,?)""",
                       [(row["id"], ordinal, now) for ordinal in ordinals])
        generation=row["generation"]+1
        db.execute("UPDATE companion_jobs SET generation=?,updated_at=? WHERE id=?",
                   (generation,now,row["id"]))
        db.execute("INSERT INTO companion_job_events VALUES(?,?,?,?,?)",
                   (row["id"],generation+1,"source_read",json.dumps({"messages":ordinals}),now))
        return True


def was_read(workspace_id, job_id, ordinal):
    if type(ordinal) is not int or ordinal < 0:
        return False
    with closing(_connect()) as db:
        return db.execute("""SELECT 1 FROM companion_job_reads r JOIN companion_jobs j ON j.id=r.job_id
            WHERE j.workspace_id=? AND j.id=? AND r.message_ordinal=?""",
            (workspace_id, job_id, ordinal)).fetchone() is not None


def link_artifact(workspace_id, job_id, artifact_id):
    """Idempotently record the reviewed draft's durable artifact ID."""
    if not isinstance(artifact_id, str) or not artifact_id or len(artifact_id) > 200:
        raise ValueError("Invalid artifact ID")
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM companion_jobs WHERE id=? AND workspace_id=?",
                         (job_id, workspace_id)).fetchone()
        if not row or row["state"] != "completed" or not row["draft_text"]:
            return None
        if row["artifact_id"]:
            return _job(row) if row["artifact_id"] == artifact_id else None
        now, generation = _now(), row["generation"] + 1
        db.execute("UPDATE companion_jobs SET artifact_id=?, generation=?, updated_at=? WHERE id=?",
                   (artifact_id, generation, now, job_id))
        db.execute("INSERT INTO companion_job_events VALUES(?,?,?,?,?)",
                   (job_id, generation + 1, "draft_saved", "{}", now))
        return _job(db.execute("SELECT * FROM companion_jobs WHERE id=?", (job_id,)).fetchone())


def events(workspace_id, job_id, after=0, limit=100):
    after, limit = max(0, int(after)), max(1, min(int(limit), 200))
    with closing(_connect()) as db:
        if not db.execute("SELECT 1 FROM companion_jobs WHERE id=? AND workspace_id=?",
                          (job_id, workspace_id)).fetchone():
            return None
        rows = db.execute("""SELECT sequence,kind,payload,created_at FROM companion_job_events
                    WHERE job_id=? AND sequence>? ORDER BY sequence LIMIT ?""", (job_id, after, limit))
        return [{**dict(row), "payload": json.loads(row["payload"])} for row in rows]


def latest_event(workspace_id, job_id):
    with closing(_connect()) as db:
        row=db.execute("""SELECT e.sequence,e.kind,e.payload,e.created_at FROM companion_job_events e
            JOIN companion_jobs j ON j.id=e.job_id WHERE j.workspace_id=? AND j.id=?
            ORDER BY e.sequence DESC LIMIT 1""",(workspace_id,job_id)).fetchone()
    return ({**dict(row),"payload":json.loads(row["payload"])} if row else None)


def transition(workspace_id, job_id, expected_state, next_state, kind, payload=None,
               *, grant_id=None, artifact_id=None, grant_expires_at=None, draft_text=None, source_message=None,
               error=None, expected_generation=None):
    """Compare-and-swap one state and append its event in the same transaction.

    None means the job is missing, foreign, stale, or the transition is invalid.
    The caller must authorize the actor and validate source/activity evidence.
    """
    if next_state not in TRANSITIONS.get(expected_state, ()):
        raise ValueError("Invalid companion job transition")
    if not isinstance(kind, str) or not kind or len(kind) > 60:
        raise ValueError("Invalid event kind")
    payload = {} if payload is None else payload
    if not isinstance(payload, dict):
        raise ValueError("Event payload must be an object")
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_EVENT_BYTES:
        raise ValueError("Event payload is too large")
    if any(value is not None and (not isinstance(value, str) or len(value) > 200)
           for value in (grant_id, artifact_id, error, grant_expires_at)):
        raise ValueError("Invalid job reference or error")
    if draft_text is not None and (not isinstance(draft_text,str) or not draft_text.strip() or len(draft_text)>20000):
        raise ValueError("Invalid draft text")
    if source_message is not None and (type(source_message) is not int or source_message < 0):
        raise ValueError("Invalid source message")
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM companion_jobs WHERE id=? AND workspace_id=?",
                         (job_id, workspace_id)).fetchone()
        if not row or row["state"] != expected_state or (
                expected_generation is not None and row["generation"] != expected_generation):
            return None
        now, generation = _now(), row["generation"] + 1
        db.execute("""UPDATE companion_jobs SET state=?, updated_at=?, generation=?,
                     grant_id=COALESCE(?,grant_id), artifact_id=COALESCE(?,artifact_id),
                     grant_expires_at=COALESCE(?,grant_expires_at),
                     draft_text=COALESCE(?,draft_text), source_message=COALESCE(?,source_message),
                     error=COALESCE(?,error) WHERE id=? AND workspace_id=?""",
                   (next_state, now, generation, grant_id, artifact_id, grant_expires_at, draft_text, source_message,
                    error, job_id, workspace_id))
        db.execute("INSERT INTO companion_job_events VALUES(?,?,?,?,?)",
                   (job_id, generation + 1, kind, encoded, now))
        return _job(db.execute("SELECT * FROM companion_jobs WHERE id=?", (job_id,)).fetchone())
