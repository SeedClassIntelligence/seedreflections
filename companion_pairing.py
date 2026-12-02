"""One-time device pairing and revocable companion identity.

A device token identifies a paired local companion. It grants no archive or job
access by itself; API handlers must authorize each operation separately.
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("SEED_REFLECTIONS_DATA_DIR", ROOT / "data")) / "companion_pairing.db"
PAIR_SECONDS = 600
DEVICE_SECONDS = 30 * 24 * 3600
MAX_ACTIVE_DEVICES = 5
MAX_PENDING_CODES = 3
CODE_PREFIX = "srpair_"
TOKEN_PREFIX = "srdevice_"


def _digest(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS companion_pair_requests(
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            code_digest TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL, claimed_at INTEGER, device_id TEXT);
        CREATE INDEX IF NOT EXISTS companion_pair_requests_owner
            ON companion_pair_requests(workspace_id, owner_id, expires_at);
        CREATE TABLE IF NOT EXISTS companion_devices(
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, owner_id TEXT NOT NULL,
            name TEXT NOT NULL, token_digest TEXT NOT NULL UNIQUE,
            created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
            revoked_at INTEGER, last_seen_at INTEGER);
        CREATE INDEX IF NOT EXISTS companion_devices_owner
            ON companion_devices(workspace_id, owner_id, expires_at);
    """)
    return db


def create_request(workspace_id, owner_id):
    if not all(isinstance(value, str) and value.strip() and len(value) <= 200
               for value in (workspace_id, owner_id)):
        raise ValueError("Workspace and owner are required")
    now = int(time.time())
    code = CODE_PREFIX + secrets.token_urlsafe(24)
    request_id = secrets.token_hex(12)
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        pending = db.execute("""SELECT COUNT(*) FROM companion_pair_requests
            WHERE workspace_id=? AND owner_id=? AND claimed_at IS NULL AND expires_at>?""",
            (workspace_id, owner_id, now)).fetchone()[0]
        if pending >= MAX_PENDING_CODES:
            raise ValueError("Too many pending companion pairing requests")
        db.execute("""INSERT INTO companion_pair_requests
            (id,workspace_id,owner_id,code_digest,created_at,expires_at)
            VALUES(?,?,?,?,?,?)""", (request_id, workspace_id, owner_id, _digest(code), now, now + PAIR_SECONDS))
    return {"id": request_id, "code": code, "expires_at": now + PAIR_SECONDS}


def cancel_request(workspace_id, owner_id, request_id):
    """Withdraw an unused pairing invitation without touching another owner."""
    now = int(time.time())
    with closing(_connect()) as db, db:
        return db.execute("""UPDATE companion_pair_requests SET expires_at=? WHERE id=?
            AND workspace_id=? AND owner_id=? AND claimed_at IS NULL AND expires_at>?""",
            (now, request_id, workspace_id, owner_id, now)).rowcount == 1


def claim(code, name):
    """Exchange a single-use code for a device token, shown only in this return."""
    if (not isinstance(code, str) or not code.startswith(CODE_PREFIX) or len(code) > 100 or
            not isinstance(name, str) or not name.strip() or len(name.strip()) > 80):
        return None
    now = int(time.time())
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM companion_pair_requests WHERE code_digest=?",
                         (_digest(code),)).fetchone()
        if not row or not hmac.compare_digest(row["code_digest"], _digest(code)) or \
                row["claimed_at"] is not None or row["expires_at"] <= now:
            return None
        active = db.execute("""SELECT COUNT(*) FROM companion_devices WHERE workspace_id=?
            AND owner_id=? AND revoked_at IS NULL AND expires_at>?""",
            (row["workspace_id"], row["owner_id"], now)).fetchone()[0]
        if active >= MAX_ACTIVE_DEVICES:
            return None
        device_id = secrets.token_hex(12)
        db.execute("""INSERT INTO companion_devices
            (id,workspace_id,owner_id,name,token_digest,created_at,expires_at)
            VALUES(?,?,?,?,?,?,?)""", (device_id, row["workspace_id"], row["owner_id"],
                                      name.strip(), _digest(token), now, now + DEVICE_SECONDS))
        db.execute("UPDATE companion_pair_requests SET claimed_at=?, device_id=? WHERE id=?",
                   (now, device_id, row["id"]))
    return {"device_id": device_id, "workspace_id": row["workspace_id"],
            "owner_id": row["owner_id"], "token": token, "expires_at": now + DEVICE_SECONDS}


def verify(token):
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX) or len(token) > 120:
        return None
    digest, now = _digest(token), int(time.time())
    with closing(_connect()) as db, db:
        row = db.execute("SELECT * FROM companion_devices WHERE token_digest=?", (digest,)).fetchone()
        if not row or not hmac.compare_digest(row["token_digest"], digest) or \
                row["revoked_at"] is not None or row["expires_at"] <= now:
            return None
        db.execute("UPDATE companion_devices SET last_seen_at=? WHERE id=?", (now, row["id"]))
    return {"id": row["id"], "workspace_id": row["workspace_id"], "owner_id": row["owner_id"]}


def list_devices(workspace_id, owner_id):
    with closing(_connect()) as db:
        rows = db.execute("""SELECT id,name,created_at,expires_at,revoked_at,last_seen_at
            FROM companion_devices WHERE workspace_id=? AND owner_id=? ORDER BY created_at DESC""",
            (workspace_id, owner_id)).fetchall()
    return [dict(row) for row in rows]


def active_device(workspace_id, owner_id, device_id):
    now = int(time.time())
    with closing(_connect()) as db:
        row = db.execute("""SELECT id,name,expires_at FROM companion_devices WHERE id=?
            AND workspace_id=? AND owner_id=? AND revoked_at IS NULL AND expires_at>?""",
            (device_id, workspace_id, owner_id, now)).fetchone()
    return dict(row) if row else None


def revoke(workspace_id, owner_id, device_id):
    with closing(_connect()) as db, db:
        return db.execute("""UPDATE companion_devices SET revoked_at=? WHERE id=?
            AND workspace_id=? AND owner_id=? AND revoked_at IS NULL""",
            (int(time.time()), device_id, workspace_id, owner_id)).rowcount == 1
