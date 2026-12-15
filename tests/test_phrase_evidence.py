import json
import pytest

import archive_store
import tenant_archive_store
from scia_api import archive_bridge as bridge
from scia_api.app import create_app


@pytest.mark.parametrize("workspace", ["local", "tenantA"])
def test_phrase_scoped_to_one_message_and_branch(tmp_path,monkeypatch,workspace):
    for store in (archive_store, tenant_archive_store):
        monkeypatch.setattr(store,"DB_PATH",tmp_path/"archive.db")
        store.initialize()
    runtime = create_app(mode="local",data_dir=tmp_path/"app").state.runtime
    runtime.legacy_data_bridge = True
    def node(k,p,text):
        return dict(parent=p,message=dict(id=k,content=text,author={"role":"user"}))
    payload = json.dumps([
        dict(id="fork",title="test",current_node="selected",mapping={
            "a":node("a",None,"start"),"selected":node("selected","a","other"),
            "b":node("b","a","Violet Bird is here")}),
        dict(id="noise",title="Violet Bird",messages=[dict(content="Violet"),dict(content="Bird")])
    ]).encode()
    tenant_archive_store.import_json("different",payload)
    if workspace=="local":
        archive_store.import_json(payload)
    else:
        tenant_archive_store.import_json(workspace,payload)
    q='"violet bird"'
    rows,total=bridge.list_conversations(runtime,workspace,query=q)
    assert total==1
    cid=rows[0]["id"]
    assert bridge.list_conversations(runtime,workspace,query=q,allowed_ids={"wrong"})==([],0)
    assert bridge.list_conversations(runtime,workspace,query=q,platform="claude")==([],0)
    corr=bridge.correlate_concept_across_archive(runtime,workspace,"violet bird")
    assert corr["total_matching_threads"]==1
    passage=corr["evolution_timeline"][0]["verbatim_passages"][0]
    assert passage["message_id"]==rows[0]["match_message_id"]
    detail=bridge.get_conversation_messages_page(runtime,workspace,cid,around_message_id=passage["message_id"])
    assert detail["branch"]["selected"]=="b"
    assert detail["messages"][-1]["content"]==passage["verbatim_excerpt"]
