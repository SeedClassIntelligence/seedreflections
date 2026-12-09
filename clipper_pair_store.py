"""Short-lived 1-click Browser Clipper pairing store (device-approval pattern).

Allows the SeedReflections Capture Chrome/Edge extension to connect with ONE click
inside the signed-in SeedReflections dashboard — zero API token copy-paste, zero
broad host permissions, and single-use token handoff wiped immediately on delivery.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("SEED_REFLECTIONS_DATA_DIR", ROOT / "data")) / "clipper_pair.db"
PAIR_TTL_SECONDS = 600
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS clipper_pair_requests(
               code TEXT PRIMARY KEY,
               poll_secret_hash TEXT NOT NULL,
               status TEXT NOT NULL DEFAULT 'pending',
               workspace_id TEXT,
               integration_id TEXT,
               minted_token TEXT,
               expires_at INTEGER NOT NULL,
               created_at INTEGER NOT NULL
           )"""
    )
    conn.commit()
    return conn


def _make_code() -> str:
    suffix = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))
    suffix2 = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))
    return f"SEED-{suffix}-{suffix2}"


def start_pair(public_origin: str) -> dict:
    now = int(time.time())
    expires_at = now + PAIR_TTL_SECONDS
    code = _make_code()
    poll_secret = "cpoll_" + secrets.token_urlsafe(24)
    origin = (public_origin or "https://seedreflections.com").rstrip("/")
    with closing(_connect()) as db, db:
        db.execute("DELETE FROM clipper_pair_requests WHERE expires_at <= ?", (now,))
        db.execute(
            """INSERT INTO clipper_pair_requests(code, poll_secret_hash, status, expires_at, created_at)
               VALUES(?, ?, 'pending', ?, ?)""",
            (code, _digest(poll_secret), expires_at, now),
        )
    return {
        "code": code,
        "poll_secret": poll_secret,
        "approve_url": f"{origin}/consumer-dashboard.html?approve_clipper={code}",
        "expires_in": PAIR_TTL_SECONDS,
    }


def approve_pair(code: str, workspace_id: str, minted_token: str, integration_id: str = "") -> dict:
    clean_code = str(code or "").strip().upper()
    now = int(time.time())
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM clipper_pair_requests WHERE code = ?", (clean_code,)).fetchone()
        if not row or int(row["expires_at"]) <= now:
            raise ValueError("Pairing code not found or expired. Start pairing again from the extension.")
        if row["status"] != "pending":
            raise ValueError("This pairing code was already approved or used.")
        db.execute(
            """UPDATE clipper_pair_requests
               SET status = 'approved', workspace_id = ?, integration_id = ?, minted_token = ?
               WHERE code = ?""",
            (workspace_id, integration_id, minted_token, clean_code),
        )
    return {"approved": True, "code": clean_code, "integration_id": integration_id}


def poll_pair(code: str, poll_secret: str) -> dict:
    clean_code = str(code or "").strip().upper()
    secret = str(poll_secret or "").strip()
    now = int(time.time())
    if not clean_code or not secret:
        return {"status": "invalid"}
    expected_hash = _digest(secret)
    with closing(_connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM clipper_pair_requests WHERE code = ?", (clean_code,)).fetchone()
        if not row or not hmac.compare_digest(row["poll_secret_hash"], expected_hash):
            return {"status": "invalid"}
        if int(row["expires_at"]) <= now:
            db.execute("DELETE FROM clipper_pair_requests WHERE code = ?", (clean_code,))
            return {"status": "expired"}
        if row["status"] == "pending":
            return {"status": "pending"}
        if row["status"] == "approved" and row["minted_token"]:
            token = str(row["minted_token"])
            integration_id = str(row["integration_id"] or "")
            # Single-use delivery: wipe token immediately upon consumption.
            db.execute(
                "UPDATE clipper_pair_requests SET status = 'consumed', minted_token = NULL WHERE code = ?",
                (clean_code,),
            )
            return {"status": "approved", "token": token, "integration_id": integration_id}
        return {"status": "consumed"}
