"""Check a workspace's derived addresses against an offline archive copy.

    python scripts/verify_subject_index.py --data BACKUP_DIR --workspace WORKSPACE_ID

Requires unified.db, the source archive.db if used, and topic-catalog/. Reports
aggregate counts only. Refuses to write or repair the sources or index.
"""
import argparse
from contextlib import closing, ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scia_api import auto_topics, knowledge, subject_index, topic_catalog


def verify_directory(db,owner):
    """Compare every rank and scoped counter with a direct group of source pointers."""
    from itertools import zip_longest
    if 'subject_directory' not in knowledge.tables(db):
        raise ValueError('Ranked directory missing')
    stored=db.execute("""SELECT name,threads,apps,messages FROM subject_directory
                         WHERE owner=? ORDER BY rank""",(owner,))
    expected=db.execute("""SELECT s.name,count(*),count(DISTINCT t.app),sum(length(s.refs))/?
        FROM subject_terms s JOIN subject_threads t ON t.tid=s.tid
        WHERE t.owner=? GROUP BY s.name ORDER BY 3 DESC,2 DESC,4 DESC,1""",
        (subject_index.REF.size,owner))
    total=recurring=across=0
    for a,b in zip_longest(stored,expected):
        if a is None or b is None or tuple(a)!=tuple(b):
            raise ValueError('Ranking differs from source pointers')
        total+=1
        recurring+=a[1]>1
        across+=a[2]>1
    return dict(ranked=total,recurring=recurring,across=across)


def verify(runtime, ws):
    state=auto_topics.state(runtime,ws,details=True)
    if not state or state['revision']!=topic_catalog.current_revision(runtime,ws):
        raise ValueError('Missing index or different import generation')
    inventory=auto_topics.inventory(runtime,ws)
    if inventory!=state['inventory']:
        raise ValueError('Conversation metadata differs from indexed snapshot')
    threads=set()
    covered=turn_count=referenced=addresses=invalid=0
    with topic_catalog.connect(runtime) as db, ExitStack() as stack:
        directory=verify_directory(db,topic_catalog.workspace_owner(ws))
        if directory['ranked']!=state['subject_count']:
            raise ValueError('Subject count differs from index generation')
        sources=[]
        for factory,prefix,scoped in knowledge.sources(runtime,ws):
            source=stack.enter_context(factory())
            schema=knowledge.tables(source)
            sources.append((source,prefix,scoped,schema))
        for tid,cid,app,packed in db.execute('SELECT tid,cid,app,turns FROM subject_threads WHERE owner=?',
                                             (topic_catalog.workspace_owner(ws),)):
            threads.add(cid)
            turns=json.loads(zlib.decompress(packed))
            hits={}
            for name,refs in db.execute('SELECT name,refs FROM subject_terms WHERE tid=?',(tid,)):
                for idx,start,width,_ in subject_index.REF.iter_unpack(refs):
                    if idx>=len(turns):
                        raise ValueError('Address outside indexed turns')
                    hits.setdefault(idx,[]).append((name,start,width))
                    addresses+=1
            covered+=bool(hits)
            by_mid={(turns[idx][1],turns[idx][0]):idx for idx in hits}
            if len(by_mid)!=len(hits):
                raise ValueError('Non-unique message address')
            referenced+=len(hits)
            for store,(source,prefix,scoped,schema) in enumerate(sources):
                if prefix+'messages' not in schema:
                    continue
                for branch,_,mid,num,role,date,body in knowledge.message_rows(
                        source,prefix,scoped,ws,schema,{cid:app},{cid}):
                    turn_count+=1
                    idx=by_mid.pop((store,mid),None)
                    if idx is None:
                        continue
                    expected=[mid,store,int(branch),num,role or 'unknown',knowledge.stamp(date),
                              sha256(body.encode()).hexdigest()]
                    if turns[idx]!=expected:
                        invalid+=len(hits[idx])
                        continue
                    invalid+=sum(name not in body[pos:pos+width].lower() for name,pos,width in hits[idx])
            if by_mid:
                raise ValueError('Missing source message')
    if threads!=set(inventory) or addresses!=state['addresses']:
        raise ValueError('Incomplete conversation inventory or incorrect address count')
    return dict(threads=len(threads),threads_with_hits=covered,source_messages=turn_count,
                referenced_messages=referenced,subjects=state['subject_count'],addresses=addresses,
                invalid_addresses=invalid,**directory)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--workspace',required=True)
    args=parser.parse_args()
    def source(name):
        return closing(sqlite3.connect((args.data/name).resolve().as_uri()+'?mode=ro',uri=True))
    primary=SimpleNamespace(db_path=args.data/'unified.db',connect=lambda:source('unified.db'))
    runtime=SimpleNamespace(repo=SimpleNamespace(db=primary),
        legacy_data_bridge=(args.data/'archive.db').is_file(),tenant_archive_connect=lambda:source('archive.db'))
    if args.workspace=='local':
        knowledge.archive_store._connect=lambda:source('archive.db')
    report=verify(runtime,args.workspace)
    print(json.dumps(report))
    return int(bool(report['invalid_addresses']))


if __name__=='__main__':
    sys.exit(main())
