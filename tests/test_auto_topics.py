"""Exercise the actual import repository and the automatic catalog reader."""
from types import SimpleNamespace as NS

import pytest
from scia_api import auto_topics as auto, knowledge, topic_catalog as catalog
from scia_api.routers import knowledge as api
from scia_store import SQLiteDatabase, UnifiedArchiveRepository


@pytest.fixture
def runtime(tmp_path):
    repo = UnifiedArchiveRepository(SQLiteDatabase(tmp_path/"test.db"))
    rt = NS(repo=repo,legacy_data_bridge=False,mode='hosted')
    rt.import_organizer = auto.ImportOrganizer(rt)
    return rt


def ingest(rt, body, *, ws="work", title="Plan for RoseGarden", app="claude"):
    return rt.repo.import_conversations(ws, [dict(title=title,platform=app,source_platform=app,
             messages=[dict(role="user",content=body)])],platform=app)['conversation_ids'][0]


def read(rt, member="one", ws="work", topic="RoseGarden"):
    return api.trace(api.RequestView(query=topic,mode='cards'),
                     NS(workspace_id=ws,user_id=member),rt)['cards']


def test_automatic_index_is_incremental_restartable_and_isolated(runtime,monkeypatch):
    rt = runtime
    first = ingest(rt,"I want RoseGarden to thrive")
    ingest(rt,"RoseGarden private",ws="other")
    runner = rt.import_organizer
    runner.reconcile()
    assert read(rt)['total']==1
    assert read(rt,ws="other")['items'][0]['snippet']=="RoseGarden private"
    assert not read(rt,ws="missing")
    assert not catalog.recent(rt,(1,'work','one','project'),{first})
    assert not catalog.page(rt,(1,'work','one','project'),set(),'rosegarden',{})
    assert catalog.page(rt,(1,'work','one','project'),{first},'rosegarden',{})['total']==1
    key=(id(rt),'work','one','')
    api.marks(rt,key,'rosegarden',(first,'','separate'))
    assert not read(rt)
    assert read(rt,member='two')['total']==1
    catalog.remember(rt,key,None,'rosegarden',knowledge.scan(rt,'work','rosegarden'))
    second = ingest(rt,"RoseGarden correction",app="codex")
    # No fresh result until a new generation commits, even with a personal trace.
    assert not read(rt,member='two')
    rows = knowledge.message_rows
    seen=[]
    def check(*a,**kw):
        for row in rows(*a,**kw):
            seen.append(row[1])
            yield row
    monkeypatch.setattr(knowledge,'message_rows',check)
    auto.ImportOrganizer(rt).reconcile()
    assert seen==[second]
    assert read(rt)['total']==1
    assert read(rt)['items'][0]['mid']
    assert read(rt)['items'][0]['cid']==second
    assert read(rt,member='two')['total']==2
    assert len(read(rt,member='two')['platforms'])==2
    assert auto.state(rt,'work')['scanned']==1
    auto.ImportOrganizer(rt).reconcile()
    assert seen==[second]


def test_new_topic_backfills_and_updated_import_replaces_addresses(runtime):
    rt = runtime
    first = ingest(rt,'RoseGarden and DeepForest')
    rt.import_organizer.reconcile()
    assert read(rt,topic='deepforest')['total']==1  # The name occurs only in the body.
    ingest(rt,'DeepForest and RoseGarden',title='DeepForest',app='neon')
    rt.import_organizer.reconcile()
    assert read(rt,topic='deepforest')['total']==2
    with rt.repo.db.connect() as db:
        db.execute("INSERT INTO imports SELECT 'changed',workspace_id,filename,platform,sha256,conversation_count,message_count,coverage_json,created_at FROM imports LIMIT 1")
        db.execute("UPDATE conversations SET import_id='changed' WHERE id=?",(first,))
        db.execute("UPDATE messages SET content='RoseGarden new' WHERE conversation_id=?",(first,))
    rt.import_organizer.reconcile()
    assert read(rt,topic='deepforest')['total']==1
    assert read(rt)['total']==2
    assert any(e['snippet']=='RoseGarden new' for e in read(rt)['items'])
    assert auto.state(rt,'work')['scanned']==1


