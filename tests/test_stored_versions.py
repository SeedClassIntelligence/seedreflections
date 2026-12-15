import json
import pytest
import archive_store as local
import tenant_archive_store as tenant
from scripts.rebuild_threads import recover, fingerprint


@pytest.mark.parametrize("hosted", [True, False])
def test_pair_divergent_single_turns_without_overwriting(tmp_path, monkeypatch, hosted):
    for store in (local, tenant):
        monkeypatch.setattr(store, "DB_PATH", tmp_path / "archive.db")
        store.initialize()
    store, args = (tenant, ["ws"]) if hosted else (local, [])
    original = [{"id":"same", "messages":[{"id":"a","role":"user","content":"export text"}]}]
    store.import_json(*args,json.dumps(original).encode())
    cid = store.list_conversations(*args)[0]["id"]
    with local._connect() as db:
        table = "tenant_messages" if hosted else "messages"
        db.execute(f"UPDATE {table} SET content='stored text'")
        before = fingerprint(db)
        assert recover(db)["paired_versions"] == 1
        assert recover(db)["previously_indexed"] == 1
        assert before == fingerprint(db)
    detail = store.get_conversation(*args,cid)
    assert [m["content"] for m in detail["messages"]] == ["stored text"]
    assert detail["branch"]["versions"]
    store.import_json(*args, json.dumps(original, indent=2).encode())
    assert store.count_conversations(*args) == 1
    assert store.get_conversation(*args,cid)["messages"] == detail["messages"]
    page = store.get_conversation_messages_page(*args,cid,branch="export")
    assert page["messages"][0]["content"] == "export text"
    assert page["messages"][0]["id"] != detail["messages"][0]["id"]
    from scripts.check_archive_evidence import check
    assert check(tmp_path/"archive.db", "export text") == dict(matching_threads=1, verified_citations=1)
