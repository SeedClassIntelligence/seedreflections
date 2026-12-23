import json
from zipfile import ZipFile

from scripts.plan_asset_recovery import prepare
from scripts.restore_matched_assets import link_id, wp


def test_exact_matched_bundle(tmp_path):
    src = tmp_path/'chat.zip'
    links = tmp_path/'manifest'
    conv = {'id':'c','mapping':{'m':{'id':'m','message':{
        'id':'m','author':{'role':'user'},'metadata':{'attachments':[
            {'id':'file-one','name':'test.txt','size':3},
            {'id':'file-two','name':'test.txt','size':9}]},
        'content':{'content_type':'text','parts':['hello']}}}}}
    with ZipFile(src,'w') as z:
        z.writestr('conversations-000.json',json.dumps([conv]))
        z.writestr('file-one.dat','abc')
        z.writestr('file-two.dat','def')
        z.writestr('file-other.dat','unrelated')
    valid=link_id('c','m','file-one')
    links.write_text('\n'.join(k+' 3' for k in (valid,link_id('c','wrong','file-one'),link_id('c','m','file-two'))))
    out=tmp_path/'recovery'
    assert prepare(src,links)['matches']==1
    assert prepare(src,links,out)['unresolved']==2
    with ZipFile(out/'files.zip') as bundle:
        assert bundle.namelist()==['file-one.dat']
    assert (out/'links').read_text().strip()==valid
    links.write_text((valid+' 3\n')*2)
    assert prepare(src,links)['matches']==0


def test_generated_links():
    summary=wp.thread_coverage_summary([dict(status='reference_only_missing',kind='sandbox_output')])
    assert summary['missing_generated_links']==1 and not summary['complete']


def test_inventory_scope(tmp_path):
    import sqlite3
    from contextlib import closing
    from scripts.plan_asset_recovery import inventory
    path = tmp_path/'archive.db'
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
          CREATE TABLE tenant_conversations(workspace_id,id,source_id,platform);
          INSERT INTO tenant_conversations VALUES('w','1','c','chatgpt'),('other','1','d','chatgpt');
          CREATE TABLE work_package_attachments(workspace_id,conversation_id,message_source_id,
            provider_file_id,expected_byte_size,status,source_origin);
          INSERT INTO work_package_attachments VALUES
            ('w','1','m','file-one',3,'reference_only_missing','export_json'),
            ('w','1','m','file-two',4,'recovered_bytes','export_json'),
            ('other','1','m','file-three',1,'reference_only_missing','export_json');
        """)
    assert list(inventory(path,'w'))==[(link_id('c','m','file-one'),3)]