def test_failed_catalog_does_not_damage_import_or_publish_partial_results(runtime,monkeypatch):
    ingest(runtime,'RoseGarden first')
    runtime.import_organizer.reconcile()
    previous=auto.state(runtime,'work')
    ingest(runtime,'RoseGarden second')
    with monkeypatch.context() as m:
        def fail(*_,**kwargs):
            raise OSError('out of space')
        m.setattr(auto,'_store_thread',fail)
        runtime.import_organizer.reconcile()
        assert runtime.import_organizer.status('work')=='retrying'
        assert auto.state(runtime,'work')==previous
        assert not read(runtime)
        assert len(knowledge.scan(runtime,'work','rosegarden')['events'])==2
    runtime.import_organizer.reconcile()
    assert read(runtime)['total']==2


def test_concurrent_import_defers_publication(runtime):
    ingest(runtime,'RoseGarden first')
    def interrupt(_):
        if not getattr(interrupt,'done',False):
            interrupt.done=True
            ingest(runtime,'RoseGarden second')
    with pytest.raises(InterruptedError):
        auto.refresh(runtime,'work',catalog.current_revision(runtime,'work'),interrupt)
    assert auto.state(runtime,'work')['revision']!=catalog.current_revision(runtime,'work')
    assert not read(runtime)
    runtime.import_organizer.reconcile()
    assert auto.state(runtime,'work')['scanned']==1
    assert read(runtime)['total']==2


def test_automatic_subjects_do_not_compete_for_a_shared_match_limit():
    from scia_api import subject_index
    def simulated():
        for i in range(20001):
            text='WideSubject'
            if i<17000:
                text+=' AlphaTeam BetaTeam OtherTeam'
            yield 0,False,'thread',str(i),i,'user','2025-01-01',text
    _,groups,count=subject_index.encode(simulated(),set())
    assert count==20001
    assert len(groups['widesubject'])//subject_index.REF.size==20001
    assert sum(map(len,groups.values()))//subject_index.REF.size==71001


def test_personal_organizer_reads_all_requested_names(runtime):
    names=['project'+str(i) for i in range(35)]
    ingest(runtime,' '.join(names))
    report=catalog.organize(runtime,(1,'work','one',''),None,names)
    assert set(report['organized'])==set(names)


def test_automatic_status_is_private_and_worker_catches_up_without_notification(runtime):
    import time
    rt=runtime
    runner=auto.ImportOrganizer(rt,interval=0.1)
    rt.import_organizer=runner
    ingest(rt,'RoseGarden from an earlier import')
    def wait_for_index():
        stop=time.monotonic()+10
        while time.monotonic()<stop:
            if auto.state(rt,'work').get('revision')==catalog.current_revision(rt,'work'):
                return
            time.sleep(.05)
        pytest.fail('Automatic import check did not finish')
    runner.start()
    try:
        wait_for_index()
        ingest(rt,'RoseGarden from an import without a notification')
        wait_for_index()
        s=NS(user_id='one',workspace_id='work')
        result=api.suggestions(runtime=rt,session=s)
        assert result['automatic']['topics']==['rosegarden']
        assert result['indexed']==[]
        assert api.suggestions(runtime=rt,session=s,status_only=True)=={'automatic':result['automatic']}
        assert read(rt)['total']==2
        assert not api.suggestions(runtime=rt,session=NS(user_id='other',workspace_id='other'))['automatic']
    finally:
        runner.close()
    assert not runner.thread.is_alive()


