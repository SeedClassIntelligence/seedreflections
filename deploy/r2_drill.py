"""Independent R2 recovery drill. Use a private machine with scratch space.

Reads every part and checks its digest, gzip CRC, tar paths and database
integrity. Never connects to the running application or extracts user paths.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tarfile
import tempfile

if __package__:
    from .r2_copy import Bucket, KINDS
else:
    from r2_copy import Bucket, KINDS


def inspect_tar(file, folder):
    seen = set()
    total = databases = 0
    file.seek(0)
    with gzip.GzipFile(fileobj=file) as data:
        with tarfile.open(fileobj=data, mode="r|") as tar:
            for entry in tar:
                name = entry.name
                if (not entry.isfile() or name in seen or name.startswith("/") or "\\" in name
                        or any(s in ("", ".", "..") for s in name.split("/"))):
                    raise ValueError("Invalid tar member")
                seen.add(name)
                total += entry.size
                if entry.size and name.endswith((".db", ".sqlite3")):
                    with tempfile.TemporaryDirectory(dir=folder) as stage:
                        path = Path(stage) / "check.db"
                        with path.open("xb") as out, tar.extractfile(entry) as src:
                            shutil.copyfileobj(src, out, length=1024**2)
                        with contextlib.closing(sqlite3.connect(
                                path.as_uri() + "?immutable=1", uri=True)) as db:
                            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                                raise ValueError("Database integrity failure")
                        databases += 1
        while data.read(1024**2):
            pass
    return dict(files=len(seen), bytes=total, databases=databases, archive_db="archive.db" in seen)


def drill(bucket, ref):
    manifest = json.loads(bucket.get("manifest-v1-", ref))
    if manifest["version"] != 1 or manifest["bucket"] != bucket.name:
        raise ValueError("Wrong manifest")
    sha = hashlib.sha256()
    with tempfile.TemporaryDirectory(prefix="sr-drill-") as folder:
        with tempfile.TemporaryFile(dir=folder) as stream:
            with ThreadPoolExecutor(max_workers=2) as pool:
                parts = manifest["parts"]
                for i in range(0, len(parts), 2):
                    for block in pool.map(lambda key: bucket.get("part-v1-", key), parts[i:i+2]):
                        sha.update(block)
                        stream.write(block)
            if stream.tell() != manifest["size"] or sha.hexdigest() != manifest["sha256"]:
                raise ValueError("Backup digest mismatch")
            result = inspect_tar(stream, folder)
    if bucket.name == "seedreflections-backups" and not result["archive_db"]:
        raise ValueError("Missing archive.db")
    return dict(manifest=ref, sha256=sha.hexdigest(), **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("manifest")
    args = parser.parse_args()
    print(json.dumps(drill(Bucket(args.kind), args.manifest)))
