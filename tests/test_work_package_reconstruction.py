"""Comprehensive tests for SeedReflections Work-Package Thread Reconstruction."""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import archive_store
import tenant_archive_store
import work_package_store


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    db_file = tmp_path / "archive.db"
    monkeypatch.setattr(archive_store, "DB_PATH", db_file)
    monkeypatch.setattr(tenant_archive_store, "DB_PATH", db_file)
    archive_store.initialize()
    tenant_archive_store.initialize()
    work_package_store.initialize()
    return db_file


def _sample_chatgpt_shard0():
    return [
        {
            "id": "cg-thread-001",
            "title": "MIKH Architecture & Files",
            "create_time": 1735000000,
            "update_time": 1735000500,
            "mapping": {
                "n1": {
                    "id": "n1",
                    "parent": None,
                    "message": {
                        "id": "m1",
                        "author": {"role": "user"},
                        "create_time": 1735000010,
                        "content": {
                            "content_type": "multimodal_text",
                            "parts": [
                                {"content_type": "image_asset_pointer", "asset_pointer": "file-service://file-IMG1234567890", "size_bytes": 68},
                                "Please review my uploaded code and stakeholder PDF.",
                            ],
                        },
                        "metadata": {
                            "attachments": [
                                {"id": "file-CODE123456789", "name": "reflex_memory.py", "mimeType": "text/x-python", "size": 45},
                                {"id": "file-MISS999999999", "name": "Stakeholder_Spec.pdf", "mimeType": "application/pdf", "size": 12345},
                            ]
                        },
                    },
                },
                "n2": {
                    "id": "n2",
                    "parent": "n1",
                    "message": {
                        "id": "m2",
                        "author": {"role": "assistant"},
                        "create_time": 1735000020,
                        "content": {
                            "content_type": "text",
                            "parts": [
                                "I generated your summary package: [Download report](sandbox:/mnt/data/Executive_Report.docx)"
                            ],
                        },
                        "metadata": {},
                    },
                },
            },
        }
    ]


def _sample_chatgpt_shard1():
    return [
        {
            "id": "cg-thread-002",
            "title": "Second Shard Thread",
            "create_time": 1735001000,
            "update_time": 1735001500,
            "mapping": {
                "s1": {
                    "id": "s1",
                    "parent": None,
                    "message": {
                        "id": "sm1",
                        "author": {"role": "user"},
                        "create_time": 1735001010,
                        "content": {"content_type": "text", "parts": ["Second shard hello."]},
                    },
                }
            },
        }
    ]


def _sample_claude_conversations():
    return [
        {
            "uuid": "cl-thread-001",
            "name": "LegalTrigger Unified Framework",
            "created_at": "2025-06-25T22:20:00Z",
            "updated_at": "2025-06-25T22:40:00Z",
            "chat_messages": [
                {
                    "uuid": "cl-m1",
                    "sender": "human",
                    "text": "Review this uploaded notice and pasted notes.",
                    "created_at": "2025-06-25T22:21:00Z",
                    "attachments": [
                        {
                            "file_name": "Notice_AB310.pdf",
                            "file_size": 12240,
                            "file_type": "pdf",
                            "extracted_content": "Carson City public workshop notice for AB310 regarding compliance.",
                        },
                        {
                            "file_name": "pasted.txt",
                            "file_size": 42,
                            "file_type": "txt",
                            "extracted_content": "Pasted strategic brief notes for LegalTrigger.",
                        },
                    ],
                    "files": [
                        {"file_uuid": "fuuid-notice-1", "file_name": "Notice_AB310.pdf"},
                        {"file_uuid": "fuuid-img-2", "file_name": "evidence_photo.png"},
                    ],
                },
                {
                    "uuid": "cl-m2",
                    "sender": "assistant",
                    "text": "Here is the unified framework artifact.",
                    "created_at": "2025-06-25T22:22:00Z",
                    "content": [
                        {"type": "text", "text": "Here is the unified framework artifact."},
                        {
                            "type": "tool_use",
                            "name": "artifacts",
                            "input": {
                                "id": "legaltrigger_unified",
                                "type": "text/markdown",
                                "title": "LegalTrigger Unified Framework",
                                "command": "create",
                                "content": "# Section 0\n\n## 0.1 Overview\nOriginal overview text.",
                                "version_uuid": "ver11111-aaaa",
                            },
                        },
                    ],
                },
                {
                    "uuid": "cl-m3",
                    "sender": "assistant",
                    "text": "Updated with Phase 0 staging.",
                    "created_at": "2025-06-25T22:31:00Z",
                    "content": [
                        {"type": "text", "text": "Updated with Phase 0 staging."},
                        {
                            "type": "tool_use",
                            "name": "artifacts",
                            "input": {
                                "id": "legaltrigger_unified",
                                "command": "update",
                                "old_str": "## 0.1 Overview",
                                "new_str": "## 0.0 Mandatory Staging\nClean profile first.\n\n## 0.1 Overview",
                                "version_uuid": "ver22222-bbbb",
                            },
                        },
                    ],
                },
            ],
        }
    ]


