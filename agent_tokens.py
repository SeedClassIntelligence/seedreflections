"""Workspace-scoped access tokens for connecting an outside assistant (MCP).

- The token is shown once. Only its SHA-256 digest is stored, so a copy of the database
  cannot be used to connect.
- A token belongs to one workspace (taken from the signed-in session that created it) and
  can only be used on /mcp.
- Tokens default strictly to read-only (`["archive:read"]`), including all previously
  issued tokens migrated from earlier schemas. Append access (`"archive:append"`) is
  default-denied and requires an explicit opt-in when issuing a connector token.
- Companion job grants are always strictly read-only and cannot include `"archive:append"`.
- Tokens expire (90 days by default) and can be revoked at any time.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("SEED_REFLECTIONS_DATA_DIR", ROOT / "data")) / "agent_tokens.db"
PREFIX = "srm_"
MAX_ACTIVE_PER_WORKSPACE = 10
DEFAULT_DAYS = 90
DEFAULT_SCOPES = ("archive:read",)
ALLOWED_SCOPES = frozenset({"archive:read", "archive:append"})


def _normalize_scopes(scopes, *, is_companion=False):
    if scopes is None:
        return list(DEFAULT_SCOPES)
    if not isinstance(scopes, (list, tuple, set)):
        raise ValueError("scopes must be a list of scope names")
    cleaned = []
    for raw in scopes:
        if not isinstance(raw, str) or raw not in ALLOWED_SCOPES:
            raise ValueError(f"Unknown scope: {raw!r}. Allowed scopes: {', '.join(sorted(ALLOWED_SCOPES))}")
        if raw not in cleaned:
            cleaned.append(raw)
    if "archive:read" not in cleaned:
        cleaned.insert(0, "archive:read")
    if is_companion and "archive:append" in cleaned:
        raise ValueError("Companion grants are read-only and cannot include archive:append")
    return sorted(cleaned, key=lambda s: (0 if s == "archive:read" else 1, s))


def _parse_scopes(raw):
    try:
        parsed = json.loads(raw) if raw else list(DEFAULT_SCOPES)
        if isinstance(parsed, list):
            valid = [s for s in parsed if isinstance(s, str) and s in ALLOWED_SCOPES]
            if valid:
                return valid
    except Exception:
        pass
    return list(DEFAULT_SCOPES)


def _now():
    return datetime.now(timezone.utc)


def _iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS agent_tokens(
        id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL,
        digest TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
        revoked_at TEXT, last_used_at TEXT, use_count INTEGER NOT NULL DEFAULT 0,
        purpose TEXT NOT NULL DEFAULT 'connector', companion_job_id TEXT,
        scopes TEXT NOT NULL DEFAULT '["archive:read"]')""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(agent_tokens)")}
    if "purpose" not in columns:
        db.execute("ALTER TABLE agent_tokens ADD COLUMN purpose TEXT NOT NULL DEFAULT 'connector'")
    if "companion_job_id" not in columns:
        db.execute("ALTER TABLE agent_tokens ADD COLUMN companion_job_id TEXT")
    if "scopes" not in columns:
        db.execute("""ALTER TABLE agent_tokens ADD COLUMN scopes TEXT NOT NULL DEFAULT '["archive:read"]'""")
    db.commit()
    return db


def create_token(workspace_id, name, days=DEFAULT_DAYS, *, minutes=None, companion_job_id=None, scopes=None):
    if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= 60):
        raise ValueError("Short-lived agent grants must last 1 to 60 minutes")
    if companion_job_id is not None and (not isinstance(companion_job_id, str) or
            not re.fullmatch(r"[a-f0-9]{32}", companion_job_id) or minutes is None):
        raise ValueError("Companion grants require a job ID and a short lifetime")
    clean_scopes = _normalize_scopes(scopes, is_companion=bool(companion_job_id))
    name = " ".join(str(name or "").split())[:60] or "Assistant"
    with closing(_connect()) as db, db:
        active = db.execute("SELECT COUNT(*) FROM agent_tokens WHERE workspace_id=? AND revoked_at IS NULL AND expires_at>?",
                            (workspace_id, _iso(_now()))).fetchone()[0]
        if active >= MAX_ACTIVE_PER_WORKSPACE:
            raise ValueError(f"A workspace can have at most {MAX_ACTIVE_PER_WORKSPACE} active tokens. Revoke one first.")
        token = PREFIX + secrets.token_urlsafe(32)
        token_id = secrets.token_hex(8)
        created = _now()
        expires = created + (timedelta(minutes=minutes) if minutes is not None else timedelta(days=int(days)))
        db.execute("""INSERT INTO agent_tokens(id,workspace_id,name,digest,created_at,expires_at,purpose,companion_job_id,scopes)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                   (token_id, workspace_id, name, _digest(token), _iso(created), _iso(expires),
                    "companion" if companion_job_id else "connector", companion_job_id, json.dumps(clean_scopes)))
    return {"id": token_id, "name": name, "token": token, "scopes": clean_scopes,
            "created_at": _iso(created), "expires_at": _iso(expires)}


def list_tokens(workspace_id):
    with closing(_connect()) as db:
        rows = db.execute("""SELECT id,name,created_at,expires_at,revoked_at,last_used_at,use_count,scopes FROM agent_tokens
                             WHERE workspace_id=? ORDER BY created_at DESC""", (workspace_id,)).fetchall()
    now = _iso(_now())
    out = []
    for row in rows:
        item = dict(row)
        item["scopes"] = _parse_scopes(item.get("scopes"))
        item["active"] = item["revoked_at"] is None and item["expires_at"] > now
        out.append(item)
    return out


def revoke_token(workspace_id, token_id):
    with closing(_connect()) as db, db:
        cursor = db.execute("UPDATE agent_tokens SET revoked_at=? WHERE id=? AND workspace_id=? AND revoked_at IS NULL",
                            (_iso(_now()), str(token_id), workspace_id))
        return cursor.rowcount == 1


def verify(token):
    """Return {"id","workspace_id","purpose","companion_job_id","scopes"} for a valid token; otherwise None."""
    token = str(token or "")
    if not token.startswith(PREFIX) or len(token) > 200:
        return None
    digest = _digest(token)
    with closing(_connect()) as db:
        row = db.execute("SELECT * FROM agent_tokens WHERE digest=?", (digest,)).fetchone()
        if not row or not hmac.compare_digest(row["digest"], digest):
            return None
        if row["revoked_at"] is not None or row["expires_at"] <= _iso(_now()):
            return None
        db.execute("UPDATE agent_tokens SET last_used_at=?, use_count=use_count+1 WHERE id=?", (_iso(_now()), row["id"]))
    scopes = list(DEFAULT_SCOPES) if row["purpose"] == "companion" else _parse_scopes(row["scopes"])
    return {"id": row["id"], "workspace_id": row["workspace_id"],
            "purpose": row["purpose"], "companion_job_id": row["companion_job_id"],
            "scopes": scopes}
