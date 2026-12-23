import sqlite3
import json
import unittest
from scia_api.evidence_source import read_thread
from scia_api.module_system import chunk_turns


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.db = db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE messages(workspace_id,conversation_id,id,ordinal,role,created_at,content);
        CREATE TABLE thread_paths(workspace_id,conversation_id,graph);
        INSERT INTO messages VALUES('w','c','root',0,'user','2020-01-01','Seed-Class Intelligence Architecture');
        INSERT INTO messages VALUES('w','c','a',1,'assistant','','build a database');
        INSERT INTO messages VALUES('w','c','b',2,'assistant','','alternative answer');
        INSERT INTO messages VALUES('other','c','bad',3,'user','','private');
        """)
        self.graph = dict(parents=dict(root=None,a='root',b='root'),tips=['a','b'],
                          ordinals=dict(root=0,a=1,b=2),current=None,bad=False)
        db.execute("INSERT INTO thread_paths VALUES('w','c',?)", (json.dumps(self.graph),))

    def read(self):
        return read_thread(self.db,'',True,'w',{'thread_paths'},'c')

    def test_paths_and_direct_link(self):
        import thread_paths
        receipt, items = self.read()
        self.assertEqual(receipt['messages'],3)
        self.assertEqual({i.branch for i in items},{'unresolved'})
        self.assertEqual(thread_paths.project(self.db,'w','c',around='b')[1],[0,2])
        self.graph['current']='a'
        self.db.execute('UPDATE thread_paths SET graph=?',(json.dumps(self.graph),))
        self.assertEqual([i.branch for i in self.read()[1]],['active','active','alternate'])

    def test_large_turn(self):
        s='example '*9000
        chunks=chunk_turns([dict(text=s,turn_id='x')])
        self.assertEqual(''.join(c[0]['text'] for c in chunks),s)
