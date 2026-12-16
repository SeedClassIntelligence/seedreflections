import sqlite3
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException
from scia_store.migrations import SQLiteDatabase
from scia_api import knowledge
from scia_api.routers import knowledge as api


@pytest.fixture
def runtime(tmp_path):
    db = SQLiteDatabase(tmp_path/"test.db")
    with db.connect() as c:
        c.executescript("""
        CREATE TABLE conversations(id,title,platform,workspace_id);
        CREATE TABLE messages(conversation_id,id,ordinal,role,created_at,content,workspace_id);
        CREATE TABLE work_package_attachments(conversation_id,filename,sha256,status,workspace_id);
        INSERT INTO conversations VALUES ('a','MyProject','claude','w'),('b','MyProject','codex','w'),
          ('c','MyProject','neon','w'),('d','MyProjectPlus','antigravity','w'),('e','MyProject','other','other');
        INSERT INTO messages VALUES
          ('a','m1',0,'user','2025-03-01','MyProject original','w'),
          ('a','m2',1,'user','2025-03-03','MyProject correction','w'),
          ('b','m3',0,'assistant','2025-03-02','MyProject original','w'),
          ('c','m4',0,'user',null,'My Project on a new platform','w'),
          ('d','m5',0,'assistant','2023','MyProjectPlus other','w'),
          ('e','m6',0,'user','2021-03-03','MyProject private','other');
        """)
        c.executemany("INSERT INTO work_package_attachments VALUES (?, 'same.pdf', ?, 'recovered_bytes','w')",
                      [('a','a'*64), ('b','a'*64), ('c','b'*64)])
    return NS(repo=NS(db=db),legacy_data_bridge=False)


def test_project_avoids_reading_other_message_bodies_and_branches(runtime):
    with runtime.repo.db.connect() as db:
        # Both fail if materialized by a workspace-wide read.
        db.execute("UPDATE messages SET content=cast(x'ff' as text) WHERE conversation_id='b'")
        db.execute("CREATE TABLE thread_paths(workspace_id,conversation_id,graph)")
        db.execute("INSERT INTO thread_paths VALUES('w','b','not json')")
        db.execute("INSERT INTO thread_paths VALUES('w','a',?)",
                   ('{"supplemental":[{"id":"ma","ordinal":2,"role":"user","content":"MyProject branch"}]}',))
    data = knowledge.scan(runtime,'w','MyProject',{'a'})
    assert {e['mid'] for e in data['events']} == {'m1','m2','ma'}


def test_scope_and_sources(runtime):
    events = knowledge.scan(runtime,'w','MyProject | My Project')['events']
    assert [e['mid'] for e in events] == ['m1','m3','m2','m4']
    assert events[1]['repeat'] and not events[-1]['date']
    assert events[0]['shared'] == ['same.pdf'] and not events[-1]['shared']
    assert knowledge.scan(runtime,'w','MyProject',set())['events'] == []
    groups = knowledge.catalog(runtime,'w')
    assert len(groups)==2
    group = next(g for g in groups if g['file'])
    assert {e['cid'] for e in knowledge.scan(runtime,'w',group['query'])['events']} == {'a','b'}
    assert knowledge.catalog(runtime,'w',{'a'}) == []