def test_chatgpt_sharded_zip_reconstruction_and_honest_missing_coverage(isolated_db, tmp_path):
    """Sharded ChatGPT ZIP restores .dat filenames/MIME/text and honestly flags missing PDF/sandbox refs."""
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 60
    py_bytes = b"def reflex_lookup(key):\n    return key.upper()\n"

    zip_path = tmp_path / "chatgpt-export.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("conversations-000.json", json.dumps(_sample_chatgpt_shard0()))
        zf.writestr("conversations-001.json", json.dumps(_sample_chatgpt_shard1()))
        zf.writestr(
            "conversation_asset_file_names.json",
            json.dumps({
                "file-IMG1234567890.dat": "architecture_diagram.png",
                "file-CODE123456789.dat": "reflex_memory.py",
            }),
        )
        zf.writestr("file-IMG1234567890.dat", png_bytes)
        zf.writestr("file-CODE123456789.dat", py_bytes)

    res = tenant_archive_store.import_document_path("ws_alpha", zip_path, "chatgpt-export.zip")
    assert res["work_package"] is True
    assert res["conversations"] == 2
    assert res["coverage"]["shards"] == 2
    assert res["coverage"]["files_referenced"] == 4
    assert res["coverage"]["files_recovered"] == 2
    assert res["coverage"]["files_missing"] == 2
    assert res["coverage"]["status"] == "partial"

    cid = work_package_store.resolve_conversation_by_source_id("ws_alpha", "cg-thread-001", "chatgpt")
    assert cid
    wp = work_package_store.get_thread_attachments("ws_alpha", cid, include_text=True)
    cov = wp["coverage"]
    assert cov["total"] == 4
    assert cov["recovered_bytes"] == 2
    assert cov["missing"] == 2
    assert cov["complete"] is False
    assert "2 preserved" in cov["label"] and "2 missing" in cov["label"]

    by_name = {a["filename"]: a for a in wp["attachments"]}
    assert "reflex_memory.py" in by_name
    assert by_name["reflex_memory.py"]["status"] == "recovered_bytes"
    assert "def reflex_lookup" in (by_name["reflex_memory.py"].get("extracted_text") or "")
    assert by_name["reflex_memory.py"]["message_ordinal"] == 0

    assert "architecture_diagram.png" in by_name
    assert by_name["architecture_diagram.png"]["status"] == "recovered_bytes"
    assert by_name["architecture_diagram.png"]["mime_type"] == "image/png"

    assert "Stakeholder_Spec.pdf" in by_name
    assert by_name["Stakeholder_Spec.pdf"]["status"] == "reference_only_missing"
    assert by_name["Stakeholder_Spec.pdf"]["expected_byte_size"] == 12345

    assert "Executive_Report.docx" in by_name
    assert by_name["Executive_Report.docx"]["direction"] == "generated"
    assert by_name["Executive_Report.docx"]["status"] == "reference_only_missing"


def test_claude_inline_attachments_artifact_evolution_and_projects(isolated_db, tmp_path):
    """Claude export recovers inline extracted_content, reconstructs artifact create+update versions, and imports projects.json."""
    zip_path = tmp_path / "claude-export.zip"
    projects_json = [
        {
            "uuid": "proj-cl-1",
            "name": "Bionetiks Research",
            "description": "Core docs",
            "created_at": "2025-05-16T06:00:00Z",
            "docs": [
                {"uuid": "doc-1", "filename": "Guide.md", "content": "# Claude Prompting Guide\nBe exact."}
            ],
        }
    ]
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("conversations.json", json.dumps(_sample_claude_conversations()))
        zf.writestr("projects.json", json.dumps(projects_json))

    res = tenant_archive_store.import_document_path("ws_claude", zip_path, "claude-export.zip")
    assert res["work_package"] is True
    assert res["coverage"]["projects_imported"] == 1
    assert res["coverage"]["project_docs"] == 1

    cid = work_package_store.resolve_conversation_by_source_id("ws_claude", "cl-thread-001", "claude")
    assert cid
    wp = work_package_store.get_thread_attachments("ws_claude", cid, include_text=True)
    # 1 uploaded Notice_AB310.pdf (readable text only — original PDF bytes missing!),
    # 1 pasted.txt (native pasted text), 1 missing evidence_photo.png from files[],
    # 2 artifact versions (v1 create + v2 patched update) = 5 items
    assert wp["coverage"]["total"] == 5
    assert wp["coverage"]["inline_text_recovered"] == 4
    assert wp["coverage"]["readable_text_only"] == 1
    assert wp["coverage"]["original_files_preserved"] == 3
    assert wp["coverage"]["recovered_bytes"] == 0
    assert wp["coverage"]["missing"] == 1
    assert wp["coverage"]["complete"] is False

    notice = next(a for a in wp["attachments"] if a["filename"] == "Notice_AB310.pdf")
    assert notice["provider_file_id"] == "fuuid-notice-1"
    assert notice["status"] == "inline_text_recovered"
    assert "Carson City public workshop notice" in notice["extracted_text"]

    pasted = next(a for a in wp["attachments"] if a["filename"] == "pasted.txt")
    assert pasted["direction"] == "pasted"

    arts = [a for a in wp["attachments"] if a["kind"] == "artifact"]
    assert len(arts) == 2
    v2 = next(a for a in arts if str(a.get("version_label") or "").startswith("v2"))
    assert "0.0 Mandatory Staging" in v2["extracted_text"]
    assert "Original overview text." in v2["extracted_text"]


