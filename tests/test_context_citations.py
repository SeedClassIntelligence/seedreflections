import json
import zipfile

import archive_store
import work_package_store as packages


def test_context_citations_sources_and_plain_mentions(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_store,"DB_PATH",tmp_path/"test.db")
    archive_store.initialize()
    path = tmp_path/"part.zip"
    meta = {"conversation_context_citation_metadata":[{"citation":{"url":"file://my_files/file-A"}}],
            "content_references":[{"sources":[{"url":"file://my_files/file-B"}]},
                                  {"id":"file_C"},{"id":"file-D"}]}
    node = {"message":{"id":"m", "metadata":meta, "content":{"parts":["file-E"]}}}
    with zipfile.ZipFile(path,"w") as z:
        z.writestr("conversations.json",json.dumps([{"id":"t","mapping":{"k":node}}]))
        z.writestr("conversation_asset_file_names.json",json.dumps({"file_C.dat":"file.txt"}))
        for key in ("file-A","file-B","file_C","file-D","file-E"):
            z.writestr(key+".dat",key.encode())
    packages.import_export_zip("local",path)
    packages.import_export_zip("local",path)
    with archive_store._connect() as db:
        rows = db.execute("SELECT provider_file_id,message_source_id,status FROM work_package_attachments")
        rows = list(rows)
        assert len(rows) == 3
        assert db.execute("SELECT json_extract(metadata_json, '$.origin_field') FROM work_package_attachments WHERE provider_file_id='file-A'").fetchone()[0] == "metadata.conversation_context_citation_metadata"
        assert {tuple(row) for row in rows} == {(k,"m","recovered_bytes") for k in ("file-A","file-B","file_C")}


def test_provider_links_are_per_turn_and_preserve_conflicting_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_store, "DB_PATH", tmp_path/"test.db")
    archive_store.initialize()
    packages.initialize()
    with archive_store._connect() as db:
        for attempt in range(2):
            for turn, key, digest in [
                ("first", "file-A", "a"), ("first", "file-B", "a"),
                ("second", "file-A", "a"), ("first", "file-A", "b")
            ]:
                packages.upsert_attachment(db, "local", "c", dict(
                    provider_file_id=key, filename="same.txt", sha256=digest,
                    status="recovered_bytes", message_source_id=turn))
            assert db.execute("SELECT count(*) FROM work_package_attachments").fetchone()[0] == 4
        for _ in range(2):
            packages.upsert_attachment(db, "local", "c", dict(
                message_source_id="another", filename="missing.pdf", status="reference_only_missing"))
        assert db.execute("SELECT count(*) FROM work_package_attachments").fetchone()[0] == 5
