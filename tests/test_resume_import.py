"""Kill the worker between shards and start a fresh process on the same data volume."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.archive_baseline import fixture


def run(root, code, ws, expected=0):
    result = subprocess.run([sys.executable, "-B", "-c", """
import os, pathlib, sys
from unittest.mock import Mock
import archive_store as local, tenant_archive_store as tenant, import_queue as queue
import work_package_store as packages
ws = sys.argv[1]
""" + code, ws], cwd=Path(__file__).resolve().parents[1], timeout=90,
        env={**os.environ, "SEED_REFLECTIONS_DATA_DIR": str(root), "SEED_REFLECTIONS_MODE": "local"},
        capture_output=True, text=True)
    assert result.returncode == expected, result.stderr[-1500:]


@pytest.mark.parametrize("ws", ["local", "hosted-rehearsal"])
def test_restart_and_duplicate_worker(tmp_path, ws):
    stage = tmp_path / "pending_imports"
    stage.mkdir()
    fixture(stage / "upload.zip")
    run(tmp_path, """
job = queue.enqueue(ws, "history.zip", queue.directory()/"upload.zip")
(queue.directory().parent/"job").write_text(job)
original = packages.import_export_zip
def interrupted(*args, **kwargs):
    def progress(i, total):
        if i == 1:
            os._exit(42)
    kwargs["progress_cb"] = progress
    return original(*args, **kwargs)
packages.import_export_zip = interrupted
queue.process(job, Mock())
""", ws, 42)
    assert (stage / "upload.zip").is_file()
    run(tmp_path, """
job = (queue.directory().parent/"job").read_text()
bus = Mock()
thread = queue.resume(bus)
queue.resume(bus).join(45)
thread.join(45)
assert bus.publish.call_count == 1
if ws == "local":
    assert local.count_conversations() == 2
    result = local.get_import_job(job)
else:
    assert tenant.count_conversations(ws) == 2
    assert tenant.count_conversations("unrelated") == 0
    result = tenant.get_import_job(ws, job)
assert result["status"] == "complete", result.get("error")
assert result["result"]["coverage"]["files_recovered"] == 1
assert not (queue.directory()/"upload.zip").exists()
""", ws)