def test_antigravity_session_directory_reconstruction(isolated_db, tmp_path):
    """Antigravity brain session reconstructs transcript + .user_uploaded/* + root generated artifacts."""
    sess_dir = tmp_path / "sess-abc12345"
    logs = sess_dir / ".system_generated" / "logs"
    uploads = sess_dir / ".user_uploaded"
    logs.mkdir(parents=True)
    uploads.mkdir(parents=True)

    (logs / "transcript.jsonl").write_text(
        json.dumps({"role": "user", "content": "Inspect media_123_spec.md please."}) + "\n"
        + json.dumps({"role": "assistant", "content": "Generated architecture_blueprint.md for you."}) + "\n",
        encoding="utf-8",
    )
    (uploads / "media_123_spec.md").write_text("# Uploaded Spec\nRequirements v1.", encoding="utf-8")
    (sess_dir / "architecture_blueprint.md").write_text("# Blueprint\nVerified design.", encoding="utf-8")
    (sess_dir / "architecture_blueprint.md.metadata.json").write_text("{}", encoding="utf-8")

    res = work_package_store.import_export_directory("ws_ag", sess_dir)
    assert res["platform"] == "antigravity"
    assert res["files_recovered"] == 2
    wp = work_package_store.get_thread_attachments("ws_ag", res["conversation_id"], include_text=True)
    assert wp["coverage"]["complete"] is True
    assert wp["coverage"]["total"] == 2
    by_name = {a["filename"]: a for a in wp["attachments"]}
    assert by_name["media_123_spec.md"]["direction"] == "uploaded"
    assert by_name["media_123_spec.md"]["message_ordinal"] == 0
    assert by_name["architecture_blueprint.md"]["direction"] == "generated"
    assert by_name["architecture_blueprint.md"]["message_ordinal"] == 1


def test_exact_local_missing_file_matcher_rejects_wrong_size(isolated_db, tmp_path):
    """SeedBridge local matcher recovers exact (filename, expected_byte_size) and rejects wrong-sized impostors."""
    tenant_archive_store.import_json("ws_match", json.dumps(_sample_chatgpt_shard0()), "conversations-000.json")
    cid = work_package_store.resolve_conversation_by_source_id("ws_match", "cg-thread-001", "chatgpt")
    assert cid

    wrong_dir = tmp_path / "wrong_folder"
    wrong_dir.mkdir()
    # Same filename, WRONG byte size (100 != 12345) -> MUST NOT MATCH
    (wrong_dir / "Stakeholder_Spec.pdf").write_bytes(b"%PDF-1.4\n" + b"x" * 91)

    dry_wrong = work_package_store.match_missing_files_in_directories("ws_match", [wrong_dir], dry_run=True)
    assert dry_wrong["matched"] == 0

    right_dir = tmp_path / "right_folder"
    right_dir.mkdir()
    exact_pdf = b"%PDF-1.4\n" + b"A" * (12345 - 9)
    assert len(exact_pdf) == 12345
    (right_dir / "Stakeholder_Spec.pdf").write_bytes(exact_pdf)

    applied = work_package_store.match_missing_files_in_directories("ws_match", [right_dir], dry_run=False)
    assert applied["matched"] == 1
    assert applied["recovered"] == 1

    wp = work_package_store.get_thread_attachments("ws_match", cid)
    spec = next(a for a in wp["attachments"] if a["filename"] == "Stakeholder_Spec.pdf")
    assert spec["status"] == "recovered_bytes"
    assert spec["byte_size"] == 12345


