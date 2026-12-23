import sqlite3
from scia_api import subject_index as si


def test_filter_preexisting_index_and_keep_explicit_search():
    with sqlite3.connect(':memory:') as db:
        db.executescript(si.SCHEMA)
        db.executemany("INSERT INTO subject_directory VALUES(?,?,?,?,?,?)",
                       [('w',i,name,4,2,10) for i,name in enumerate(
                        ['all','you','current','available tabs','strokewidth','mikh'])])
        assert [r['name'] for r in si.subjects(db,'w')] == ['mikh']
        assert si.subjects(db,'w',search='current')[0]['name'] == 'current'
    db.close()
