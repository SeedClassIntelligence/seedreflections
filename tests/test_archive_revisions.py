import json

import pytest

import archive_store as local
import tenant_archive_store as tenant


@pytest.mark.parametrize("hosted", [True, False])
@pytest.mark.parametrize("stream", [True, False])
def test_reimport_preserves_reviewed_evidence_and_divergent_versions(tmp_path, monkeypatch, hosted, stream):
    for store in (local, tenant):
        monkeypatch.setattr(store, "DB_PATH", tmp_path / "archive.db")
        store.initialize()
    store = tenant if hosted else local
    args = ["ws"] if hosted else []
    path = tmp_path / "conversations.json"
    def load(texts):
        data = [{"id": "same", "title": "Important", "messages": [
            {"id": str(i), "role": "user", "content": value} for i,value in enumerate(texts)]}]
        path.write_bytes(json.dumps(data).encode())
        if stream:
            store.import_json_path(*args, path, path.name)
        else:
            store.import_json(*args, path.read_bytes(), path.name)
    first = "We decided to retain every reviewed decision."
    load([first])
    cid = store.list_conversations(*args)[0]["id"]
    original = store.get_conversation(*args, cid)["messages"][0]
    with local._connect() as db:
        if hosted:
            db.execute("INSERT INTO tenant_candidates(id,workspace_id,conversation_id,message_id,kind,title,interpretation,confidence,rationale,status,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("c","ws",cid,original["id"],"decision","name","text",0.9,"why","accepted",None,"today"))
        else:
            db.execute("INSERT INTO idea_candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("c",cid,original["id"],"decision","name","text","excerpt",0.9,"why","manual","accepted",None,"today"))
    load([first,"Next step"])
    load(["A different version"])
    load(["A different version"])
    assert store.count_conversations(*args) == 2
    messages = store.get_conversation(*args, cid)["messages"]
    assert len(messages) == 2 and messages[0] == original
    with local._connect() as db:
        table = "tenant_candidates" if hosted else "idea_candidates"
        assert db.execute(f"SELECT status FROM {table} WHERE message_id=?", (original["id"],)).fetchone()[0] == "accepted"
