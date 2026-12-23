from types import SimpleNamespace as NS

from scia_api import evidence as ev, topic_catalog
from scia_api.routers.knowledge import RequestView, explore
from tests.test_auto_topics import runtime, ingest


def test_explorer(runtime):
    rt = runtime
    session = NS(workspace_id='work',user_id='one')
    body = RequestView(query='seed class',module='scia')
    assert not explore(body,session,rt)['ready']
    cid = ingest(rt,'Seed-Class Intelligence Architecture')
    ingest(rt,'Seed-Class Intelligence Architecture',ws='other')
    rev = topic_catalog.current_revision(rt,'work')
    assert ev.build(rt,'work',rev)==1
    assert ev.build(rt,'work',rev)==0
    data = explore(body,session,rt)
    assert data['ready']
    assert data['graph']['nodes'][0]['cid']==cid
    assert data['graph']['platforms']=={'claude':1}
    assert not ev.explorer(rt,'work',set(),body)['graph']['nodes']
    ingest(rt,'software and database',app='codex')
    assert not explore(body,session,rt)['ready']
    assert ev.build(rt,'work',topic_catalog.current_revision(rt,'work'))==1
    assert explore(body,session,rt)['threads']==2

def test_assistant_packet(runtime):
    rt = runtime
    cid = ingest(rt,'Seed-Class Intelligence Architecture')
    rev = topic_catalog.current_revision(rt,'work')
    ev.build(rt,'work',rev)
    assert ev.packet(rt,'work','seed class',set())['total_matches']==0
    row = ev.packet(rt,'work','seed class',{cid},human=True,earliest=True)['results'][0]
    assert row['message_id'] and row['conversation_id']==cid
    assert ev.packet(rt,'work','"seed class"',None) is None
    assert ev.packet(rt,'other','seed class',None) is None

