"""Recover accepted uploads from persistent storage on server restart."""
import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path

import archive_store as archive
import tenant_archive_store as tenant

log = logging.getLogger(__name__)
_guard = threading.Lock()
_worker = None
_again = False


def directory():
    root = Path(archive.DB_PATH).parent / "pending_imports"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def initialize():
    with archive._connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS staged_imports(
            job_id TEXT PRIMARY KEY, workspace TEXT NOT NULL, filename TEXT NOT NULL,
            staged_name TEXT NOT NULL, size INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0)""")


def enqueue(ws, filename, path):
    initialize()
    if path.parent.resolve() != directory().resolve() or path.is_symlink():
        raise ValueError("Invalid upload staging location")
    job = archive.create_import_job(filename) if ws == "local" else tenant.create_import_job(ws, filename)["id"]
    with archive._connect() as db:
        db.execute("INSERT INTO staged_imports VALUES(?,?,?,?,?,0)",
                   (job, ws, filename, path.name, path.stat().st_size))
    return job


@contextmanager
def claim(job):
    # A process crash releases the OS lock. A slow valid worker keeps it.
    lock = directory() / (job + ".lock")
    with lock.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    try:
        lock.unlink(missing_ok=True)
    except PermissionError:
        pass


def process(job, bus):
    import server
    with claim(job) as acquired:
        if not acquired:
            return
        with archive._connect() as db:
            row = db.execute("SELECT * FROM staged_imports WHERE job_id=?", (job,)).fetchone()
            if not row:
                return
            ws, filename = row["workspace"], row["filename"]
            path = directory() / row["staged_name"]
            if path.parent != directory() or path.is_symlink():
                raise ValueError("Invalid staging path")
            db.execute("UPDATE staged_imports SET attempts=attempts+1 WHERE job_id=?", (job,))
        local = ws == "local"
        def status():
            return archive.get_import_job(job) if local else tenant.get_import_job(ws, job)
        current = status()
        if current and current["status"] not in ("complete", "failed"):
            if not path.is_file() or path.stat().st_size != row["size"] or row["attempts"] >= 5:
                error = "Upload interrupted repeatedly or staged bytes unavailable. Reselect this file."
                if local:
                    archive.update_import_job(job, status="failed", stage="interrupted", error=error)
                else:
                    tenant.update_import_job(ws, job, status="failed", stage="interrupted", error=error)
            elif local:
                server.process_import_job(job, filename, str(path))
            else:
                server.process_tenant_import_job(ws, job, filename, str(path))
            current = status()
        if current and current["status"] not in ("complete", "failed"):
            return
        path.unlink(missing_ok=True)
        with archive._connect() as db:
            db.execute("DELETE FROM staged_imports WHERE job_id=?", (job,))
        if current:
            bus.publish(ws, "archive.updated", {"source": "upload", "job_id": job, "filename": filename})


def drain(bus):
    global _worker, _again
    try:
        while True:
            with _guard:
                _again = False
            with archive._connect() as db:
                jobs = list(db.execute("SELECT job_id FROM staged_imports ORDER BY rowid"))
            for row in jobs:
                try:
                    process(row[0], bus)
                except Exception:
                    log.exception("Staged import interrupted, retained for restart")
            with _guard:
                if not _again:
                    _worker = None
                    return
    finally:
        with _guard:
            if _worker is threading.current_thread():
                _worker = None


def resume(bus):
    global _worker, _again
    initialize()
    with _guard:
        _again = True
        if _worker is None:
            _worker = threading.Thread(target=drain, args=(bus,), daemon=True, name="archive-import")
            _worker.start()
        return _worker
