import json
import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest

import archive_store
import tenant_archive_store as tenant
import work_package_store as packages
from scripts.archive_baseline import fixture, WS
from scripts.rebuild_threads import rehearse, recover, fingerprint


@pytest.mark.parametrize("hosted", [False, True])
def test_rehearsal_never_changes_input(tmp_path, monkeypatch, hosted):
    source = tmp_path / "original.db"
    dest = tmp_path / "rebuilt.db"
    for store in (archive_store, tenant):
        monkeypatch.setattr(store, "DB_PATH", source)
        store.initialize()
    path = tmp_path / "export.zip"
    fixture(path)
    ws = WS if hosted else "local"
    packages.import_export_zip(ws, path)
    cid = packages.resolve_conversation_by_source_id(ws, "upload", "chatgpt")
    table = "tenant_messages" if hosted else "messages"
    with closing(sqlite3.connect(source)) as db:
        db.execute("DELETE FROM thread_paths")
        db.execute(f"DELETE FROM {table} WHERE source_id='msg-file'")
        db.execute(f"UPDATE {table} SET ordinal=0 WHERE source_id='msg-end'")
        db.execute("CREATE TABLE preserved_decisions (source TEXT, decision TEXT)")
        db.execute(f"INSERT INTO preserved_decisions SELECT id,'confirmed' FROM {table}")
        db.commit()
        before = fingerprint(db)
    result = rehearse(source, dest)
    assert result["stats"]["supplemental_turns"] == 1
    assert result["stats"]["verified_active"] == 2
    with closing(sqlite3.connect(source)) as db:
        assert fingerprint(db) == before
        assert not db.execute("SELECT * FROM thread_paths").fetchall()
    with closing(sqlite3.connect(dest)) as db:
        assert fingerprint(db) == before
        assert recover(db)["previously_indexed"] == 2
    with pytest.raises(FileExistsError):
        rehearse(source, dest)
    with patch.object(archive_store, "DB_PATH", dest), patch.object(tenant, "DB_PATH", dest):
        data = tenant.get_conversation(ws, cid) if hosted else archive_store.get_conversation(cid)
        assert [m["source_id"] for m in data["messages"]] == ["msg-file", "msg-end"]
        assert not any(k.startswith("_") for k in data["branch"])
        assert tenant.get_conversation("different", cid) is None
        assert not json.dumps(result).count("confirmed")
