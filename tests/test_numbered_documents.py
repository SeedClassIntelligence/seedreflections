import sqlite3
import unittest
from unittest.mock import patch
from scia_api import evidence, numbered_documents as docs


class CollectionTests(unittest.TestCase):
    def test_retrieval_intent(self):
        for prompt in ("Give me all 43 SeedFlow methodologies", "All SeedFlow descriptions verbatim",
                       "Show me the full descriptions of the 43 SeedFlow methodologies"):
            self.assertTrue(docs.wants_originals(prompt))
            self.assertEqual(docs.requested(prompt), 43)
        self.assertFalse(docs.wants_originals("Summarize all 43 full SeedFlow descriptions"))
        self.assertFalse(docs.wants_originals("Give me all 43 SeedFlow methodologies, titles only"))

    def test_complete_scoped_and_ambiguous(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(evidence.SCHEMA)
        db.execute("INSERT INTO threads VALUES(1,0,'c','MIKH','chatgpt','','')")
        bodies = {}
        def add(n, branch='active'):
            i = len(bodies)+1
            bodies[i] = f'# SeedFlow\n### SF-{n:02} — Title\n**Position:** {n:02} of 43\n' + 'details '*100
            db.execute("INSERT INTO passages(pid,tid,ordinal,branch,kind) VALUES(?,1,?,?,'message')",(i,i,branch))
            db.execute('INSERT INTO words(rowid,body) VALUES(?,?)',(i,bodies[i]))
        p = 'Locate the fully descriptive SeedFlow 43 methodologies'
        def lookup(scope=None):
            return docs.scan(db,None,'w',p,scope,docs.requested(p))
        with patch.object(evidence,'source_body',side_effect=lambda r,w,row:bodies[row['pid']]):
            for n in range(1,44):
                add(n)
            add(1,'alternate')
            self.assertEqual(lookup()['ordinals'],list(range(1,44)))
            self.assertIsNone(lookup(set()))
            bodies[3] = ''
            add(2)
            result = lookup({'c'})
            self.assertIn('Missing positions — 3',result['text'])
            self.assertIn('Ambiguous positions excluded below — 2',result['text'])
            self.assertEqual(len(result['ordinals']),41)
            self.assertNotIn('originals',result)
        self.assertIsNone(docs.requested('What is SCIA?'))
