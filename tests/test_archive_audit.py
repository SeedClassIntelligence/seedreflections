import json
import zipfile

import pytest

from scripts.archive_audit import codex_inventory, reconcile, text_stats
from scripts.archive_replay import replay


def test_manifest_uses_paths_and_sizes(tmp_path):
    path = tmp_path / "case.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("export_manifest.json", json.dumps({"export_files": [
            {"path": "a/doc", "size_bytes": 1}, {"path": "b/doc", "size_bytes": 2}]}))
        z.writestr("a/doc", "x")
        z.writestr("b/doc", "x")
    report = reconcile(path)
    assert report["exact_path_size"] == report["missing_or_wrong_size"] == report["unlisted"] == 1


def test_codex_events(tmp_path):
    zstd = pytest.importorskip("compression.zstd")
    payload = b'{"type":"response_item","payload":{"type":"message"}}\n'
    (tmp_path / "a.jsonl").write_bytes(payload + b"bad\n")
    (tmp_path / "b.jsonl.zst").write_bytes(zstd.compress(payload))
    stats = codex_inventory(tmp_path)
    assert stats["message_events"] == 2 and stats["invalid_events"] == 1


def test_repeated_text(tmp_path):
    pytest.importorskip("ijson")
    path = tmp_path / "conversations.json"
    path.write_text(json.dumps([{"chat_messages": [{"text": "one two"}]*2}]))
    stats = text_stats([path])
    assert stats["plain_text_words"] == 4 and stats["unique_text_words"] == 2


def test_interrupted_mixed_source_replay():
    assert replay(3)["passed"]
