"""SQLite state store for paired SeedBridge desktop companions and web control-plane policy.

All authorizations are strictly opt-in (authorized_providers defaults to an empty list;
Downloads / exports is never pre-selected). Scoped per (workspace_id, owner_id).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

ONLINE_WINDOW_SECONDS = 90
MAX_CUSTOM_FOLDERS = 25


def _now() -> int:
    return int(time.time())


def _validate_folder_path(raw_path: str) -> str:
    cleaned = str(raw_path or "").strip().strip('"').strip("'")
    if not cleaned or len(cleaned) > 400:
        raise ValueError("Enter a valid folder path on your computer")
    norm = cleaned.replace("\\", "/").rstrip("/")
    if not norm or norm in {"/", "~"} or re.match(r"^[A-Za-z]:$", norm):
        raise ValueError("Choose a specific folder (for example Downloads\\PDFs), not an entire drive")
    if re.match(r"^[A-Za-z]:/users/[^/]+$", norm, flags=re.I) or re.match(r"^/(?:home|users)/[^/]+$", norm, flags=re.I):
        raise ValueError("Choose a specific subfolder (for example Documents\\MyProject), not your entire user home folder")
    return cleaned


class SeedBridgeDeviceStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init(self) -> None:
        with closing(self._connect()) as db, db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS seedbridge_devices (
                    device_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    platform_os TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'paired',
                    paused INTEGER NOT NULL DEFAULT 0,
                    authorized_providers_json TEXT NOT NULL DEFAULT '[]',
                    custom_folders_json TEXT NOT NULL DEFAULT '[]',
                    discovered_json TEXT NOT NULL DEFAULT '[]',
                    progress_json TEXT NOT NULL DEFAULT '{}',
                    errors_json TEXT NOT NULL DEFAULT '[]',
                    total_delivered INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    last_sync_at INTEGER,
                    sync_requested_at INTEGER NOT NULL DEFAULT 0,
                    rescan_requested_at INTEGER NOT NULL DEFAULT 0,
                    revoked_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_sb_devices_ws_owner
                    ON seedbridge_devices(workspace_id, owner_id, revoked_at);
                """
            )
            cols = {r[1] for r in db.execute("PRAGMA table_info(seedbridge_devices)").fetchall()}
            if "custom_folders_json" not in cols:
                db.execute("ALTER TABLE seedbridge_devices ADD COLUMN custom_folders_json TEXT NOT NULL DEFAULT '[]'")

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        now = _now()
        last_seen = int(row["last_seen_at"] or 0)
        return {
            "device_id": row["device_id"],
            "workspace_id": row["workspace_id"],
            "owner_id": row["owner_id"],
            "name": row["name"],
            "platform_os": row["platform_os"] or "",
            "state": "paused" if row["paused"] else (row["state"] or "idle"),
            "paused": bool(row["paused"]),
            "online": (now - last_seen) <= ONLINE_WINDOW_SECONDS and row["revoked_at"] is None,
            "authorized_providers": json.loads(row["authorized_providers_json"] or "[]"),
            "custom_folders": json.loads((row["custom_folders_json"] if "custom_folders_json" in row.keys() else "[]") or "[]"),
            "discovered": json.loads(row["discovered_json"] or "[]"),
            "progress": json.loads(row["progress_json"] or "{}"),
            "errors": json.loads(row["errors_json"] or "[]"),
            "total_delivered": int(row["total_delivered"] or 0),
            "created_at": int(row["created_at"] or 0),
            "last_seen_at": last_seen,
            "last_sync_at": int(row["last_sync_at"]) if row["last_sync_at"] else None,
            "sync_requested_at": int(row["sync_requested_at"] or 0),
            "rescan_requested_at": int(row["rescan_requested_at"] or 0),
            "revoked_at": int(row["revoked_at"]) if row["revoked_at"] else None,
        }

    def register_device(
        self,
        *,
        device_id: str,
        workspace_id: str,
        owner_id: str,
        name: str,
        platform_os: str = "",
    ) -> dict[str, Any]:
        now = _now()
        clean_name = name[:80].strip() or "My Computer"
        clean_os = platform_os[:40].strip()
        superseded_ids: list[str] = []
        inherited_auth = "[]"
        inherited_folders = "[]"
        with closing(self._connect()) as db, db:
            # If this exact computer is re-pairing (e.g. reinstall/upgrade), inherit its prior
            # authorized sources & custom folders and retire the superseded duplicate row(s) so
            # the user never sees two stacked cards for the same machine.
            prior_rows = db.execute(
                """
                SELECT * FROM seedbridge_devices
                WHERE workspace_id = ? AND owner_id = ? AND revoked_at IS NULL
                  AND LOWER(TRIM(name)) = LOWER(TRIM(?)) AND device_id != ?
                ORDER BY last_seen_at DESC
                """,
                (workspace_id, owner_id, clean_name, device_id),
            ).fetchall()
            merged_auth: list[str] = []
            merged_folders: list[dict[str, Any]] = []
            seen_folder_paths: set[str] = set()
            for pr in prior_rows:
                superseded_ids.append(pr["device_id"])
                for p in json.loads(pr["authorized_providers_json"] or "[]"):
                    if p not in merged_auth:
                        merged_auth.append(p)
                raw_folders = pr["custom_folders_json"] if "custom_folders_json" in pr.keys() else "[]"
                for f in json.loads(raw_folders or "[]"):
                    fp = str(f.get("path") or "").strip().lower()
                    if fp and fp not in seen_folder_paths:
                        seen_folder_paths.add(fp)
                        merged_folders.append(f)
            if merged_auth:
                inherited_auth = json.dumps(merged_auth)
            if merged_folders:
                inherited_folders = json.dumps(merged_folders)

            db.execute(
                """
                INSERT INTO seedbridge_devices (
                    device_id, workspace_id, owner_id, name, platform_os, state,
                    paused, authorized_providers_json, custom_folders_json, discovered_json, progress_json,
                    errors_json, total_delivered, created_at, last_seen_at,
                    sync_requested_at, rescan_requested_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, 'scanning', 0, ?, ?, '[]', '{}', '[]', 0, ?, ?, 0, ?, NULL)
                ON CONFLICT(device_id) DO UPDATE SET
                    name = excluded.name,
                    platform_os = excluded.platform_os,
                    last_seen_at = excluded.last_seen_at,
                    revoked_at = NULL
                """,
                (device_id, workspace_id, owner_id, clean_name, clean_os, inherited_auth, inherited_folders, now, now, now),
            )
            if superseded_ids:
                placeholders = ",".join("?" for _ in superseded_ids)
                db.execute(
                    f"UPDATE seedbridge_devices SET revoked_at = ? WHERE device_id IN ({placeholders})",
                    (now, *superseded_ids),
                )
            row = db.execute("SELECT * FROM seedbridge_devices WHERE device_id = ?", (device_id,)).fetchone()
        out = self._row_to_dict(row)
        out["superseded_device_ids"] = superseded_ids
        return out

    def get_device(self, workspace_id: str, owner_id: str, device_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM seedbridge_devices WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                (device_id, workspace_id, owner_id),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def list_devices(self, workspace_id: str, owner_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """
                SELECT * FROM seedbridge_devices
                WHERE workspace_id = ? AND owner_id = ? AND revoked_at IS NULL
                ORDER BY last_seen_at DESC
                """,
                (workspace_id, owner_id),
            ).fetchall()
        devices = [self._row_to_dict(r) for r in rows]
        # Collapse any legacy duplicate registrations for the same physical computer (same name)
        # into one card, preferring online + configured (authorized providers / folders) + newest seen.
        by_name: dict[str, dict[str, Any]] = {}
        for dev in devices:
            key = str(dev.get("name") or dev.get("device_id") or "").strip().lower()
            prev = by_name.get(key)
            if prev is None:
                by_name[key] = dev
                continue
            def _score(d: dict[str, Any]) -> tuple[int, int, int, int]:
                return (
                    1 if d.get("online") else 0,
                    1 if (d.get("authorized_providers") or d.get("custom_folders")) else 0,
                    int(d.get("last_sync_at") or 0),
                    int(d.get("last_seen_at") or 0),
                )
            if _score(dev) > _score(prev):
                by_name[key] = dev
        return list(by_name.values())

    def set_authorized_providers(
        self,
        workspace_id: str,
        owner_id: str,
        device_id: str,
        providers: list[str],
    ) -> dict[str, Any] | None:
        cleaned = []
        for p in providers:
            key = str(p or "").strip().lower()
            if key and key not in cleaned:
                cleaned.append(key)
        now = _now()
        with closing(self._connect()) as db, db:
            cur = db.execute(
                """
                UPDATE seedbridge_devices
                SET authorized_providers_json = ?, paused = 0, sync_requested_at = ?
                WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL
                """,
                (json.dumps(cleaned), now if cleaned else 0, device_id, workspace_id, owner_id),
            )
            if cur.rowcount == 0:
                return None
            row = db.execute("SELECT * FROM seedbridge_devices WHERE device_id = ?", (device_id,)).fetchone()
        return self._row_to_dict(row)

    def set_control_action(
        self,
        workspace_id: str,
        owner_id: str,
        device_id: str,
        action: str,
    ) -> dict[str, Any] | None:
        now = _now()
        with closing(self._connect()) as db, db:
            if action == "pause":
                cur = db.execute(
                    "UPDATE seedbridge_devices SET paused = 1, state = 'paused' WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                    (device_id, workspace_id, owner_id),
                )
            elif action == "resume":
                cur = db.execute(
                    "UPDATE seedbridge_devices SET paused = 0, state = 'ready', sync_requested_at = ? WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                    (now, device_id, workspace_id, owner_id),
                )
            elif action == "sync_now":
                cur = db.execute(
                    "UPDATE seedbridge_devices SET paused = 0, sync_requested_at = ? WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                    (now, device_id, workspace_id, owner_id),
                )
            elif action == "rescan":
                cur = db.execute(
                    "UPDATE seedbridge_devices SET rescan_requested_at = ? WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                    (now, device_id, workspace_id, owner_id),
                )
            elif action == "disconnect":
                cur = db.execute(
                    "UPDATE seedbridge_devices SET revoked_at = ?, state = 'disconnected' WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                    (now, device_id, workspace_id, owner_id),
                )
            else:
                raise ValueError(f"Unsupported SeedBridge control action: {action}")
            if cur.rowcount == 0:
                return None
            row = db.execute("SELECT * FROM seedbridge_devices WHERE device_id = ?", (device_id,)).fetchone()
        return self._row_to_dict(row)

    def record_report(
        self,
        device_id: str,
        *,
        state: str | None = None,
        discovered: list[dict[str, Any]] | None = None,
        progress: dict[str, Any] | None = None,
        errors: list[dict[str, Any]] | None = None,
        sync_completed: bool = False,
        rescan_completed: bool = False,
    ) -> dict[str, Any] | None:
        now = _now()
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT * FROM seedbridge_devices WHERE device_id = ? AND revoked_at IS NULL",
                (device_id,),
            ).fetchone()
            if not row:
                return None
            updates = ["last_seen_at = ?"]
            params: list[Any] = [now]
            if state is not None:
                updates.append("state = ?")
                params.append(str(state)[:32])
            if discovered is not None:
                updates.append("discovered_json = ?")
                params.append(json.dumps(discovered[:40]))
            if progress is not None:
                updates.append("progress_json = ?")
                params.append(json.dumps(progress))
            if errors is not None:
                updates.append("errors_json = ?")
                params.append(json.dumps(errors[:20]))
            if sync_completed:
                updates.append("last_sync_at = ?")
                params.append(now)
                updates.append("sync_requested_at = 0")
            if rescan_completed:
                updates.append("rescan_requested_at = 0")
            params.append(device_id)
            db.execute(f"UPDATE seedbridge_devices SET {', '.join(updates)} WHERE device_id = ?", params)
            updated = db.execute("SELECT * FROM seedbridge_devices WHERE device_id = ?", (device_id,)).fetchone()
        return self._row_to_dict(updated)

    def record_delivery(self, device_id: str, delivered_count: int) -> None:
        now = _now()
        with closing(self._connect()) as db, db:
            db.execute(
                """
                UPDATE seedbridge_devices
                SET total_delivered = total_delivered + ?, last_sync_at = ?, last_seen_at = ?
                WHERE device_id = ? AND revoked_at IS NULL
                """,
                (max(0, int(delivered_count)), now, now, device_id),
            )

    def add_custom_folder(
        self,
        workspace_id: str,
        owner_id: str,
        device_id: str,
        *,
        path: str,
        label: str = "",
        project_name: str = "",
        enabled: bool = True,
    ) -> dict[str, Any] | None:
        clean_path = _validate_folder_path(path)
        norm_key = clean_path.replace("\\", "/").rstrip("/").lower()
        tail = clean_path.replace("\\", "/").rstrip("/").split("/")[-1] or "Folder"
        clean_label = (str(label or "").strip() or tail)[:80]
        clean_project = str(project_name or "").strip()[:80]
        now = _now()
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT * FROM seedbridge_devices WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                (device_id, workspace_id, owner_id),
            ).fetchone()
            if not row:
                return None
            folders = json.loads(row["custom_folders_json"] or "[]")
            existing = next((f for f in folders if str(f.get("path", "")).replace("\\", "/").rstrip("/").lower() == norm_key), None)
            if existing:
                existing["label"] = clean_label
                existing["project_name"] = clean_project
                existing["enabled"] = bool(enabled)
            else:
                if len(folders) >= MAX_CUSTOM_FOLDERS:
                    raise ValueError(f"Maximum of {MAX_CUSTOM_FOLDERS} Knowledge Folders per computer reached")
                fid = "fld_" + hashlib.sha256(f"{device_id}|{norm_key}".encode("utf-8")).hexdigest()[:10]
                folders.append({
                    "id": fid,
                    "path": clean_path,
                    "label": clean_label,
                    "project_name": clean_project,
                    "enabled": bool(enabled),
                    "created_at": now,
                })
            db.execute(
                """
                UPDATE seedbridge_devices
                SET custom_folders_json = ?, rescan_requested_at = ?, sync_requested_at = CASE WHEN ? THEN ? ELSE sync_requested_at END
                WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL
                """,
                (json.dumps(folders), now, 1 if enabled else 0, now, device_id, workspace_id, owner_id),
            )
            updated = db.execute("SELECT * FROM seedbridge_devices WHERE device_id = ?", (device_id,)).fetchone()
        return self._row_to_dict(updated)

    def remove_custom_folder(
        self,
        workspace_id: str,
        owner_id: str,
        device_id: str,
        folder_id: str,
    ) -> dict[str, Any] | None:
        now = _now()
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT * FROM seedbridge_devices WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                (device_id, workspace_id, owner_id),
            ).fetchone()
            if not row:
                return None
            folders = json.loads(row["custom_folders_json"] or "[]")
            kept = [f for f in folders if f.get("id") != folder_id]
            db.execute(
                """
                UPDATE seedbridge_devices
                SET custom_folders_json = ?, rescan_requested_at = ?
                WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL
                """,
                (json.dumps(kept), now, device_id, workspace_id, owner_id),
            )
            updated = db.execute("SELECT * FROM seedbridge_devices WHERE device_id = ?", (device_id,)).fetchone()
        return self._row_to_dict(updated)

    def toggle_custom_folder(
        self,
        workspace_id: str,
        owner_id: str,
        device_id: str,
        folder_id: str,
        enabled: bool,
    ) -> dict[str, Any] | None:
        now = _now()
        with closing(self._connect()) as db, db:
            row = db.execute(
                "SELECT * FROM seedbridge_devices WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL",
                (device_id, workspace_id, owner_id),
            ).fetchone()
            if not row:
                return None
            folders = json.loads(row["custom_folders_json"] or "[]")
            found = False
            for f in folders:
                if f.get("id") == folder_id:
                    f["enabled"] = bool(enabled)
                    found = True
                    break
            if not found:
                return None
            db.execute(
                """
                UPDATE seedbridge_devices
                SET custom_folders_json = ?, rescan_requested_at = ?, sync_requested_at = CASE WHEN ? THEN ? ELSE sync_requested_at END
                WHERE device_id = ? AND workspace_id = ? AND owner_id = ? AND revoked_at IS NULL
                """,
                (json.dumps(folders), now, 1 if enabled else 0, now, device_id, workspace_id, owner_id),
            )
            updated = db.execute("SELECT * FROM seedbridge_devices WHERE device_id = ?", (device_id,)).fetchone()
        return self._row_to_dict(updated)
