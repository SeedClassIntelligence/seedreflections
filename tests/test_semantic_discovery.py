from pathlib import Path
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
