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

    def index(self):
        from scia_api import evidence as e
        from types import SimpleNamespace
        from contextlib import nullcontext
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.executescript(e.SCHEMA)
        runtime=SimpleNamespace(legacy_data_bridge=False,repo=SimpleNamespace(
            db=SimpleNamespace(connect=lambda:nullcontext(self.db))))
        e.replace(db,0,'c','test','claude','1',*self.read())
        return db,runtime

    def test_index(self):
        from scia_api import evidence as e
        db,runtime=self.index()
        def find(**kw):
            return e.search(db,runtime,'w','seed class intelligence architecture',**kw)
        self.assertEqual(find()['results'][0]['mid'],'root')
        self.assertEqual(find(allowed=set())['matches'],0)
        self.assertEqual(find(role='assistant')['matches'],0)
        self.assertIsNone(db.execute('SELECT body FROM words LIMIT 1').fetchone()[0])
        self.db.execute("UPDATE messages SET content='edited' WHERE id='root'")
        self.assertEqual(find()['stale'],1)
        e.replace(db,0,'c','test','claude','2',*self.read())
        self.assertEqual(find()['matches'],0)
        self.assertEqual(e.search(db,runtime,'w','edited')['matches'],1)


    def test_local_modules(self):
        from scia_api import evidence as e
        from scia_api.module_system import CANONICAL_MODULE_SET_SLUGS
        db,_=self.index()
        e.classify(db)
        self.assertEqual(set(e.RULES),set(CANONICAL_MODULE_SET_SLUGS))
        self.assertEqual(e.catalog(db)['modules'],{'scia':1,'software-and-platforms':1})
        self.assertEqual(e.catalog(db,set())['modules'],{})
        e.replace(db,0,'c','x','y',None,{},[])
        self.assertEqual(e.catalog(db)['threads'],0)

    def test_empty_records_are_separate_from_unassigned(self):
        from scia_api import evidence as e
        db,_=self.index()
        e.replace(db,0,'empty','Empty','claude','1',{},[])
        data=e.catalog(db)
        self.assertEqual((data['threads'],data['searchable'],data['empty']),(2,1,1))
        self.assertEqual(data['modules']['unassigned'],1)
        self.assertEqual(e.catalog(db,{'empty'})['modules'],{})


    def test_graph(self):
        from scia_api import evidence as e
        db,_=self.index()
        e.classify(db)
        g=e.neighborhood(db,query='seed class',module='scia')
        self.assertEqual(g['platforms'],{'claude':1})
        self.assertEqual(g['nodes'][0]['mid'],'root')
        self.assertIn('software-and-platforms',g['modules'])
        self.assertFalse(e.neighborhood(db,allowed=set())['nodes'])
        self.assertFalse(e.neighborhood(db,query='database',role='human')['nodes'])
        self.assertEqual(e.neighborhood(db,module='software-and-platforms')['nodes'][0]['mid'],'a')


    def test_semantic(self):
        from scia_api import evidence as e
        import numpy
        class Encoder:
            np=numpy
            def encode(self,texts):
                v=numpy.zeros((1,256))
                v[0,int('database' in texts[0] or 'sql' in texts[0])]=1
                return v
        db,runtime=self.index()
        enc=Encoder()
        e.embed(db,1,self.read()[1],enc)
        self.assertEqual(e.similar(db,runtime,'w','sql',enc)[0]['mid'],'a')
        self.assertFalse(e.similar(db,runtime,'w','sql',enc,allowed=set()))
        e.replace(db,0,'c','x','y',None,{},[])
        self.assertEqual(db.execute('select count(*) from embeddings').fetchone()[0],0)

