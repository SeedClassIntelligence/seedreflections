import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy")); sys.path.insert(0, str(Path(__file__).parent))
import backup_snapshot
from support import needs_bash


class BackupTests(unittest.TestCase):
    def test_snapshot_is_consistent_while_the_app_is_writing_and_restores(self):
        with tempfile.TemporaryDirectory() as data, tempfile.TemporaryDirectory() as restored:
            db = sqlite3.connect(Path(data) / "archive.db"); db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE t(v TEXT)"); db.executemany("INSERT INTO t VALUES(?)", [(f"row{i}",) for i in range(200)]); db.commit()
            db.execute("INSERT INTO t VALUES('uncommitted-in-wal')"); db.commit()            # lives in the WAL file, not yet in the main file
            (Path(data) / "tenant_sources" / "ws1").mkdir(parents=True); (Path(data) / "tenant_sources" / "ws1" / "doc.txt").write_text("source text")
            out = io.BytesIO(); backup_snapshot.snapshot(data, out)
            db.close()
            with tarfile.open(fileobj=io.BytesIO(out.getvalue()), mode="r:gz") as tar:
                names = tar.getnames(); tar.extractall(restored)
            self.assertIn("archive.db", names); self.assertIn("tenant_sources/ws1/doc.txt", names)
            self.assertFalse([n for n in names if n.endswith(("-wal", "-shm"))])
            copy = sqlite3.connect(Path(restored) / "archive.db")
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM t").fetchone()[0], 201)         # the WAL row is in the backup
            self.assertEqual((Path(restored) / "tenant_sources/ws1/doc.txt").read_text(), "source text")
            copy.close()

    def test_db_only_snapshot_keeps_wal_databases_and_skips_heavy_blobs(self):
        with tempfile.TemporaryDirectory() as data, tempfile.TemporaryDirectory() as restored:
            db = sqlite3.connect(Path(data) / "archive.db")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE t(v TEXT)")
            db.execute("INSERT INTO t VALUES('wal-row')")
            db.commit()
            (Path(data) / "blobs").mkdir(parents=True)
            (Path(data) / "blobs" / "huge.bin").write_bytes(b"X" * 4096)
            out = io.BytesIO()
            backup_snapshot.snapshot(data, out, db_only=True, compresslevel=1)
            db.close()
            with tarfile.open(fileobj=io.BytesIO(out.getvalue()), mode="r:gz") as tar:
                names = tar.getnames()
                tar.extractall(restored)
            self.assertIn("archive.db", names)
            self.assertNotIn("blobs/huge.bin", names)
            copy = sqlite3.connect(Path(restored) / "archive.db")
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM t").fetchone()[0], 1)
            copy.close()
        update_sh = (ROOT / "deploy" / "update.sh").read_text(encoding="utf-8")
        self.assertIn("--db-only", update_sh)


class KitTests(unittest.TestCase):
    @needs_bash
    def test_scripts_parse_and_production_compose_passes_secrets_and_trusts_only_the_proxy(self):
        for script in (ROOT / "deploy").glob("*.sh"):
            self.assertEqual(subprocess.run(["bash", "-n", str(script)]).returncode, 0, script.name)
        compose = (ROOT / "docker-compose.prod.yml").read_text()
        self.assertIn("env_file: .env", compose); self.assertIn('SEED_REFLECTIONS_TRUST_PROXY: "1"', compose)
        self.assertNotIn('"8476:8476"', compose)                                          # the app port is never published
        self.assertIn("ports:\n      - \"80:80\"\n      - \"443:443\"", compose)
        for ignored in (".env",):
            self.assertIn(ignored, (ROOT / ".dockerignore").read_text().split())            # secrets are never baked into the image

    @needs_bash
    def test_setup_script_refuses_a_bad_domain_before_changing_anything(self):
        result = subprocess.run(["bash", str(ROOT / "deploy/setup-server.sh"), "not a domain"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)

    def test_dockerfile_builds_web_installs_cli_and_boots_unified_runtime(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("AS web-builder", dockerfile)
        self.assertIn("npm run build", dockerfile)
        self.assertIn("/web/dist /app/web/dist", dockerfile)
        self.assertIn("/web/dist-embed /app/web/dist-embed", dockerfile)
        self.assertIn("pip install --no-cache-dir ./cli", dockerfile)
        self.assertIn('CMD ["python", "-m", "scia_api"]', dockerfile)
        self.assertNotIn('CMD ["python", "server.py"]', dockerfile)

        dockerignore = set((ROOT / ".dockerignore").read_text(encoding="utf-8").split())
        self.assertIn(".env", dockerignore)
        self.assertIn("web/node_modules/", dockerignore)

        sys.path.insert(0, str(ROOT))
        from scia_api.__main__ import build_uvicorn_kwargs

        prev = os.environ.get("SEED_REFLECTIONS_TRUST_PROXY")
        try:
            os.environ["SEED_REFLECTIONS_TRUST_PROXY"] = "0"
            cfg_off = build_uvicorn_kwargs()
            self.assertFalse(cfg_off["proxy_headers"])
            self.assertEqual(cfg_off["forwarded_allow_ips"], "127.0.0.1")

            os.environ["SEED_REFLECTIONS_TRUST_PROXY"] = "1"
            cfg_on = build_uvicorn_kwargs()
            self.assertTrue(cfg_on["proxy_headers"])
            self.assertEqual(cfg_on["forwarded_allow_ips"], "*")
        finally:
            if prev is None:
                os.environ.pop("SEED_REFLECTIONS_TRUST_PROXY", None)
            else:
                os.environ["SEED_REFLECTIONS_TRUST_PROXY"] = prev


if __name__ == "__main__":
    unittest.main()
