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
    assert trace(job=job,change='saved')['saved']
    assert trace(job=job,change='decision',cid='a',mid='m2',mode='marked')['items'][0]['mid']=='m2'
    assert trace(job=job,change='separate',cid='b',mid='m3')['threads']==1
    job=start()
    assert trace(job=job)['threads']==1 and trace(job=job,mode='separate')['threads']==1
    assert trace(job=job,change='restore',cid='b',mid='m3')['threads']==2
    assert trace(job=job,mode='timeline',hide_repeats=True)['total']==2
    other=NS(workspace_id='w',user_id='other')
    with pytest.raises(HTTPException):
        api.trace(api.RequestView(job=job),other,runtime)
    assert api.suggestions('',other,runtime)['saved']==[]