def test_api_endpoints_backfill_clipper_attachment_and_tenant_isolation(isolated_db, tmp_path, monkeypatch):
    """Verify FastAPI work-package endpoints, download headers, manual recovery, Clipper import-attachment, and workspace isolation."""
    from scia_api.app import create_app
    from scia_api.deps import SessionContext, require_authenticated, require_editor
    import server as legacy_server

    app = create_app(mode="local", data_dir=tmp_path / "cp_data", legacy_platform_enabled=False, legacy_data_bridge=True)

    active_ws = {"id": "ws_one"}

    def _override_session():
        return SessionContext(
            authenticated=True,
            user_id="u1",
            workspace_id=active_ws["id"],
            role="owner",
            mode="hosted",
            plan_tier="pro",
        )

    app.dependency_overrides[require_authenticated] = _override_session
    app.dependency_overrides[require_editor] = _override_session

    # Import a Claude thread into ws_one
    tenant_archive_store.import_json("ws_one", json.dumps(_sample_claude_conversations()), "conversations.json")
    cid = work_package_store.resolve_conversation_by_source_id("ws_one", "cl-thread-001", "claude")
    assert cid

    client = TestClient(app)

    # 0) Conversation messages page includes work-package coverage and per-turn attachment badges
    r_msgs = client.get(f"/api/v2/conversations/{cid}/messages")
    assert r_msgs.status_code == 200
    mdata = r_msgs.json()
    assert mdata["attachment_coverage"]["total"] == 5
    assert any(m.get("attachments") for m in mdata["messages"])

    # 1) List attachments on ws_one
    r_list = client.get(f"/api/v2/conversations/{cid}/attachments")
    assert r_list.status_code == 200
    data = r_list.json()
    assert data["coverage"]["total"] == 5
    assert data["coverage"]["missing"] == 1

    # 2) Download inline text attachment
    notice = next(a for a in data["attachments"] if a["filename"] == "Notice_AB310.pdf")
    r_dl = client.get(f"/api/v2/conversations/{cid}/attachments/{notice['id']}/download")
    assert r_dl.status_code == 200
    assert "Carson City public workshop notice" in r_dl.text
    assert r_dl.headers.get("x-content-type-options") == "nosniff"
    assert "attachment;" in (r_dl.headers.get("content-disposition") or "")

    # 3) Missing attachment returns 404 until recovered via POST upload
    missing = next(a for a in data["attachments"] if a["status"] == "reference_only_missing")
    r_miss = client.get(f"/api/v2/conversations/{cid}/attachments/{missing['id']}/download")
    assert r_miss.status_code == 404

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x01" * 40
    r_up = client.post(
        f"/api/v2/conversations/{cid}/attachments",
        data={"attachment_id": missing["id"]},
        files={"file": ("evidence_photo.png", png_bytes, "image/png")},
    )
    assert r_up.status_code == 201
    up_json = r_up.json()
    assert up_json["recovered_missing"] is True
    # Notice_AB310.pdf still has only extracted text (no original PDF bytes), so thread MUST NOT be marked complete yet!
    assert up_json["coverage"]["missing"] == 0
    assert up_json["coverage"]["readable_text_only"] == 1
    assert up_json["coverage"]["complete"] is False
    assert up_json["coverage"]["status"] == "partial_text_only"

    # Now attach original Notice_AB310.pdf bytes -> thread becomes truly complete!
    pdf_bytes = b"%PDF-1.4\nCarson City AB310 original binary."
    r_pdf = client.post(
        f"/api/v2/conversations/{cid}/attachments",
        data={"attachment_id": notice["id"]},
        files={"file": ("Notice_AB310.pdf", pdf_bytes, "application/pdf")},
    )
    assert r_pdf.status_code == 201
    assert r_pdf.json()["coverage"]["readable_text_only"] == 0
    assert r_pdf.json()["coverage"]["complete"] is True
    assert r_pdf.json()["coverage"]["status"] == "complete"

    # 4) Workspace isolation: ws_two CANNOT access ws_one's conversation or attachment!
    active_ws["id"] = "ws_two"
    assert client.get(f"/api/v2/conversations/{cid}/attachments").status_code == 404
    assert client.get(f"/api/v2/conversations/{cid}/attachments/{notice['id']}/download").status_code == 404

    # 5) Clipper /api/v2/integrations/import-attachment with Bearer token + dedup
    active_ws["id"] = "ws_one"
    monkeypatch.setattr(
        legacy_server,
        "authenticate_api_integration",
        lambda tok: {"id": "int_1", "workspace_id": "ws_one", "provider": "browser_extension"} if tok == "sr_test_tok" else None,
    )
    monkeypatch.setattr(legacy_server, "record_api_delivery", lambda *a, **k: None)

    assert client.post(
        "/api/v2/integrations/import-attachment",
        json={"conversation_id": cid, "filename": "clip.txt", "content_base64": base64.b64encode(b"hello").decode()},
    ).status_code == 401

    r_clip = client.post(
        "/api/v2/integrations/import-attachment",
        headers={"Authorization": "Bearer sr_test_tok"},
        json={
            "conversation_id": cid,
            "filename": "clipped_notes.md",
            "direction": "uploaded",
            "message_ordinal": 0,
            "provider_file_id": "file-CLIP000001",
            "content_base64": base64.b64encode(b"# Clipped Note\nExact content.").decode(),
        },
    )
    assert r_clip.status_code == 202
    assert r_clip.json()["status"] == "attached"
    assert r_clip.json()["duplicate"] is False

    # Re-sending same provider_file_id deduplicates cleanly
    r_clip2 = client.post(
        "/api/v2/integrations/import-attachment",
        headers={"Authorization": "Bearer sr_test_tok"},
        json={
            "conversation_id": cid,
            "filename": "clipped_notes.md",
            "provider_file_id": "file-CLIP000001",
            "content_base64": base64.b64encode(b"# Clipped Note\nExact content.").decode(),
        },
    )
    assert r_clip2.status_code == 202
    assert r_clip2.json()["duplicate"] is True

    # 6) Backfill endpoint is idempotent
    r_bf = client.post("/api/v2/archive/attachments/backfill", json={"limit": 50, "offset": 0})
    assert r_bf.status_code == 200
    assert r_bf.json()["scanned"] >= 1

    # 7) Workspace AI BASE_TOOLS registers both work-package attachment tools
    from scia_api.routers.work import BASE_TOOLS
    tool_names = {t["name"] for t in BASE_TOOLS}
    assert "list_thread_attachments" in tool_names
    assert "read_thread_attachment" in tool_names

    # 8) Hosted CORS allows chrome-extension:// origin on /api/v2/integrations/import-attachment
    hosted_app = create_app(
        mode="hosted",
        public_origin="https://seedreflections.com",
        data_dir=tmp_path / "cp_hosted",
        legacy_platform_enabled=False,
        legacy_data_bridge=False,
    )
    hclient = TestClient(hosted_app)
    r_opt = hclient.options(
        "/api/v2/integrations/import-attachment",
        headers={"Origin": "chrome-extension://gojanlphegfkbelbgjieaahaebcngakf"},
    )
    assert r_opt.status_code == 204
    assert r_opt.headers.get("access-control-allow-origin") == "chrome-extension://gojanlphegfkbelbgjieaahaebcngakf"


def test_read_attachment_text_paging_and_missing_notice(isolated_db):
    """Workspace AI read_thread_attachment returns paged text for recovered docs and honest notice for missing files."""
    tenant_archive_store.import_json("ws_ai", json.dumps(_sample_claude_conversations()), "conversations.json")
    cid = work_package_store.resolve_conversation_by_source_id("ws_ai", "cl-thread-001", "claude")
    wp = work_package_store.get_thread_attachments("ws_ai", cid)
    notice_att = next(a for a in wp["attachments"] if a["filename"] == "Notice_AB310.pdf")
    miss_att = next(a for a in wp["attachments"] if a["status"] == "reference_only_missing")

    page = work_package_store.read_attachment_text("ws_ai", cid, notice_att["id"], char_offset=0, max_chars=500)
    assert page["readable"] is True
    assert "Carson City" in page["content"]

    miss_res = work_package_store.read_attachment_text("ws_ai", cid, miss_att["id"])
    assert miss_res["readable"] is False
    assert "not included" in miss_res["notice"]