def test_personal_choices_survive_rescan(runtime):
    s=NS(workspace_id='w',user_id='owner')
    def trace(**params):
        return api.trace(api.RequestView(**params),s,runtime)
    def start():
        jid=trace(query='MyProject')['job']
        api._jobs[jid]['future'].result(timeout=5)
        return jid
    job=start()
    view=trace(job=job)
    assert view['highlights']['Earliest dated user match']['mid']=='m1'
    assert view['highlights']['Latest dated match']['mid']=='m2'
    assert view['distribution']=={'claude':1,'codex':1}
    assert trace(job=job,change='saved')['saved']
    assert trace(job=job,change='decision',cid='a',mid='m2',mode='marked')['items'][0]['mid']=='m2'
    assert trace(job=job)['highlights']['Latest labeled decision']['mid']=='m2'
    assert trace(job=job,change='separate',cid='b',mid='m3')['threads']==1
    job=start()
    assert trace(job=job)['threads']==1 and trace(job=job,mode='separate')['threads']==1
    assert trace(job=job,change='restore',cid='b',mid='m3')['threads']==2
    assert trace(job=job,mode='timeline',hide_repeats=True)['total']==2
    other=NS(workspace_id='w',user_id='other')
    with pytest.raises(HTTPException):
        api.trace(api.RequestView(job=job),other,runtime)
    assert api.suggestions('',other,runtime)['saved']==[]
    assert api.suggestions('',other,runtime,search='same.pdf')['file_count']==1
    assert api.suggestions('',other,runtime,search='same.pdf')['topic_count']==0
    assert api.suggestions('',other,runtime,start=24)['files']==[]


def test_paged_evidence(runtime):
    import json
    data = knowledge.scan(runtime,'w','MyProject | My Project')
    tags = {('b',''):'separate',('a','m2'):'decision'}
    offset = 0
    items = []
    while offset is not None:
        page = knowledge.evidence_page(data,tags,offset=offset,budget=965)
        assert len(json.dumps(page,ensure_ascii=False)) <= 965
        assert page['matching_messages']==3 and page['undated']==1
        items.extend(page['passages'])
        offset = page['next_offset']
    assert [x['message_id'] for x in items]==['m1','m2','m4']
    assert items[1]['personal_label']=='decision'
    assert knowledge.evidence_page(data,{},newest=True)['passages'][0]['message_id']=='m2'
    assert knowledge.evidence_page(data,{},platform='codex')['matching_messages']==1


@pytest.mark.parametrize('indexed',[False,True])
def test_work_stream_correlates_with_valid_json_pages(tmp_path,monkeypatch,indexed):
    import json
    from fastapi.testclient import TestClient
    from scia_api.app import create_app
    from scia_api.model_gateway_v2 import ModelGatewayV2, GatewayEvent, ToolCall
    pages=[]
    def fake(route,messages,tools):
        matches=[m['content'] for m in messages if isinstance(m.get('content'),str)
                 and m['content'].startswith("TOOL RESULT (correlate_across_threads")]
        if matches:
            pages.append(json.loads(matches[-1].split("\n",1)[1]))
        if len(pages)<2:
            yield GatewayEvent(kind="tool_call",tool_call=ToolCall(id="call"+str(len(pages)),
                name="correlate_across_threads",arguments={"topic":"RareName | NewAlias",
                    "offset":pages[-1]["next_offset"] if pages else 0,"max_threads":30}))
        else:
            yield GatewayEvent(kind="delta",text="Found the matches")
        yield GatewayEvent(kind="done",prompt_tokens=50,completion_tokens=10,cost_usd=0.0001,model="mock")
    for store in (knowledge.archive_store,knowledge.tenant_archive_store):
        monkeypatch.setattr(store,'DB_PATH',tmp_path/'archive.db')
        store.initialize()
    monkeypatch.setenv('OPENROUTER_API_KEY','sk-or-test-key-1234567890')
    app=create_app(mode='local',data_dir=tmp_path/'app',gateway=ModelGatewayV2(monthly_budget_usd=10,transport_fn=fake))
    app.state.runtime.repo.import_conversations("local",[dict(title="Report",messages=[
        dict(role="user",content=f"RareName {i} "+("a"*220)) for i in range(35)])],
        filename="test.json",platform="claude")
    with TestClient(app) as client:
        if indexed:
            res=client.post('/api/v2/archive/knowledge',json=dict(query='RareName | NewAlias'))
            assert res.status_code==200, res.status_code
            api._jobs[res.json()['job']]['future'].result(timeout=10)
            monkeypatch.setattr(knowledge,'scan',lambda *args,**kw:pytest.fail('rescanned'))
        response=client.post('/api/v2/work/stream',json=dict(prompt='Trace RareName',provider='openrouter',
                                                           model='auto',billed='platform'))
    assert response.status_code==200 and len(pages)==2
    assert ('indexed_at' in pages[0]) == indexed
    assert pages[0]['matching_messages']==35 and pages[0]['next_offset']==pages[1]['offset']
    ids=[e['message_id'] for page in pages for e in page['passages']]
    assert len(set(ids))==len(ids)>1


