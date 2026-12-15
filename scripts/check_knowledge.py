"""Read-only check of one hosted SQLite archive. Emit counts only."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch


def check(source, query, semantic=False):
    from scia_api import knowledge
    from scia_api.routers import knowledge as views
    from scia_store.migrations import SQLiteDatabase

    def connect():
        return closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True))

    with connect() as db:
        scopes = db.execute("SELECT DISTINCT workspace_id FROM tenant_conversations LIMIT 2").fetchall()
        if len(scopes) != 1:
            raise ValueError("Supply a single populated hosted workspace copy")
        ws = scopes[0][0]
    session = SimpleNamespace(workspace_id=ws,user_id="isolated-check")
    with tempfile.TemporaryDirectory() as scratch, patch.object(knowledge.tenant_archive_store,"_connect",connect):
        rt = SimpleNamespace(repo=SimpleNamespace(db=SQLiteDatabase(Path(scratch)/"scratch.db")),legacy_data_bridge=True)
        start = monotonic()
        groups = views.suggestions('',session,rt)
        report = dict(names=groups['topic_count'],shared_files=groups['file_count'])
        if groups['files']:
            g = groups['files'][0]
            assert len(knowledge.scan(rt,ws,g['query'])['events']) == g['threads']

        def trace(**params):
            return views.trace(views.RequestView(**params),session,rt)

        job = trace(query=query,semantic=semantic)['job']
        while trace(job=job).get('running'):
            from concurrent.futures import wait
            wait([views._jobs[job]['future']], timeout=30)
        data = views._jobs[job]['future'].result()
        result = trace(job=job)
        hits = data['events']
        candidates = data.get('candidates', [])
        if semantic:
            assert not {e['cid'] for e in candidates} & {e['cid'] for e in hits}
            assert trace(job=job,mode='related',broader=True)['total'] == len(candidates)
            report.update(index=data['index'], weaker=result['weaker'], verified_suggestions=len(candidates),
                          suggestion_sources=len({e['platform'] for e in candidates}))
        report['brief_categories'] = trace(job=job,mode='brief')['total']
        if not hits and not candidates:
            raise ValueError("Choose a subject with stored evidence")
        assert result['matches']==len(hits)
        report.update(messages_checked=data['scanned'], matches=len(hits), threads=result['threads'],
                      sources=len(result['distribution']), undated=result['undated'], repeats=result['repeats'],
                      scan_seconds=round(monotonic()-start,2))
        with connect() as db:
            for e in hits + candidates:
                keys = (ws,e['cid'],e['mid'])
                row = db.execute("""SELECT content FROM tenant_messages
                    WHERE workspace_id=? AND conversation_id=? AND id=?""",keys).fetchone()
                if not row:
                    row = db.execute("""SELECT json_extract(j.value,'$.content') FROM thread_paths p
                        JOIN json_each(p.graph,'$.supplemental') j WHERE workspace_id=? AND conversation_id=?
                        AND json_extract(j.value,'$.id')=?""",keys).fetchone()
                assert row and e['snippet'] in row[0]
        report['verified_excerpts'] = len(hits)
        if candidates:
            first=candidates[0]
            for action, delta in [('link',1),('unlink',0)]:
                changed=trace(job=job,change=action,cid=first['cid'],mid=first['mid'])
                assert changed['threads']==result['threads']+delta
        if hits:
            first = hits[0]
            for action, expected in [('separate',result['threads']-1), ('restore',result['threads'])]:
                assert trace(job=job,change=action,cid=first['cid'],mid=first['mid'])['threads']==expected
        offset = pages = 0
        while hits and offset is not None:
            page = knowledge.evidence_page(data,{},offset=offset)
            assert len(json.dumps(page,ensure_ascii=False))<=8000
            expected = hits[offset:offset+len(page['passages'])]
            assert [(x['cid'],x['mid']) for x in expected] == [
                (x['conversation_id'],x['message_id']) for x in page['passages']]
            assert expected and page['next_offset']==(offset+len(expected) if offset+len(expected)<len(hits) else None)
            pages += 1
            offset = page['next_offset']
        report.update(assistant_pages=pages,personal_undo=True)
        return report


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("query")
    parser.add_argument('--semantic',action='store_true')
    args = parser.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory() as root:
        os.environ["SEED_REFLECTIONS_DATA_DIR"] = root
        print(json.dumps(check(args.source,args.query,args.semantic)))
