import zipfile
from pathlib import Path

import pytest

import archive_parts
import archive_store
import tenant_archive_store as tenant
import work_package_store as packages
from document_ingest import import_document_path
from scripts.archive_baseline import fixture, ASSET, DATA


@pytest.mark.parametrize("workspace", ["local", "hosted"])
@pytest.mark.parametrize("assets_first", [True, False])
def test_repair_either_order(tmp_path, monkeypatch, workspace, assets_first):
    for store in (archive_store, tenant):
        monkeypatch.setattr(store, "DB_PATH", tmp_path / "archive.db")
        store.initialize()
    full = tmp_path / "full.zip"
    fixture(full)
    refs = tmp_path / "refs.zip"
    files = tmp_path / "files.zip"
    with zipfile.ZipFile(full) as source, zipfile.ZipFile(refs, "w") as a, zipfile.ZipFile(files,"w") as b:
        for name in source.namelist():
            (b if name.endswith(".dat") else a).writestr(name, source.read(name))

    def load(path, ws):
        if ws == "local":
            import_document_path(path, path.name)
        else:
            result = tenant.import_document_path(ws, path, path.name)
            tenant.preserve_source(ws, result["import_id"], path, path.name, result["coverage"])
        return archive_parts.reconcile(ws)

    load(files, "unrelated")
    first, second = (files, refs) if assets_first else (refs, files)
    assert not load(first, workspace).get("repaired")
    assert load(second, workspace)["repaired"] == 1
    assert not archive_parts.reconcile(workspace).get("repaired")
    with packages._connect() as db:
        rows = db.execute("SELECT * FROM work_package_attachments WHERE workspace_id=? AND provider_file_id=?",
                          (workspace, ASSET)).fetchall()
        assert len(rows) == 1
        assert Path(rows[0]["blob_path"]).read_bytes() == DATA
        assert rows[0]["message_source_id"] == "msg-file"
        assert "recovered_from_sha256" in rows[0]["metadata_json"]
