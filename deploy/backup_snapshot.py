"""Write a consistent gzip tar of the data folder to stdout.

Databases are copied with SQLite's own backup call, so a copy taken while the app is writing is still
valid; everything else (uploaded source files) is added as it is unless `--db-only` is passed (used for
fast pre-deploy database snapshots while full archives run on nightly cron). WAL side files are skipped
because the backup call already folds them in.

Usage:
    python deploy/backup_snapshot.py /data [--db-only] [--compresslevel 1] > backup.tar.gz
"""
import argparse
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile

# Device and MCP grants are replaceable credentials, never archive content.
# Older snapshots may still contain them; restore_snapshot.py discards those.
EPHEMERAL_CREDENTIAL_DBS = {"agent_tokens.db", "companion_pairing.db"}


def snapshot(root, out, *, db_only=False, compresslevel=1):
    scratch = tempfile.mkdtemp(prefix="seed-backup-")
    level = max(1, min(9, int(compresslevel)))
    try:
        with tarfile.open(fileobj=out, mode="w|gz", compresslevel=level) as tar:
            for folder, dirs, files in os.walk(root):
                dirs[:] = [
                    d
                    for d in dirs
                    if not d.startswith((".before-restore-", ".restore-staging-"))
                ]  # never back up the safety copy a restore leaves behind
                for name in sorted(files):
                    path = os.path.join(folder, name)
                    arc = os.path.relpath(path, root)
                    if name in EPHEMERAL_CREDENTIAL_DBS:
                        continue
                    if name.endswith(("-wal", "-shm")):
                        continue
                    if name.endswith(".db"):
                        copy = os.path.join(scratch, arc.replace(os.sep, "_"))
                        source = sqlite3.connect(path)
                        target = sqlite3.connect(copy)
                        try:
                            with target:
                                source.backup(target)
                        finally:
                            target.close()
                            source.close()
                        tar.add(copy, arcname=arc)
                        os.unlink(copy)
                    elif not db_only:
                        tar.add(path, arcname=arc)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _parse_args(argv):
    parser = argparse.ArgumentParser(description="Consistent SQLite + data tar.gz snapshot to stdout.")
    parser.add_argument("root", nargs="?", default="/data")
    parser.add_argument(
        "--db-only",
        action="store_true",
        help="Include only consistent SQLite .db files (fast pre-deploy snapshot).",
    )
    parser.add_argument(
        "--compresslevel",
        type=int,
        default=1,
        help="Gzip compression level 1-9 (default: 1 for low CPU and fast deploys).",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = _parse_args(sys.argv[1:])
    snapshot(args.root, sys.stdout.buffer, db_only=args.db_only, compresslevel=args.compresslevel)
