from contextlib import closing
import sqlite3
from types import SimpleNamespace as NS

import pytest
from scia_api import knowledge, semantic_model
from scia_store.migrations import SQLiteDatabase


@pytest.fixture
def sample(tmp_path):
    if not (semantic_model.directory()/'model.safetensors').is_file():
        pytest.skip("Install pinned encoder with python scia_api/semantic_model.py")
    db = SQLiteDatabase(tmp_path/'primary.db')
    with db.connect() as c:
        c.executescript("""
        CREATE TABLE conversations(id,title,platform,workspace_id);
        CREATE TABLE messages(conversation_id,id,ordinal,role,created_at,content,workspace_id);
        INSERT INTO conversations VALUES ('a','Lost','claude','w'),('b','Storage','codex','w'),
          ('c','Billing','neon','w'),('d','Other','chatgpt','other');
        INSERT INTO messages VALUES
          ('a','m1',0,'user','2025-03-01','Recover deleted files','w'),
          ('b','m2',0,'user','2025-03-02','How can I restore my lost documents from a backup?','w'),
          ('c','m3',0,'assistant','2025-03-03','We need payment automation','w'),
          ('d','m4',0,'assistant','2025-03-04','How can I restore my lost documents from a backup?','other'),
          ('c','m5',1,'tool','2025-03-05','How can I restore my lost documents from a backup?','w');
        """)
    return NS(repo=NS(db=db),legacy_data_bridge=False)


def test_real_encoder_reuse_and_edits(sample):
    def run(ids=None):
        return knowledge.scan(sample,'w','recover deleted files',allowed=ids,semantic=True)
    first=run()
    assert [e['cid'] for e in first['events']]==['a']
    assert [e['mid'] for e in first['candidates']]==['m2']
    assert first['index']['encoded']==3 and run()['index']['reused']==3
    assert not run({'c'})['candidates']
    with sample.repo.db.connect() as db:
        db.execute("UPDATE messages SET content='Pay invoices this week' WHERE id='m2'")
    final=run()
    assert not final['candidates'] and final['index']['encoded']==1
    assert run(set())['scanned']==0


def test_integrity_guard(tmp_path,monkeypatch):
    monkeypatch.setenv('SEED_SEMANTIC_MODEL_DIR',str(tmp_path))
    (tmp_path/'tokenizer.json').write_bytes(b'wrong encoder')
    with pytest.raises(ValueError,match='checksum'):
        semantic_model.Encoder()


def test_confirmation_and_rejection_survive_rescan(sample):
    from scia_api.routers import knowledge as api
    session=NS(workspace_id='w',user_id='owner')
    def trace(**params):
        return api.trace(api.RequestView(**params),session,sample)
    def start():
        jid=trace(query='Recover deleted files',semantic=True)['job']
        api._jobs[jid]['future'].result(timeout=10)
        return jid
    job=start()
    assert trace(job=job)['threads']==1
    assert trace(job=job,mode='related')['suggested']==1
    assert trace(job=job,change='link',cid='b',mid='m2')['threads']==2
    exact=trace(query='Recover deleted files')['job']
    data=api._jobs[exact]['future'].result(timeout=10)
    assert trace(job=exact)['threads']==2
    tags=api.marks(sample,(id(sample),'w','owner',''),'recover deleted files')
    assert knowledge.evidence_page(data,tags)['passages'][1]['match']=='confirmed connection'
    assert knowledge.evidence_page(data,{})['matching_messages']==1
    job=start()
    assert trace(job=job,mode='linked')['items'][0]['confirmed']
    assert trace(job=job,change='separate',cid='b',mid='m2')['threads']==1
    job=start()
    assert trace(job=job,mode='related')['total']==0
    assert trace(job=job,mode='separate')['total']==1
    assert trace(job=job,mode='related',change='restore',cid='b',mid='m2')['total']==1
    with pytest.raises(api.HTTPException):
        trace(job=job,change='link',cid='d',mid='m4')


def test_read_only_proof(tmp_path,sample):
    from scripts.check_knowledge import check
    import hashlib
    source=tmp_path/'proof.db'
    with closing(sqlite3.connect(source)) as c:
        c.executescript("""
        CREATE TABLE tenant_conversations(id,title,platform,workspace_id);
        CREATE TABLE tenant_messages(conversation_id,id,ordinal,role,created_at,content,workspace_id);
        INSERT INTO tenant_conversations VALUES ('a','Lost','claude','w'),('b','Storage','codex','w');
        INSERT INTO tenant_messages VALUES
          ('a','m1',0,'user','2025-03-01','Recover deleted files','w'),
          ('b','m2',0,'user','2025-03-02','How can I restore my lost documents from a backup?','w');
        """)
    before=hashlib.sha256(source.read_bytes()).digest()
    report=check(source,'recover deleted files',True)
    assert report['verified_excerpts']==report['verified_suggestions']==1
    assert before==hashlib.sha256(source.read_bytes()).digest()


def test_operator_index_is_scoped_persistent_and_read_only(sample, tmp_path):
    from scripts.index_workspace import build
    import hashlib
    src=tmp_path/'archive.db'
    with closing(sqlite3.connect(src)) as db:
        db.executescript("""
        CREATE TABLE tenant_conversations(id,title,platform,workspace_id);
        CREATE TABLE tenant_messages(conversation_id,id,ordinal,role,created_at,content,workspace_id);
        INSERT INTO tenant_conversations VALUES ('z','Z','browser','w');
        INSERT INTO tenant_messages VALUES ('z','m6',0,'user','2025-03-01','Find the archived proposal','w');
        """)
    import shutil
    dst=tmp_path/'unified.db'
    shutil.copyfile(sample.repo.db.db_path, dst)
    def hashes():
        return [hashlib.sha256(p.read_bytes()).digest() for p in (src,dst)]
    before=hashes()
    def run():
        return build(tmp_path,tmp_path/'index',None,'recover deleted files',1)
    first=run()
    assert first['encoded']==4 and first['threads']==4
    warm=run()
    assert warm['encoded']==0 and warm['reused']==4 and hashes()==before
    with closing(sqlite3.connect(src)) as db:
        db.execute("INSERT INTO tenant_conversations VALUES ('y','Y','browser','private')")
        db.commit()
    with pytest.raises(ValueError):
        run()


def test_broader_recall_does_not_promote_weak_hits(sample):
    from scia_api.routers import knowledge as api
    with sample.repo.db.connect() as db:
        db.execute("UPDATE messages SET content='When is my invoice due?' WHERE id='m2'")
    session=NS(workspace_id='w',user_id='owner')
    def trace(**params):
        return api.trace(api.RequestView(**params),session,sample)
    job=trace(query='payment deadline',semantic=True)['job']
    api._jobs[job]['future'].result(timeout=10)
    assert 'b' not in {e['cid'] for e in trace(job=job,mode='related')['items']}
    broad=trace(job=job,mode='related',broader=True)
    assert any(e['cid']=='b' and e['exploratory'] for e in broad['items'])
    assert trace(job=job,broader=True)['matches']==0
    data=api._jobs[job]['future'].result()
    data['anchors']={'a':{'hash':'a.pdf'},'b':{'hash':'b.pdf'}}
    # Use an explicit starting point with a shared file for the map.
    data['events']=knowledge.scan(sample,'w','Recover deleted files')['events']
    def peers(**options):
        return trace(job=job,mode='neighbors',cid='a',mid='m1',**options)['items']
    assert not peers()
    assert peers(broader=True)[0]['cid']=='b'
    trace(job=job,change='link',cid='b',mid='m2')
    assert peers()[0]['confirmed']
