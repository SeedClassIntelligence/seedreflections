import json
from zipfile import ZipFile

import pytest

from scripts import restore_matched_assets as r


def test_scoped_recovery(tmp_path, monkeypatch):
    dbfile = tmp_path / 'archive.db'
    monkeypatch.setattr(r.archive, 'DB_PATH', dbfile)
    monkeypatch.setattr(r.wp, 'hosted_storage_used_bytes', lambda ws: 0)
    r.wp.initialize()
    bundle = tmp_path / 'files.zip'
    links = tmp_path / 'links'
    with ZipFile(bundle, 'w') as z:
        z.writestr('file-abc.dat', b'abc')
    c = {'id': 's', 'mapping': {}}
    for mid in ['m', 'other']:
        c['mapping'][mid] = {'id': mid, 'message': {'id': mid, 'author': {'role': 'user'},
            'metadata': {'attachments': [{'id': 'file-abc', 'name': 'abc.txt', 'size': 3}]},
            'content': {'content_type': 'text', 'parts': ['hello']}}}
    with r.wp._connect() as db:
        db.executescript("""CREATE TABLE tenant_conversations(workspace_id,id,source_id,raw_json,platform);
            CREATE TABLE tenant_messages(workspace_id,conversation_id,source_id,ordinal);
            INSERT INTO tenant_messages VALUES('w','c','m',7);""")
        db.execute("INSERT INTO tenant_conversations VALUES('w','c','s',?,'chatgpt')", (json.dumps(c),))
    links.write_text(r.link_id('wrong', 'm', 'file-abc'))
    with pytest.raises(ValueError, match='Unverified'):
        r.recover(bundle, links, True)
    links.write_text(r.link_id('s', 'm', 'file-abc'))
    assert r.recover(bundle, links)['insert'] == 1
    assert r.recover(bundle, links, True)['insert'] == 1
    assert r.recover(bundle, links, True)['verified_existing'] == 1
    with r.wp._connect() as db:
        assert [tuple(row) for row in db.execute(
            'SELECT message_source_id,message_ordinal FROM work_package_attachments')] == [('m', 7)]
        db.execute("UPDATE work_package_attachments SET sha256='different'")
    assert r.recover(bundle, links, True)['preserved_conflict'] == 1
