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
    assert 'Seed-Class' in data['graph']['nodes'][0]['snippet']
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


def test_reconcile_after_interruption(runtime,monkeypatch):
    rt = runtime
    ingest(rt,'SeedFlow and software')
    ingest(rt,'SeedBridge and software',app='codex')
    worker = rt.import_organizer
    original = ev.read_thread
    reads = []
    def flaky(*args):
        reads.append(args[-1])
        if len(reads)==2:
            raise InterruptedError()
        return original(*args)
    monkeypatch.setattr(ev,'read_thread',flaky)
    worker.reconcile()
    assert worker.evidence_status['work']['state']=='waiting'
    assert not ev.explorer(rt,'work',None,RequestView())['ready']
    worker.reconcile()
    worker.reconcile()
    assert len(reads)==3
    assert ev.explorer(rt,'work',None,RequestView())['modules']['scia']==2
    ingest(rt,'research paper',app='chatgpt')
    worker.reconcile()
    assert len(reads)==4
    assert ev.explorer(rt,'work',None,RequestView())['modules']['research']==1
    assert ev.explorer(rt,'work',set(),RequestView())['graph']['subjects']==[]