def test_seed_clipper_v07_payload_and_attachment_inventory_js():
    """Verify extension/lib/send.js includes attachments_inventory & sendAttachment cleanly in Node."""
    script = """
    const send = require('./extension/lib/send.js');
    const captured = {
      platform: 'chatgpt',
      sourceId: 'abc123',
      title: 'Test Thread',
      url: 'https://chatgpt.com/c/abc123',
      messages: [{ role: 'user', text: 'Here is a file' }, { role: 'assistant', text: 'Done' }],
      attachments: [
        { filename: 'spec.pdf', direction: 'uploaded', kind: 'file', providerFileId: 'file-ABC123456789', messageOrdinal: 0, accessible: true, downloadUrl: 'https://chatgpt.com/backend-api/files/file-ABC123456789' },
        { filename: 'missing.docx', direction: 'generated', kind: 'sandbox_output', providerFileId: 'sandbox:missing.docx', messageOrdinal: 1, accessible: false, downloadUrl: null }
      ]
    };
    const payload = send.buildPayload(captured);
    if (!payload.conversation || !Array.isArray(payload.conversation.attachments_inventory)) process.exit(2);
    if (payload.conversation.attachments_inventory.length !== 2) process.exit(3);
    if (payload.conversation.attachments_inventory[0].provider_file_id !== 'file-ABC123456789') process.exit(4);
    if (typeof send.sendAttachment !== 'function') process.exit(5);
    console.log('CLIPPER_JS_OK');
    """
    proc = subprocess.run(["node", "-e", script], cwd=str(ROOT), capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Node check failed: {proc.stderr}"
    assert "CLIPPER_JS_OK" in proc.stdout


def test_finding1_text_only_pdf_never_claims_complete(isolated_db):
    """Finding #1: A Claude PDF with extracted_content only (no PDF bytes) must report readable_text_only=1 and complete=False."""
    conv = [
        {
            "uuid": "cl-pdf-only",
            "name": "PDF Text Only Check",
            "created_at": "2025-07-01T00:00:00Z",
            "chat_messages": [
                {
                    "uuid": "m1",
                    "sender": "human",
                    "text": "Check this PDF",
                    "attachments": [
                        {
                            "file_name": "Contract.pdf",
                            "file_size": 50000,
                            "file_type": "pdf",
                            "extracted_content": "Section 1: Terms of Agreement.",
                        }
                    ],
                }
            ],
        }
    ]
    tenant_archive_store.import_json("ws_f1", json.dumps(conv), "conversations.json")
    cid = work_package_store.resolve_conversation_by_source_id("ws_f1", "cl-pdf-only", "claude")
    wp = work_package_store.get_thread_attachments("ws_f1", cid)
    cov = wp["coverage"]
    assert cov["total"] == 1
    assert cov["missing"] == 0
    assert cov["readable_text_recovered"] == 1
    assert cov["readable_text_only"] == 1
    assert cov["original_files_preserved"] == 0
    assert cov["recovered_bytes"] == 0
    assert cov["complete"] is False
    assert cov["status"] == "partial_text_only"
    assert "original file missing" in cov["label"]


def test_finding2_hosted_storage_quota_enforced_before_disk_write(isolated_db, tmp_path, monkeypatch):
    """Finding #2: Both attachment upload routes count distinct blob bytes toward HOSTED_STORAGE_BYTES and reject 413 before writing."""
    from scia_api.app import create_app
    from scia_api.deps import SessionContext, require_authenticated, require_editor
    from scia_api.routers import archive as archive_router
    import server as legacy_server

    monkeypatch.setattr(archive_router, "HOSTED_STORAGE_BYTES", 500)
    app = create_app(mode="local", data_dir=tmp_path / "cp_quota", legacy_platform_enabled=False, legacy_data_bridge=True)

    def _override_session():
        return SessionContext(authenticated=True, user_id="u1", workspace_id="ws_quota", role="owner", mode="hosted", plan_tier="pro")

    app.dependency_overrides[require_authenticated] = _override_session
    app.dependency_overrides[require_editor] = _override_session
    monkeypatch.setattr(
        legacy_server,
        "authenticate_api_integration",
        lambda tok: {"id": "int_q", "workspace_id": "ws_quota", "provider": "browser_extension"} if tok == "tok_q" else None,
    )
    monkeypatch.setattr(legacy_server, "record_api_delivery", lambda *a, **k: None)

    tenant_archive_store.import_json(
        "ws_quota",
        json.dumps([{"id": "q-conv-1", "title": "Quota Thread", "messages": [{"role": "user", "content": "hi"}]}]),
        "q.json",
    )
    cid = work_package_store.resolve_conversation_by_source_id("ws_quota", "q-conv-1", "archive")
    client = TestClient(app)

    # First 300-byte upload succeeds
    b1 = b"A" * 300
    r1 = client.post(f"/api/v2/conversations/{cid}/attachments", files={"file": ("a.txt", b1, "text/plain")})
    assert r1.status_code == 201
    used_after_first = work_package_store.workspace_blob_bytes("ws_quota")
    assert used_after_first == 300
    assert tenant_archive_store.usage("ws_quota")["attachment_blob_bytes"] == 300
    assert tenant_archive_store.usage("ws_quota")["total_storage_bytes"] >= 300

    # Identical deduplicated 300-byte upload costs 0 incremental bytes -> still allowed!
    r_dup = client.post(f"/api/v2/conversations/{cid}/attachments", files={"file": ("a_copy.txt", b1, "text/plain")})
    assert r_dup.status_code == 201
    assert work_package_store.workspace_blob_bytes("ws_quota") == 300

    # Distinct 250-byte upload (300 + 250 = 550 > 500) -> MUST reject 413 BEFORE writing to disk!
    b2 = b"B" * 250
    r_over_manual = client.post(f"/api/v2/conversations/{cid}/attachments", files={"file": ("b.txt", b2, "text/plain")})
    assert r_over_manual.status_code == 413
    assert work_package_store.workspace_blob_bytes("ws_quota") == 300

    # Same over-quota rejection on /api/v2/integrations/import-attachment!
    r_over_clip = client.post(
        "/api/v2/integrations/import-attachment",
        headers={"Authorization": "Bearer tok_q"},
        json={"conversation_id": cid, "filename": "b.txt", "content_base64": base64.b64encode(b2).decode()},
    )
    assert r_over_clip.status_code == 413
    assert work_package_store.workspace_blob_bytes("ws_quota") == 300


def test_finding3_sizeless_missing_file_is_not_auto_matched_without_confirmation(isolated_db):
    """Finding #3: A missing reference with expected_byte_size=None must NOT be auto-filled by filename alone."""
    conv = [
        {
            "uuid": "cl-sizeless",
            "name": "Sizeless Missing Ref",
            "created_at": "2025-07-01T00:00:00Z",
            "chat_messages": [
                {
                    "uuid": "m1",
                    "sender": "human",
                    "text": "See notes.pdf",
                    "files": [{"file_uuid": "fuuid-999", "file_name": "notes.pdf"}],
                }
            ],
        }
    ]
    tenant_archive_store.import_json("ws_f3", json.dumps(conv), "conversations.json")
    cid = work_package_store.resolve_conversation_by_source_id("ws_f3", "cl-sizeless", "claude")
    before = work_package_store.get_thread_attachments("ws_f3", cid)
    missing_row = before["attachments"][0]
    assert missing_row["expected_byte_size"] is None
    assert missing_row["status"] == "reference_only_missing"

    # Uploading a same-named file WITHOUT attachment_id, provider_file_id, or matching size must NOT overwrite missing_row!
    res = work_package_store.attach_file_to_conversation(
        "ws_f3",
        cid,
        filename="notes.pdf",
        content_bytes=b"%PDF-1.4\nPossibly different file.",
        source_origin="manual_attach",
    )
    assert res["recovered_missing"] is False
    assert len(res["proposed_matches"]) == 1
    assert res["proposed_matches"][0]["attachment_id"] == missing_row["id"]

    mid = work_package_store.get_thread_attachments("ws_f3", cid)
    still_missing = next(a for a in mid["attachments"] if a["id"] == missing_row["id"])
    assert still_missing["status"] == "reference_only_missing"
    assert mid["coverage"]["missing"] == 1
    assert mid["coverage"]["complete"] is False

    # Explicit confirmation with attachment_id DOES upgrade the missing reference
    res_confirm = work_package_store.attach_file_to_conversation(
        "ws_f3",
        cid,
        filename="notes.pdf",
        content_bytes=b"%PDF-1.4\nConfirmed real notes.",
        attachment_id=missing_row["id"],
        source_origin="manual_attach",
    )
    assert res_confirm["recovered_missing"] is True
    after = work_package_store.get_thread_attachments("ws_f3", cid)
    assert after["coverage"]["missing"] == 0
    assert after["coverage"]["complete"] is True


def test_finding5_corrupt_projects_json_reported_in_zip_coverage(isolated_db, tmp_path):
    """Finding #5: A broken projects.json inside a ZIP export must never be silently ignored or marked complete."""
    zp = tmp_path / "broken-projects.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr(
            "conversations.json",
            json.dumps([{"uuid": "c1", "name": "Clean Thread", "chat_messages": [{"uuid": "m1", "sender": "human", "text": "Hi"}]}]),
        )
        zf.writestr("projects.json", "{not valid json!!!")

    res = tenant_archive_store.import_document_path("ws_f5", zp, "broken-projects.zip")
    assert res["work_package"] is True
    cov = res["coverage"]
    assert cov["status"] == "partial"
    assert "projects.json" in cov["unreadable"]
    assert cov.get("projects_error")
    assert len(cov["errors"]) == 1
    assert "projects.json" in (cov.get("reason") or "")


