import json
import sqlite3
from contextlib import closing

import pytest
import archive_store
import tenant_archive_store as tenant
from scripts.apply_thread_index import install
from scripts.rebuild_threads import rehearse, fingerprint


def test_install_is_additive_and_rejects_changed_inputs(tmp_path, monkeypatch):
    live, rebuilt = tmp_path/"live.db",tmp_path/"rebuilt.db"
    for store in (archive_store,tenant):
        monkeypatch.setattr(store,"DB_PATH",live)
        store.initialize()
    tenant.import_json("only", json.dumps([{"uuid":"s","chat_messages":[
        {"uuid":"a","text":"a"},{"uuid":"b","text":"b","parent_message_uuid":"a"}]}]))
    with closing(sqlite3.connect(live)) as db:
        db.execute("DELETE FROM thread_paths")
        db.commit()
        before=fingerprint(db)
        rehearse(live,rebuilt)
        assert install(live,rebuilt)["pending_before"]==1
        assert install(live,rebuilt,apply=True)["inserted"]==1
        assert install(live,rebuilt,apply=True)["inserted"]==0
        assert fingerprint(db)==before
        db.execute("UPDATE tenant_messages SET content='changed'")
        db.commit()
        with pytest.raises(RuntimeError,match="Source changed"):
            install(live,rebuilt,apply=True)
