"""Numbered SQL migration runner for SeedReflections' unified schema.

Supports SQLite (WAL + FTS5) locally out of the box and provides the exact
matching migration catalog for PostgreSQL (tsvector + RLS) in hosted mode.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SQL_DIR = Path(__file__).resolve().parent / "sql"
_MIGRATION_RE = re.compile(r"^(\d+)_(.+)_(sqlite|postgres)\.sql$")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def list_migrations(dialect: str = "sqlite") -> list[tuple[int, str, Path]]:
    """Return ordered (version, name, path) tuples for the requested dialect."""
    if dialect not in {"sqlite", "postgres"}:
        raise ValueError(f"Unsupported SQL dialect: {dialect}")
    found: list[tuple[int, str, Path]] = []
    for path in sorted(SQL_DIR.glob(f"*_{dialect}.sql")):
        match = _MIGRATION_RE.match(path.name)
        if match:
            found.append((int(match.group(1)), match.group(2), path))
    found.sort(key=lambda item: item[0])
    return found


class SQLiteDatabase:
    """Managed SQLite connection factory with WAL, foreign keys, and migrations."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._initialized = False

    @contextmanager
    def connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def migrate(self) -> list[int]:
        """Apply all pending numbered SQLite migrations idempotently."""
        applied_now: list[int] = []
        with self.connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )"""
            )
            already = {
                int(row["version"])
                for row in db.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for version, name, path in list_migrations("sqlite"):
                if version in already:
                    continue
                sql = path.read_text(encoding="utf-8")
                db.executescript(sql)
                db.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version, name, applied_at) VALUES(?, ?, ?)",
                    (version, name, _now()),
                )
                applied_now.append(version)
        self._initialized = True
        return applied_now

    def ensure_migrated(self) -> None:
        if not self._initialized or not self.db_path.exists():
            self.migrate()

    def applied_versions(self) -> list[int]:
        self.ensure_migrated()
        with self.connect() as db:
            return [
                int(row["version"])
                for row in db.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                ).fetchall()
            ]