def test_compressed_zip_fitting_quota_rejected_when_extracted_blobs_exceed_limit(isolated_db, tmp_path, monkeypatch):
    """A compressed export ZIP smaller than the hosted limit must still be rejected at the shared blob-write
    boundary when its extracted .dat files exceed HOSTED_STORAGE_BYTES, rolling back newly written blobs."""
    monkeypatch.setattr(work_package_store, "HOSTED_STORAGE_BYTES", 10_000)

    # 50 KB of repetitive text compresses to < 300 bytes in ZIP_DEFLATED, fitting under 10 KB compressed
    big_text = b"A" * 50_000
    small_ok = b"small ok file"
    conv = [
        {
            "id": "cg-zip-quota-1",
            "title": "Compressed Export Quota Check",
            "create_time": 1735000000,
            "mapping": {
                "n1": {
                    "id": "n1",
                    "parent": None,
                    "message": {
                        "id": "m1",
                        "author": {"role": "user"},
                        "create_time": 1735000010,
                        "content": {"content_type": "text", "parts": ["Check both files."]},
                        "metadata": {
                            "attachments": [
                                {"id": "file-SMALL111111111", "name": "small.txt", "mimeType": "text/plain", "size": len(small_ok)},
                                {"id": "file-BIG22222222222", "name": "huge_extracted.txt", "mimeType": "text/plain", "size": len(big_text)},
                            ]
                        },
                    },
                }
            },
        }
    ]
    zp = tmp_path / "compressed-over-quota.zip"
    with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("conversations-000.json", json.dumps(conv))
        zf.writestr("file-SMALL111111111.dat", small_ok)
        zf.writestr("file-BIG22222222222.dat", big_text)
        zf.writestr("file-ORPHAN99999999.dat", b"orphan")

    # Confirm the compressed ZIP itself is way under the 10,000-byte limit!
    assert zp.stat().st_size < 3_000

    with pytest.raises(work_package_store.StorageQuotaExceededError):
        tenant_archive_store.import_document_path("ws_zip_quota", zp, "compressed-over-quota.zip")

    # Transactional rollback: even the first small blob written before the over-quota blob is rolled back!
    assert work_package_store.workspace_blob_bytes("ws_zip_quota") == 0