def test_body_subjects_are_searchable_past_first_page_and_scoped(runtime):
    rt=runtime
    cid=ingest(rt,' '.join('DataHub'+str(i) for i in range(55)),title='Regular notes')
    ingest(rt,'I want to build a neighborhood water exchange for the city.',title='Notes',app='codex')
    ingest(rt,'I want to build a private thought ledger',title='Same',ws='private')
    rt.import_organizer.reconcile()
    s=NS(user_id='one', workspace_id='work')
    def browse(**kw):
        return api.suggestions(session=s,runtime=rt,**kw)
    first=browse()
    assert first['more'] and first['automatic']['count']>54
    all_names=set()
    start=0
    while True:
        page=browse(start=start)
        all_names.update(page['automatic']['topics'])
        if not page['more']:
            break
        start+=24
    assert {f'datahub{i}' for i in range(55)}<=all_names
    assert 'neighborhood water exchange' in all_names and 'private thought ledger' not in all_names
    assert read(rt,topic='neighborhood water exchange')['items'][0]['platform']=='codex'
    assert browse(search='water')['automatic']['topics']==['neighborhood water exchange']
    api.get_project_store(rt).add_conversations('work','test',[cid])
    assert browse(project='test',search='water')['automatic']['topics']==[]
    assert not api.trace(api.RequestView(project='test',mode='cards',query='neighborhood water exchange'),s,rt)['cards']


def test_plain_phrase_across_turns_and_recovered_text(runtime):
    rt=runtime
    cid=rt.repo.import_conversations('work',[dict(title='Ordinary chat',messages=[
        dict(role='user',content='Try the archival checksum tomorrow.'),
        dict(role='user',content='Does the archival checksum match?')])])['conversation_ids'][0]
    import json
    with rt.repo.db.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS thread_paths(workspace_id,conversation_id,graph)')
        db.execute("INSERT INTO thread_paths(workspace_id,conversation_id,graph) VALUES(?,?,?)",
                   ('work',cid,json.dumps(dict(supplemental=[dict(id='branch',role='user',ordinal=3,
                   content='RiverStone was our original intent',created_at='2024-02-04')]))))
    rt.import_organizer.reconcile()
    assert read(rt,topic='archival checksum')['total']==2
    assert read(rt,topic='RiverStone')['items'][0]['supplemental']


def test_hierarchy_history_and_personal_review(runtime):
    from fastapi import HTTPException
    rt=runtime
    notes=[
        ("assistant","RiverStone original intent is to create a city."),
        ("user","RiverStone was designed to grow crops."),
        ("assistant","What if we build RiverStone stations?"),
        ("user","We rejected the RiverStone stations."),
        ("user","Final decision: RiverStone grows fruit."),
        ("user","Correction, RiverStone evolved into a seed bank."),
        ("user","RiverStone was not approved."),
        ("assistant","I implemented RiverStone seed registration."),
    ]
    cid=rt.repo.import_conversations('work',[dict(title='General',messages=[
        dict(role=r,content=t,created_at=f'2025-01-{n:02d}') for n,(r,t) in enumerate(notes,1)])])['conversation_ids'][0]
    outside=ingest(rt,"We decided on RiverStone for something else",app="neon")
    api.get_project_store(rt).add_conversations('work','farm',[cid])
    rt.import_organizer.reconcile()
    def page(user='one',**kw):
        return api.trace(api.RequestView(mode='cards',query='riverstone',chronological=True,**kw),
                         NS(workspace_id='work',user_id=user),rt)
    first=page()['cards']
    assert first['projects']=={'project:farm':8,'unassigned':1}
    assert set(first['modules'])=={'delivery','decisions','intent','development','context'}
    folder='project:farm'
    history=page(folder=folder)['cards']
    assert history['history']['later_change']
    assert history['history']['first_dated_user_purpose'].startswith('2025-01-02')
    assert history['history']['marked_origins']==history['history']['marked_finals']==0
    assert 'rejected' in history['items'][3]['groups'] and 'decision' not in history['items'][3]['groups']
    assert history['items'][6]['groups']==['other']
    assert page(module='decisions',cue='final',folder=folder)['cards']['total']==1
    assert page(module='development',cue='correction',folder=folder)['cards']['total']==1
    assert page(folder='unassigned')['cards']['items'][0]['cid']==outside
    assert page(project='farm')['cards']['total']==8
    assert not page(project='farm',folder='unassigned')['cards']
    assert not page(project='empty')['cards']
    with pytest.raises(HTTPException):
        page(folder=folder,cid=outside,mid='fake',change='origin')
    for i,mark in [(1,'origin'),(4,'final')]:
        assert page(folder=folder,cid=cid,mid=history['items'][i]['mid'],change=mark)['updated']
    assert page(folder=folder)['cards']['history']['marked_origins']==1
    assert page(folder=folder)['cards']['history']['marked_finals']==1
    milestones=page(folder=folder)['cards']['history']['milestones']
    assert next(m for m in milestones if m['stage']=='origin')['offset']==1
    assert next(m for m in milestones if m['stage']=='final')['marked']
    assert not next(m for m in milestones if m['stage']=='correction')['marked']
    assert page(user='another')['cards']['history']['marked_origins']==0
    assert page(folder=folder,cid=cid,mid=history['items'][1]['mid'],change='clear')['updated']
    assert page(folder=folder)['cards']['history']['marked_origins']==0


