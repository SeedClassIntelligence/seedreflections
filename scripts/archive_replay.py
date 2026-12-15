"""Process interruption, retry and cross-source checks on disposable synthetic data."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.archive_baseline import WS, archive_store, tenant, packages


def ingest(root, interrupt=False):
    db = root / "archive.db"
    with patch.object(archive_store, "DB_PATH", db), patch.object(tenant, "DB_PATH", db):
        def progress(index, total):
            if interrupt and index == 1:
                os._exit(42)  # Only in the disposable child, after the first shard.
        before = tenant.count_conversations(WS)
        packages.import_export_zip(WS, root / "case.zip", progress_cb=progress)
        after = tenant.count_conversations(WS)
        tenant.import_json(WS, json.dumps([{
            "uuid": "other", "name": "A different title",
            "chat_messages": [{"uuid": "b", "sender": "human", "text": "Continue amberquartz here"}],
        }]).encode(), "claude-conversations.json")
        start = time.perf_counter()
        matches = tenant.list_conversations(WS, query="amberquartz")
        return dict(after_interruption=before, after_replay=after,
                    search_ms=round(1000*(time.perf_counter()-start), 2),
                    matches=sorted(row["source_id"] for row in matches),
                    negative=tenant.count_conversations(WS, query="no_such_benchmark_phrase"))


def replay(size, repeats=1000):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        with zipfile.ZipFile(root / "case.zip", "w") as archive:
            for i in range(2):
                with archive.open(f"conversations-{i:03}.json", "w") as stream:
                    stream.write(b"[")
                    for j in range(size):
                        text = "amberquartz" if i == j == 0 else "synthetic " * repeats
                        row = {"id": f"t{i}-{j}", "title": "Shared title", "mapping": {
                            "n": {"message": {"id": "a", "author": {"role": "user"}, "content": {"parts": [text]}}}}}
                        stream.write((b"," if j else b"")+json.dumps(row).encode())
                    stream.write(b"]")
        started = time.monotonic()
        child = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--child"], cwd=root, timeout=300)
        if child.returncode != 42:
            raise RuntimeError("Interruption point was not reached")
        report = ingest(root)
        report.update(seconds=round(time.monotonic()-started, 3), bytes=(root/"case.zip").stat().st_size,
                      stored_bytes=sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and p.suffix != ".zip"))
        report["passed"] = (report["after_interruption"] == size and report["after_replay"] == 2*size
                            and report["matches"] == ["other", "t0-0"] and report["negative"] == 0)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-shard", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=1000)
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        if not Path("case.zip").is_file() or Path("archive.db").exists():
            parser.error("Expected a fresh fixture directory")
        ingest(Path.cwd(), True)
    else:
        report = replay(args.per_shard, args.repeats)
        print(json.dumps(report))
        sys.exit(int(not report["passed"]))
