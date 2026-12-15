import json
import pytest
import archive_store as local
import tenant_archive_store as tenant
from scripts.rebuild_threads import recover, fingerprint


@pytest.mark.parametrize("hosted", [True, False])
def test_claude_fork_empty_parent_and_revision(tmp_path, monkeypatch, hosted):
    for store in (local, tenant):
        monkeypatch.setattr(store, "DB_PATH", tmp_path / "archive.db")
        store.initialize()
    store, args = (tenant, ["ws"]) if hosted else (local, [])
    turns = [dict(uuid=k, parent_message_uuid=p, sender="human", text=t)
             for k,p,t in [("a","absent","start"),("b","a",""),("c","b","one"),("d","b","two")]]
    def load():
        store.import_json(*args, json.dumps([dict(uuid="native", chat_messages=turns)]).encode())
    load()
    cid = store.list_conversations(*args)[0]["id"]
    def check():
        info = store.get_conversation(*args,cid)["branch"]
        assert info["options"] == ["c","d"] and info["active"] is None
        for tip in info["options"]:
            page = store.get_conversation_messages_page(*args, cid, branch=tip)
            assert [m["source_id"] for m in page["messages"]] == ["a",tip]
            assert "absent" in page["branch"]["warning"]
    check()
    with local._connect() as db:
        db.execute("DROP TABLE thread_paths")
        before = fingerprint(db)
        assert recover(db)["branched"] == 1
        assert before == fingerprint(db)
    check()
    turns[1]["parent_message_uuid"] = None
    load()
    assert store.count_conversations(*args) == 2
    check()