def test_quota_fails_closed_when_usage_cannot_be_read(isolated_db, tmp_path, monkeypatch):
    """When hosted workspace usage cannot be read, quota enforcement MUST fail closed (503 / error), never fall back."""
    from scia_api.app import create_app
    from scia_api.deps import SessionContext, require_authenticated, require_editor
    import server as legacy_server

    app = create_app(mode="local", data_dir=tmp_path / "cp_fc", legacy_platform_enabled=False, legacy_data_bridge=True)

    def _override_session():
        return SessionContext(authenticated=True, user_id="u1", workspace_id="ws_fc", role="owner", mode="hosted", plan_tier="pro")

    app.dependency_overrides[require_authenticated] = _override_session
    app.dependency_overrides[require_editor] = _override_session
    monkeypatch.setattr(
        legacy_server,
        "authenticate_api_integration",
        lambda tok: {"id": "int_fc", "workspace_id": "ws_fc", "provider": "browser_extension"} if tok == "tok_fc" else None,
    )

    tenant_archive_store.import_json(
        "ws_fc",
        json.dumps([{"id": "fc-1", "title": "Fail Closed Thread", "messages": [{"role": "user", "content": "hi"}]}]),
        "fc.json",
    )
    cid = work_package_store.resolve_conversation_by_source_id("ws_fc", "fc-1", "archive")

    # Simulate database/usage lookup failure
    def _boom(_ws):
        raise RuntimeError("simulated usage read failure")

    monkeypatch.setattr(tenant_archive_store, "usage", _boom)

    with pytest.raises(work_package_store.StorageUsageUnavailableError):
        work_package_store.enforce_hosted_storage_quota("ws_fc", 10)

    client = TestClient(app)
    r_up = client.post(f"/api/v2/conversations/{cid}/attachments", files={"file": ("x.txt", b"hello", "text/plain")})
    assert r_up.status_code == 503
    r_clip = client.post(
        "/api/v2/integrations/import-attachment",
        headers={"Authorization": "Bearer tok_fc"},
        json={"conversation_id": cid, "filename": "x.txt", "content_base64": base64.b64encode(b"hello").decode()},
    )
    assert r_clip.status_code == 503
    r_doc = client.post("/api/v2/imports/upload", files={"file": ("x.txt", b"hello", "text/plain")})
    assert r_doc.status_code == 503
    assert work_package_store.workspace_blob_bytes("ws_fc") == 0


def test_confirm_proposed_match_endpoint_and_ui_wiring(isolated_db, tmp_path):
    """Uploading a sizeless same-name file returns proposed_matches; confirming via API links it atomically with no duplicate."""
    from scia_api.app import create_app
    from scia_api.deps import SessionContext, require_authenticated, require_editor

    app = create_app(mode="local", data_dir=tmp_path / "cp_conf", legacy_platform_enabled=False, legacy_data_bridge=True)
    active_ws = {"id": "ws_conf"}

    def _override_session():
        return SessionContext(authenticated=True, user_id="u1", workspace_id=active_ws["id"], role="owner", mode="hosted", plan_tier="pro")

    app.dependency_overrides[require_authenticated] = _override_session
    app.dependency_overrides[require_editor] = _override_session

    conv = [
        {
            "uuid": "cl-confirm-1",
            "name": "Confirm Match Thread",
            "created_at": "2025-07-01T00:00:00Z",
            "chat_messages": [
                {
                    "uuid": "m1",
                    "sender": "human",
                    "text": "Review brief.pdf",
                    "files": [{"file_uuid": "fuuid-brief-1", "file_name": "brief.pdf"}],
                }
            ],
        }
    ]
    tenant_archive_store.import_json("ws_conf", json.dumps(conv), "conversations.json")
    cid = work_package_store.resolve_conversation_by_source_id("ws_conf", "cl-confirm-1", "claude")
    missing_id = work_package_store.get_thread_attachments("ws_conf", cid)["attachments"][0]["id"]

    client = TestClient(app)
    r_up = client.post(
        f"/api/v2/conversations/{cid}/attachments",
        files={"file": ("brief.pdf", b"%PDF-1.4\nReal brief content.", "application/pdf")},
    )
    assert r_up.status_code == 201
    up_data = r_up.json()
    assert up_data["recovered_missing"] is False
    assert len(up_data["proposed_matches"]) == 1
    assert up_data["proposed_matches"][0]["attachment_id"] == missing_id
    uploaded_id = up_data["attachment"]["id"]

    # Another workspace cannot confirm this match
    active_ws["id"] = "ws_other"
    r_cross = client.post(
        f"/api/v2/conversations/{cid}/attachments/{uploaded_id}/confirm-match",
        json={"target_attachment_id": missing_id},
    )
    assert r_cross.status_code == 404

    # Confirming in ws_conf atomically upgrades missing_id and removes temporary duplicate uploaded_id
    active_ws["id"] = "ws_conf"
    r_conf = client.post(
        f"/api/v2/conversations/{cid}/attachments/{uploaded_id}/confirm-match",
        json={"target_attachment_id": missing_id},
    )
    assert r_conf.status_code == 200
    cdata = r_conf.json()
    assert cdata["confirmed"] is True
    assert cdata["coverage"]["total"] == 1
    assert cdata["coverage"]["missing"] == 0
    assert cdata["coverage"]["complete"] is True
    assert cdata["attachment"]["id"] == missing_id
    assert cdata["attachment"]["provider_file_id"] == "fuuid-brief-1"

    # Verify Library UI wires proposed_matches and confirm-match endpoint
    dash_html = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
    assert "proposed_matches" in dash_html
    assert "confirmWorkPackageMatch" in dash_html
    assert "/confirm-match" in dash_html


