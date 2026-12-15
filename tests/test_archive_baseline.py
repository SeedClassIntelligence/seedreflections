import json
import zipfile

import pytest

from scripts import archive_baseline as baseline
from scripts.archive_inventory import inventory


def test_selection_accounting_and_privacy(tmp_path):
    paths = [tmp_path / f"private-name-{i}.zip" for i in range(14)]
    for i, path in enumerate(paths):
        with zipfile.ZipFile(path, "w") as out:
            out.writestr("Takeout/Drive/private-name.dat", b"%PDF" + bytes([i]))
    paths[12].write_bytes(paths[0].read_bytes())
    paths[13].write_bytes(b"PK\x07\x08broken")
    report = inventory(paths, 14)
    assert len(report["parts"]) == 14
    assert report["parts"][12]["duplicate_of"] == 1
    assert report["parts"][13]["status"] == "unreadable_or_split"
    assert report["parts"][0]["dat_signatures"] == {"pdf": 1}
    assert report["completeness"] == "unverified"
    assert "private-name" not in json.dumps(report)
    assert inventory(paths[:7], 14)["minimum_shortfall"] == 7


def test_independent_answer_key(tmp_path):
    pytest.importorskip("ijson")
    path = tmp_path / "threads.zip"
    baseline.fixture(path)
    report = inventory([path], detail=True, records=True)["parts"][0]
    assert report["records"] == dict(chatgpt=2, chatgpt_messages=5, forked=1,
                                     attachment_entries=2, attachments_without_text_part=1)
    assert len(report["entries"]) == 4
    claude = tmp_path / "conversations.json"
    claude.write_text('[{"chat_messages":[{},{}]}]')
    assert inventory([claude], records=True)["parts"][0]["records"]["claude_messages"] == 2
    claude.write_text('[{"chat_messages":')
    assert inventory([claude], records=True)["parts"][0]["records_incomplete"]


def test_probe_reports_unmet_targets_without_hiding_regressions():
    previous = baseline.tenant.DB_PATH
    report = baseline.run()
    assert baseline.tenant.DB_PATH == previous
    assert len(report["checks"]) == 9
    assert set(report["failures"]) <= {"fork_default_path", "upload_default_path"}
    for check in report["checks"].values():
        assert check["passed"] == (check["expected"] == check["actual"])