def test_brief_requires_evidence_and_distinguishes_wording(runtime):
    with runtime.repo.db.connect() as db:
        db.execute("UPDATE messages SET content='MyProject was designed to restore archives' WHERE id='m1'")
        db.execute("UPDATE messages SET content='MyProject was approved by us. What if we change it?' WHERE id='m2'")
        db.execute("UPDATE messages SET content='MyProject objective is to sell ads' WHERE id='m3'")
    s=NS(workspace_id='w',user_id='owner')
    def trace(**params):
        return api.trace(api.RequestView(**params),s,runtime)
    job=trace(query='MyProject')['job']
    api._jobs[job]['future'].result(timeout=5)
    brief=trace(job=job,mode='brief')
    assert all(not x['personal'] for x in brief['items'])
    assert [x['mid'] for x in brief['items'] if x['section']=='purpose']==['m1']
    assert trace(job=job,cue='question')['matches']==1
    revised=trace(job=job,change='rejected',cid='a',mid='m2',mode='brief')
    assert not any(x['section']=='decision' for x in revised['items'])
    assert revised['items'][-1]['section']=='rejected' and revised['items'][-1]['personal']


def test_map_has_explainable_neighbors_and_rejects_filename_only(runtime):
    data = knowledge.scan(runtime,'w','MyProject | My Project')
    peers = knowledge.neighbors(data,'MyProject | My Project',{},'a','m1')
    assert [(e['cid'],e['connections']) for e in peers] == [('b',['Identical file bytes · same.pdf'])]
    assert knowledge.neighbors(data,'MyProject | My Project',{('b',''):'separate'},'a','m1') == []
    with runtime.repo.db.connect() as db:
        db.execute("UPDATE messages SET content='MyProject riverbed mineralogy' WHERE id IN ('m1','m4')")
    data = knowledge.scan(runtime,'w','MyProject')
    peers = knowledge.neighbors(data,'MyProject',{},'a','m1')
    assert peers[1]['cid']=='c' and 'mineralogy' in peers[1]['connections'][0]


def test_slow_semantic_scan_allows_exact_lookup_and_stop(runtime,monkeypatch):
    from threading import Event
    started,release=Event(),Event()
    original=knowledge.scan
    def paused(rt,ws,topic,allowed,progress,semantic,tags):
        if semantic:
            started.set()
            release.wait(10)
            progress(25)
        return original(rt,ws,topic,allowed,progress,False,tags)
    monkeypatch.setattr(knowledge,"scan",paused)
    s=NS(workspace_id='w',user_id='owner')
    def trace(**params):
        return api.trace(api.RequestView(**params),s,runtime)
    job=trace(query='MyProject',semantic=True)['job']
    try:
        assert started.wait(2)
        api._jobs[job]['last'] -= 1200
        assert api.suggestions('',s,runtime)['recent']['job']==job
        assert api.suggestions('',NS(workspace_id='w',user_id='other'),runtime)['recent'] is None
        assert trace(job=job)['running']
        assert trace(query='MyProject',semantic=True)['job']==job
        exact=trace(query='MyProject')['job']
        api._jobs[exact]['future'].result(timeout=3)
        assert trace(job=exact)['threads']==2
        assert trace(job=job,change='stop')['stopped']
    finally:
        release.set()
    with pytest.raises(InterruptedError):
        api._jobs[job]['future'].result(timeout=5)