def test_offline_verifier_catches_bad_offsets_and_edited_sources(runtime):
    from scripts.verify_subject_index import verify
    from scia_api import subject_index
    ingest(runtime,'RoseGarden first')
    ingest(runtime,'Unrelated note',ws='other')
    runtime.import_organizer.reconcile()
    result=verify(runtime,'work')
    assert result['addresses']==result['referenced_messages']==result['source_messages']==1
    assert result['invalid_addresses']==0
    with catalog.connect(runtime,True) as db:
        db.execute("UPDATE subject_terms SET refs=? WHERE name='rosegarden'",
                   (subject_index.REF.pack(0,9999,10,0),))
    assert verify(runtime,'work')['invalid_addresses']==1
    with catalog.connect(runtime,True) as db:
        db.execute("UPDATE subject_terms SET refs=? WHERE name='rosegarden'",
                   (subject_index.REF.pack(0,0,16,0),))
    with runtime.repo.db.connect() as db:
        db.execute("UPDATE messages SET content='RoseGarden edited' WHERE workspace_id='work'")
    assert verify(runtime,'work')['invalid_addresses']==1


def test_nearby_rejection_not_mistaken_for_direct_match(runtime):
    rt=runtime
    rt.repo.import_conversations('work',[dict(title='General',messages=[
        dict(role='assistant',content='What if we try RiverStone?'),
        dict(role='user',content='We decided against that.'),
        dict(role='assistant',content='I approved the plan.'),
    ])])
    rt.import_organizer.reconcile()
    page=read(rt,topic='riverstone')
    assert page['total']==1
    assert page['counts']['decision']==page['counts']['rejected']==0
    assert len(page['items'][0]['nearby'])==1
    assert page['items'][0]['nearby'][0]['signals']==['rejected']


def test_ranked_subjects_filter_before_paging_and_recount_in_project(runtime):
    from fastapi import HTTPException
    from scripts.verify_subject_index import verify
    session=NS(user_id='one',workspace_id='work')
    def browse(**kw):
        return api.suggestions(session=session,runtime=runtime,**kw)['automatic']['subjects']
    first=ingest(runtime,'RoseGarden FreshIdea FirstTeam')
    ingest(runtime,'RoseGarden FreshIdea SecondTeam')
    ingest(runtime,'RoseGarden ThirdTeam',app='codex')
    ingest(runtime,'FreshIdea FourthTeam',app='codex',ws='other')
    runtime.import_organizer.reconcile()
    assert browse(coverage='across')==[dict(name='rosegarden',threads=3,apps=2,messages=3)]
    assert [r['name'] for r in browse(coverage='recurring')]==['rosegarden','freshidea']
    assert browse(coverage='recurring',start=1)[0]['name']=='freshidea'
    assert browse(coverage='across',search='fresh')==[]
    api.get_project_store(runtime).add_conversations('work','sample',[first])
    assert browse(project='sample',coverage='across')==[]
    assert browse(project='sample',coverage='recurring')==[]
    assert browse(project='sample')[0]['threads']==1
    with pytest.raises(HTTPException):
        browse(coverage='invalid')
    report=verify(runtime,'work')
    assert (report['ranked'],report['recurring'],report['across'])==(5,2,1)
    with catalog.connect(runtime,True) as db:
        db.execute('UPDATE subject_directory SET apps=99 WHERE owner=?',(catalog.workspace_owner('work'),))
    with pytest.raises(ValueError,match='Ranking'):
        verify(runtime,'work')
