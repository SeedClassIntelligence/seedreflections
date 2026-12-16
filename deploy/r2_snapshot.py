"""Read-only tar producer for the SeedReflections volume. Pipe into r2_copy.copy
with producer=... so a failed stream never publishes a completion manifest.
"""
import argparse
import contextlib
import gzip
import os
from pathlib import Path
import sqlite3
import sys
import tarfile
import tempfile

if __package__:
    from .backup_snapshot import EPHEMERAL_CREDENTIAL_DBS
else:
    from backup_snapshot import EPHEMERAL_CREDENTIAL_DBS


def group(path):
    if path.parts[0] in ("tenant_sources", "sources"):
        return "archive"
    if path.parts[0] in ("work_package_blobs", "blobs"):
        return "media"
    return "backups"


def inventory(root, kind):
    paths = []
    def fail(exc):
        raise exc
    for base, dirs, files in os.walk(root, onerror=fail):
        for name in dirs + files:
            if (Path(base) / name).is_symlink():
                raise ValueError("Symlink inside data directory")
        dirs[:] = sorted(d for d in dirs if not d.startswith((".before-restore-", ".restore-staging-")))
        for name in sorted(files):
            path = Path(base) / name
            rel = path.relative_to(root)
            if group(rel) != kind:
                continue
            if kind == "backups" and (name in EPHEMERAL_CREDENTIAL_DBS
                    or name.endswith((".db-wal", ".db-shm", ".sqlite3-wal", ".sqlite3-shm"))):
                continue
            if not path.is_file():
                raise ValueError("Unexpected file type")
            paths.append(rel)
    return paths


def stamp(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def stable_db(path):
    for suffix in ("-wal", "-journal"):
        other = Path(str(path) + suffix)
        if other.exists() and other.stat().st_size:
            raise RuntimeError("Database has outstanding journal pages, retry later")


def add_db(tar, path, name):
    # Big databases cannot be staged alongside the live volume on a small disk.
    # Only use an unchanged, checkpointed database. A read transaction pins the
    # SQLite snapshot while streaming. Any concurrent file change fails the run.
    large = path.stat().st_size > 64 * 1024**2
    with contextlib.ExitStack() as stack:
        conn = stack.enter_context(contextlib.closing(sqlite3.connect(
            path.as_uri() + "?mode=ro", uri=True, timeout=5)))
        if large:
            before = stamp(path)
            conn.execute("BEGIN")
            conn.execute("SELECT count(*) FROM sqlite_schema").fetchone()
            if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                conn.rollback()
            stable_db(path)
            src = path
        else:
            src = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "copy.db"
            output = stack.enter_context(contextlib.closing(sqlite3.connect(src)))
            conn.backup(output)
            conn = output
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("Database failed quick_check")
        info = tar.gettarinfo(str(src), str(name))
        info.mtime = int(path.stat().st_mtime)
        with src.open("rb") as stream:
            tar.addfile(info, stream)
        if large:
            stable_db(path)
            if stamp(path) != before:
                raise RuntimeError("Database changed during backup")


def write(root, kind, out):
    root = root.resolve(strict=True)
    paths = inventory(root, kind)
    if kind == "backups" and Path("archive.db") not in paths:
        raise RuntimeError("Missing archive.db")
    stamps = {rel: stamp(root / rel) for rel in paths}
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=1, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|", dereference=True) as tar:
            for rel in paths:
                path = root / rel
                if path.is_symlink() or path.resolve() != path:
                    raise RuntimeError("Unexpected path")
                if kind == "backups" and path.suffix in (".db", ".sqlite3") and path.stat().st_size:
                    add_db(tar, path, rel)
                else:
                    tar.add(path, arcname=str(rel), recursive=False)
    if paths != inventory(root, kind) or any(stamp(root / r) != v for r, v in stamps.items()):
        raise RuntimeError("Source changed, retry snapshot")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("kind", choices=["archive", "media", "backups"])
    a = p.parse_args()
    write(a.root, a.kind, sys.stdout.buffer)
