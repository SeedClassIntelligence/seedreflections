from types import SimpleNamespace as NS
import json
import pytest

from scia_api import knowledge, topic_catalog as catalog
from scia_api.routers import knowledge as api
from tests.test_knowledge import runtime


def test_topics_reopen_without_scan_and_stay_personal(runtime, monkeypatch):
    key=(id(runtime),'w','owner','')
    report=catalog.organize(runtime,key,None,['myproject','original'])
    assert report['organized']==['myproject','original']
    monkeypatch.setattr(knowledge,'scan',lambda *args:pytest.fail('archive rescanned'))
    assert set(catalog.recent(runtime,key,None))=={'myproject','original'}
    assert not catalog.page(runtime,key,{'a'},'myproject',{})
    for wrong in [(1,'other','owner',''), (1,'w','other',''), (1,'w','owner','project')]:
        assert not catalog.page(runtime,wrong,None,'myproject',{})
    fresh=(0,'w','owner','')
    data=catalog.page(runtime,fresh,None,'myproject',{})
    assert data['total']==3
    assert data['platforms']=={'claude':2,'codex':1}
    assert catalog.page(runtime,key,None,'myproject',{},platform='codex')['items'][0]['mid']=='m3'
    assert {r['platform'] for r in data['items']}=={'claude','codex'}
    revision=catalog.page(runtime,fresh,None,'myproject',{},group='revision')
    assert [e['mid'] for e in revision['items']]==['m2']
    assert next(e for e in data['items'] if e['mid']=='m1')['nearby'][0]['mid']=='m2'
    tags={('a','m1'):'decision',('b',''):'separate'}
    packet=catalog.packet(runtime,fresh,None,'myproject',tags,8000)
    assert packet['matching_messages']==2
    assert all(e['conversation_id']=='a' for e in packet['passages'])
    assert any(e['personal_label']=='decision' for e in packet['passages'])
    assert not catalog.packet(runtime,fresh,None,'myproject',tags,10)
    assert not catalog.page(runtime,fresh,None,'unknown',{})
    with runtime.repo.db.connect() as db:
        db.execute("UPDATE messages SET content='corrected' WHERE id='m1'")
    assert catalog.page(runtime,fresh,None,'myproject',{}) is None


def test_recovered_turn_scope_and_interrupted_batch(runtime):
    key=(1,'w','member','p')
    with runtime.repo.db.connect() as db:
        db.execute('CREATE TABLE thread_paths(workspace_id,conversation_id,graph)')
        db.execute("INSERT INTO thread_paths VALUES ('w','a',?)",(json.dumps(dict(supplemental=[
            dict(id='restored',role='user',ordinal=5,content='MyProject branch',created_at='2024-01-01')])),))
    def stop(n):
        raise InterruptedError()
    with pytest.raises(InterruptedError):
        catalog.organize(runtime,key,{'a'},['myproject'],stop)
    assert not catalog.recent(runtime,key,{'a'})
    catalog.organize(runtime,key,{'a'},['myproject'])
    data=catalog.page(runtime,key,{'a'},'myproject',{})
    assert data['total']==3
    assert [r['mid'] for r in data['items'] if r['supplemental']]==['restored']
    assert not catalog.page(runtime,key,{'b'},'myproject',{})
    assert not catalog.page(runtime,key,None,'myproject',{})


def test_router_persists_alias_trace_and_filters(runtime):
    s=NS(workspace_id='w',user_id='owner')
    def trace(**args):
        return api.trace(api.RequestView(**args),s,runtime)
    query='MyProject | My Project'
    jid=trace(query=query)['job']
    api._jobs[jid]['future'].result(timeout=8)
    def cards(**args):
        return trace(mode='cards',query=query,**args)['cards']
    assert cards()['total']==4
    trace(job=jid,change='separate',cid='a',mid='m1')
    assert cards()['total']==2
    trace(job=jid,change='restore',cid='a',mid='m1')
    assert cards()['total']==4
    assert not trace(mode='cards',query='different')['cards']


def test_confirmed_links_are_checked_by_passage(runtime):
    key=(1,'w','m','')
    data=knowledge.scan(runtime,'w','MyProject')
    suggestion=data['events'].pop()
    suggestion['semantic']=True
    data['candidates']=[suggestion]
    catalog.remember(runtime,key,None,'myproject',data)
    assert catalog.page(runtime,key,None,'myproject',{})['total']==2
    pin=knowledge.link_identity(suggestion['mid'],suggestion['snippet'])
    tags={(suggestion['cid'],''):pin}
    assert catalog.page(runtime,key,None,'myproject',tags)['total']==3
    with runtime.repo.db.connect() as db:
        db.execute("UPDATE messages SET content='Edited' WHERE id=?",(suggestion['mid'],))
    assert catalog.page(runtime,key,None,'myproject',tags) is None


def test_priority_keeps_distinct_apps_and_paginates(runtime):
    key=(2,'w','owner','')
    with runtime.repo.db.connect() as db:
        db.executemany("INSERT INTO messages VALUES('a',?,?,'user','2025-03-07',?,'w')",
                       [(f'p{i}',10+i,f'MyProject we decided on route {i}') for i in range(30)])
        db.execute("UPDATE messages SET content='MyProject another viewpoint' WHERE id='m3'")
    catalog.organize(runtime,key,None,['myproject'])
    first=catalog.page(runtime,key,None,'myproject',{})
    assert first['next_offset']==12
    assert {e['platform'] for e in first['items']}=={'claude','codex'}
    ids=[]
    cursor=0
    while cursor is not None:
        part=catalog.packet(runtime,key,None,'myproject',{},2500,offset=cursor)
        assert len(json.dumps(part,ensure_ascii=False))<=2500
        ids.extend(e['message_id'] for e in part['passages'])
        cursor=part['next_offset']
    assert len(ids)==len(set(ids))==33


def test_recurring_names_route_and_unavailable_index(runtime,monkeypatch):
    s=NS(workspace_id='w',user_id='owner')
    def trace(**params):
        return api.trace(api.RequestView(**params),s,runtime)
    job=trace(mode='organize')['job']
    api._jobs[job]['future'].result(timeout=10)
    assert 'myproject' in trace(job=job)['organized']
    assert trace(mode='cards',query='MyProject')['cards']['total']==3
    def unavailable(*args,**kw):
        raise OSError('disk unavailable')
    monkeypatch.setattr(catalog,'connect',unavailable)
    assert trace(mode='cards',query='MyProject')['cards'] is None
    job=trace(query='MyProject')['job']
    api._jobs[job]['future'].result(timeout=10)
    result=trace(job=job)
    assert result['catalog_error'] and result['matches']==3


def test_catalog_has_pages_even_without_title_suggestions(runtime):
    s=NS(workspace_id='w',user_id='owner')
    key,allowed=api.scope(runtime,s,'')
    events=knowledge.scan(runtime,'w','MyProject')['events']
    with catalog.connect(runtime,True) as db:
        for i in range(25):
            catalog.replace(db,key,allowed,f'item{i} | myproject',events)
    first=api.suggestions(session=s,runtime=runtime,search='item')
    last=api.suggestions(session=s,runtime=runtime,search='item',start=24)
    assert len(first['indexed'])==24 and first['more']
    assert len(last['indexed'])==1 and not last['more']
    assert not set(first['indexed']).intersection(last['indexed'])
