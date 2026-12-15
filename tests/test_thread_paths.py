import json
import zipfile

import pytest

import archive_store
import tenant_archive_store as tenant
import work_package_store as packages
from scripts.archive_baseline import fixture, WS, ASSET
from scia_api.archive_bridge import _attach_work_package_to_response


@pytest.fixture
def sample(tmp_path, monkeypatch):
    for store in (archive_store, tenant):
        monkeypatch.setattr(store, "DB_PATH", tmp_path / "archive.db")
        store.initialize()
    path = tmp_path / "case.zip"
    fixture(path)
    return path


@pytest.mark.parametrize("hosted", [True, False])
def test_paths_and_attachments(sample, hosted):
    ws = WS if hosted else "local"
    packages.import_export_zip(ws, sample)
    def read(key, **kwargs):
        cid = packages.resolve_conversation_by_source_id(ws, key, "chatgpt")
        page = (tenant.get_conversation_messages_page(ws, cid, **kwargs) if hosted else
                archive_store.get_conversation_messages_page(cid, **kwargs))
        return _attach_work_package_to_response(ws, cid, page)
    page = read("fork", offset=1, limit=1)
    assert page["total_messages"] == 2
    assert page["messages"][0]["source_id"] == "msg-chosen"
    alternate = read("fork", branch="old")
    assert [m["source_id"] for m in alternate["messages"]] == ["msg-root", "msg-old"]
    assert read("fork", around_message_id=alternate["messages"][1]["id"])["branch"]["selected"] == "old"
    assert read("fork")["branch"]["selected"] == "chosen"
    file, reply = read("upload")["messages"]
    assert file["content"] == "" and file["attachments"][0]["filename"] == "notes.txt"
    assert "attachments" not in reply
    assert tenant.get_conversation_messages_page("another", page["conversation"]["id"]) is None


def test_unordered_missing_and_cyclic_paths(sample):
    with zipfile.ZipFile(sample) as z:
        row = json.loads(z.read("conversations-000.json"))[0]
    del row["current_node"]
    for key, parent in [("unselected", None), ("cycle", "chosen"), ("missing", "absent")]:
        row["id"] = key
        row["mapping"]["root"]["parent"] = parent
        cid = tenant.import_json(WS, json.dumps([row]).encode(), "chatgpt.json")["items"][0]["id"]
        page = tenant.get_conversation_messages_page(WS, cid)
        assert page["branch"]["warning"]
        assert len(page["messages"]) == 3


def test_ambiguous_provider_file_never_attached(sample):
    with zipfile.ZipFile(sample, "a") as z:
        z.writestr("duplicate/" + ASSET + ".dat", b"unrelated")
        z.writestr("other/absent.pdf", b"unrelated")
    result = packages.import_export_zip(WS, sample)
    assert result["coverage"]["files_recovered"] == 0
    assert result["coverage"]["status"] == "partial"
    assert result["coverage"]["unassigned_files_count"] == 2
