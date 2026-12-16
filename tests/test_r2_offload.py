import hashlib
import io
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from deploy import r2_copy as r, r2_snapshot as snap, r2_nightly as job
from deploy.restore_snapshot import restore
from deploy.r2_drill import drill


class Memory(r.Bucket):
    objects = {}

    def __init__(self, kind):
        self.name = "seedreflections-" + kind

    def run(self, op, key, *args):
        ref = self.name, key
        if op == "put":
            self.objects[ref] = Path(args[1]).read_bytes()
        else:
            if ref not in self.objects:
                raise RuntimeError("not found")
            return self.objects[ref]


class R2Tests(unittest.TestCase):
    def setUp(self):
        Memory.objects.clear()
        p = patch.object(r, "BLOCK", 128)
        p.start()
        self.addCleanup(p.stop)

    def test_split_restore_and_check_sqlite(self):
        with tempfile.TemporaryDirectory() as d, patch.object(job, "Bucket", Memory):
            root = Path(d)
            db = sqlite3.connect(root / "archive.db")
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE records(v)")
                db.execute("INSERT INTO records VALUES ('still here')")
                db.commit()
                for folder in ("tenant_sources", "blobs", "work_package_blobs"):
                    (root / folder).mkdir()
                    (root / folder / "item").write_bytes(b"source bytes")
                (root / "agent_tokens.db").write_bytes(b"excluded")
                receipts = []
                for kind in r.KINDS:
                    src = io.BytesIO()
                    snap.write(root, kind, src)
                    src.seek(0)
                    receipts.append(r.copy(src, Memory(kind), kind))
                key = job.publish(receipts, "test")["set_sha256"]
                members = {}
                out = root / "stage"
                out.mkdir()
                for kind, rec in zip(r.KINDS, job.read_set(key)):
                    stats = drill(Memory(kind), rec["manifest"])
                    self.assertEqual(stats["databases"], int(kind == "backups"))
                    buf = io.BytesIO()
                    job.check_receipt(Memory(kind), rec, buf)
                    (out / (kind + ".tar.gz")).write_bytes(buf.getvalue())
                    buf.seek(0)
                    with tarfile.open(fileobj=buf, mode="r:gz") as tar:
                        for item in tar:
                            self.assertEqual(kind, snap.group(Path(item.name)))
                            members[item.name] = tar.extractfile(item).read()
                self.assertEqual(set(members), {"archive.db", "tenant_sources/item",
                                                "work_package_blobs/item", "blobs/item"})
                job.combine(out)
                summary = restore(out / "full.tar.gz", root / "drill")
                self.assertEqual(summary["restored_files"], 4)
                self.assertEqual((root / "drill/blobs/item").read_bytes(), b"source bytes")
                restored = root / "restored.db"
                restored.write_bytes(members["archive.db"])
                con = sqlite3.connect(restored)
                try:
                    self.assertEqual(con.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                    self.assertEqual(con.execute("SELECT * FROM records").fetchone(), ("still here",))
                finally:
                    con.close()
            finally:
                db.close()

    def test_reject_bad_digest_or_failed_producer(self):
        bucket = Memory("media")
        p = Mock()
        p.wait.return_value = 1
        with self.assertRaises(RuntimeError):
            r.copy(io.BytesIO(b"bytes"), bucket, "media", producer=p)
        with self.assertRaises(ValueError):
            r.copy(io.BytesIO(b"bytes"), bucket, "media", expected="0"*64)
        self.assertFalse(any(key.startswith("manifest") for _, key in Memory.objects))

    def test_corruption(self):
        bucket = Memory("archive")
        received = r.copy(io.BytesIO(b"a"*450), bucket, "data")
        Memory.objects[bucket.name, "part-v1-" + hashlib.sha256(b"a"*128).hexdigest()] = b"bad"
        with self.assertRaises(ValueError):
            r.recover(bucket, received["manifest"])
        with self.assertRaises(ValueError):
            r.copy(io.BytesIO(b"a"*450), bucket, "retry")

    def test_identical_parts_verified_without_duplicate_writes(self):
        bucket = Memory("archive")
        with patch.object(bucket, "run", wraps=bucket.run) as run:
            r.copy(io.BytesIO(b"a"*256), bucket, "data")
            self.assertEqual(1, sum(c.args[0] == "put" and c.args[1].startswith("part-")
                                    for c in run.call_args_list))

    def test_no_incomplete_set(self):
        with self.assertRaises(ValueError):
            job.publish([], "now")

    def test_uncheckpointed_pages_not_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "archive.db"
            Path(str(db) + "-wal").write_bytes(b"pages")
            with self.assertRaises(RuntimeError):
                snap.stable_db(db)

    def test_large_db_integrity_and_change_detection(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            db = sqlite3.connect(root / "archive.db")
            try:
                db.execute("CREATE TABLE t(b)")
                db.execute("INSERT INTO t VALUES (zeroblob(68157440))")
                db.commit()
                snap.write(root, "backups", io.BytesIO())
                with patch.object(snap, "stamp", side_effect=[1, 1, 2]):
                    with self.assertRaisesRegex(RuntimeError, "changed"):
                        snap.write(root, "backups", io.BytesIO())
            finally:
                db.close()