def test_unassigned_dat_files_reported_in_zip_coverage(isolated_db, tmp_path):
    """Unlinked .dat files inside a ChatGPT export ZIP are reported honestly in unassigned_files_count."""
    zp = tmp_path / "unassigned-check.zip"
    conv = [
        {
            "id": "cg-unassigned-1",
            "title": "Unassigned Check",
            "create_time": 1735000000,
            "mapping": {
                "n1": {
                    "id": "n1",
                    "parent": None,
                    "message": {
                        "id": "m1",
                        "author": {"role": "user"},
                        "create_time": 1735000010,
                        "content": {"content_type": "text", "parts": ["Hello"]},
                    },
                }
            },
        }
    ]
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("conversations-000.json", json.dumps(conv))
        zf.writestr("file-inline-libfile_orphan1.dat", b"orphan library file")
        zf.writestr("file-inline-libfile_orphan2.dat", b"orphan library file 2")

    res = tenant_archive_store.import_document_path("ws_un", zp, "unassigned-check.zip")
    assert res["coverage"]["unassigned_files_count"] == 2
    assert len(res["coverage"]["unassigned_files_sample"]) == 2


def test_real_user_exports_readonly_smoke(isolated_db):
    """Read-only smoke verification against real local CHAT GPT and CLAUDE DATA samples if present on this machine."""
    cg_dir = Path(r"C:\Users\SEEDN\Downloads\CHAT GPT")
    cl_dir = Path(r"C:\Users\SEEDN\Downloads\CLAUDE DATA")

    if (cg_dir / "conversations-000.json").is_file():
        asset_map = {}
        map_p = cg_dir / "conversation_asset_file_names.json"
        if map_p.is_file():
            asset_map = json.loads(map_p.read_text(encoding="utf-8-sig", errors="replace"))
        convs = json.loads((cg_dir / "conversations-000.json").read_text(encoding="utf-8"))
        # Pick the first conversation that actually has attachments or asset_pointers
        picked = []
        for c in convs:
            msgs = archive_store._messages(c, archive_store._source_id(c, 0))
            atts = work_package_store.extract_conversation_attachments(c, msgs, asset_file_names=asset_map)
            if atts:
                picked.append(c)
            if len(picked) >= 3:
                break
        assert picked, "Expected real ChatGPT conversations with attachments in shard 0"
        res = tenant_archive_store.import_json("ws_real_cg", json.dumps(picked), "real-cg-sample.json")
        assert res["conversations"] == len(picked)
        # Resolve blobs against real cg_dir read-only
        rel_files = [p.name for p in cg_dir.iterdir() if p.is_file()]
        lookup = work_package_store._build_chatgpt_asset_lookup(rel_files)

        def _ro_resolver(pfid, fname):
            cand = lookup.get(pfid) or lookup.get(f"{pfid}.dat")
            if not cand:
                return None
            fp = cg_dir / cand
            return (fp.read_bytes(), fp.name) if fp.is_file() and fp.stat().st_size < 25 * 1024 * 1024 else None

        total_found = 0
        for idx, raw_c in enumerate(picked):
            sid = archive_store._source_id(raw_c, idx)
            cid = work_package_store.resolve_conversation_by_source_id("ws_real_cg", sid, "chatgpt")
            msgs = archive_store._messages(raw_c, sid)
            cov = work_package_store.index_conversation_attachments(
                "ws_real_cg", cid, raw_c, msgs, asset_file_names=asset_map, blob_resolver=_ro_resolver, source_origin="export_dir"
            )
            total_found += cov["total"]
        assert total_found > 0

    if (cl_dir / "conversations.json").is_file():
        convs = json.loads((cl_dir / "conversations.json").read_text(encoding="utf-8"))
        picked = []
        for c in convs:
            msgs = archive_store._messages(c, archive_store._source_id(c, 0))
            atts = work_package_store.extract_conversation_attachments(c, msgs)
            if any(a["kind"] == "artifact" for a in atts) or any(a["status"] == "inline_text_recovered" for a in atts):
                picked.append(c)
            if len(picked) >= 3:
                break
        assert picked, "Expected real Claude conversations with inline attachments or artifacts"
        res = tenant_archive_store.import_json("ws_real_cl", json.dumps(picked), "real-cl-sample.json")
        assert res["conversations"] == len(picked)
        text_or_preserved = 0
        for idx, raw_c in enumerate(picked):
            sid = archive_store._source_id(raw_c, idx)
            cid = work_package_store.resolve_conversation_by_source_id("ws_real_cl", sid, "claude")
            wp = work_package_store.get_thread_attachments("ws_real_cl", cid)
            text_or_preserved += wp["coverage"]["readable_text_recovered"] + wp["coverage"]["original_files_preserved"]
        assert text_or_preserved > 0
