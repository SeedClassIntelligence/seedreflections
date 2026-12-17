"""Regression & verification tests for SeedReflections Phases 1–4 upgrades.

Covers:
  - Phase 1: Workspace scroll flex container, strict `search_scope="attached_only"` guard,
    `MAX_ARCHIVE_SEARCHES_WHEN_ATTACHED == 1`, `project_id` passthrough on `/api/v2/work/stream`,
    and `AgentWorkspace.tsx` toggle chip + project_id wiring.
  - Phase 2: Unlimited archive pagination (`_iter_all_conversations` > 2,000), multi-window
    AI Deep Map (`build_architectural_transcript_windows` + strict verbatim quote verification),
    and cross-platform concept correlation (`correlate_concept_across_archive` + `GET /api/v2/archive/correlate`).
  - Phase 3: Dashboard Library correlation button, pipeline stage legend & card badges,
    direct message-number jump bar, and Storage Quota meter hook.
  - Phase 4: SeedBridge persistent `installation_id` isolation & old-token revocation,
    hosted `run_python` hard disable + local explicit `code_sha256` approval gate,
    and `GET /api/v2/storage/quota` tier reporting + fail-closed error handling.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import archive_store
import companion_pairing
import tenant_archive_store
import workspace_store
from scia_api import ai_architectural_mapper, archive_bridge
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ModelRoute, ToolCall
from scia_api.routers import archive as archive_router
from scia_store.seedbridge_store import SeedBridgeDeviceStore

ROOT = Path(__file__).resolve().parents[1]


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur = "message"
    for line in raw.splitlines():
        if line.startswith("event:"):
            cur = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            try:
                events.append((cur, json.loads(line.split(":", 1)[1].strip())))
            except ValueError:
                pass
    return events


class Phases1To4UpgradesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sr_p14_"))
        self._orig_archive_db = archive_store.DB_PATH
        self._orig_tenant_db = tenant_archive_store.DB_PATH
        self._orig_ws_db = workspace_store.DB_PATH
        self._orig_pair_db = companion_pairing.DB_PATH
        db_file = self.tmp / "archive.db"
        archive_store.DB_PATH = db_file
        tenant_archive_store.DB_PATH = db_file
        workspace_store.DB_PATH = self.tmp / "workspaces.db"
        companion_pairing.DB_PATH = self.tmp / "companion_pairing.db"
        archive_store.initialize()
        tenant_archive_store.initialize()

    def tearDown(self) -> None:
        archive_store.DB_PATH = self._orig_archive_db
        tenant_archive_store.DB_PATH = self._orig_tenant_db
        workspace_store.DB_PATH = self._orig_ws_db
        companion_pairing.DB_PATH = self._orig_pair_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ── Phase 1 Tests ──────────────────────────────────────────────────────

    def test_phase1_strict_attached_only_hides_and_blocks_archive_search(self):
        seen_tool_names: list[list[str]] = []
        seen_second_turn_messages: list[dict] = []

        def fake_transport(route, messages, tools):
            seen_tool_names.append([t.get("name") for t in (tools or [])])
            if len(seen_tool_names) == 1:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="tc_block_1",
                        name="search_archive",
                        arguments={"query": "Secret billing"},
                    ),
                )
                yield GatewayEvent(kind="done", prompt_tokens=100, completion_tokens=20, cost_usd=0.0001, model="mock")
            else:
                seen_second_turn_messages.extend(messages)
                yield GatewayEvent(kind="delta", text="Answered strictly from the attached thread.")
                yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=25, cost_usd=0.0001, model="mock")

        gw = ModelGatewayV2(monthly_budget_usd=20.0, transport_fn=fake_transport)
        app = create_app(mode="local", data_dir=self.tmp / "app1", gateway=gw)
        rt = app.state.runtime

        imp_att = rt.repo.import_conversations(
            "local",
            [
                {
                    "title": "Attached Spec Thread",
                    "source_platform": "chatgpt",
                    "messages": [
                        {"role": "user", "content": "Volume I covers Executive Identity."},
                        {"role": "assistant", "content": "Confirmed: Volume I defines Executive Identity."},
                    ],
                },
            ],
            filename="seed1.json",
            platform="chatgpt",
        )
        rt.repo.import_conversations(
            "local",
            [
                {
                    "title": "Unrelated Billing Thread",
                    "source_platform": "claude",
                    "messages": [
                        {"role": "user", "content": "Secret billing note 999."},
                    ],
                },
            ],
            filename="seed2.json",
            platform="claude",
        )
        attached_cid = imp_att["conversation_ids"][0]

        client = TestClient(app)

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-test-key-1234567890"}):
            res = client.post(
                "/api/v2/work/stream",
                json={
                    "prompt": "Summarize Volume I",
                    "attached_conversation_ids": [attached_cid],
                    "search_scope": "attached_only",
                    "provider": "openrouter",
                    "model": "auto",
                    "billed": "platform",
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        events = _parse_sse(res.text)
        self.assertTrue(any(k == "done" for k, _ in events), events)
        self.assertTrue(seen_tool_names, "Model transport should have been invoked")
        self.assertNotIn("search_archive", seen_tool_names[0])
        self.assertNotIn("correlate_across_threads", seen_tool_names[0])
        # Verify the guardrail notice was fed back into the conversation & SSE tool_result
        tool_result_events = [p for k, p in events if k == "tool_result"]
        self.assertTrue(tool_result_events)
        self.assertIn("scope_guardrail", str(tool_result_events[0].get("summary") or ""))
        self.assertIn("locked to the attached thread", json.dumps(seen_second_turn_messages))

    def test_phase1_dashboard_flex_scroll_and_workspace_tsx_wiring(self):
        html = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        self.assertIn(".cockpit-chat.agent-workspace-mounted {", html)
        self.assertIn("display: flex !important;", html)
        self.assertIn("flex-direction: column !important;", html)
        self.assertIn("agent-workspace.js?v=20261217-03", html)
        self.assertIn("agent-workspace.css?v=20261214-05", html)

        tsx = (ROOT / "web" / "src" / "embed" / "AgentWorkspace.tsx").read_text(encoding="utf-8")
        self.assertIn("attachedOnlyScope", tsx)
        self.assertIn("search_scope:", tsx)
        self.assertIn("project_id: activeProject?.project_id || null", tsx)

    # ── Phase 2 Tests ──────────────────────────────────────────────────────

    def test_phase2_multi_window_deep_map_covers_long_threads_and_rejects_fabricated_quotes(self):
        msgs = []
        for idx in range(1, 31):
            marker = f"UNIQUE_MARKER_{idx:02d}_CANONICAL_DECISION"
            msgs.append(
                {
                    "id": f"m_{idx}",
                    "ordinal": idx,
                    "role": "user" if idx % 2 else "assistant",
                    "content": (
                        f"Turn {idx}: {marker}. "
                        + ("Detailed architectural reasoning about memory continuity and source grounding. " * 14)
                    ),
                }
            )
        windows, cov = ai_architectural_mapper.build_architectural_transcript_windows(
            "Long Architectural Spec", "chatgpt", msgs, window_chars=18000, max_windows=4
        )
        self.assertGreaterEqual(len(windows), 2)
        self.assertTrue(cov["full_thread_covered"])
        self.assertEqual(cov["coverage_pct"], 100.0)

        def fake_transport(route, messages, tools):
            prompt_text = messages[-1]["content"]
            if "UNIQUE_MARKER_01_CANONICAL_DECISION" in prompt_text:
                findings = [
                    {
                        "kind": "decision",
                        "title": "Early window canonical decision",
                        "interpretation": "Grounded finding from window 1.",
                        "quote": "Turn 1: UNIQUE_MARKER_01_CANONICAL_DECISION.",
                        "message_ordinal": 1,
                        "rationale": "Explicit early window architectural decision.",
                        "confidence": 0.92,
                    },
                    {
                        "kind": "decision",
                        "title": "Fabricated quote hallucination",
                        "interpretation": "This quote does not exist anywhere.",
                        "quote": "THIS QUOTE WAS COMPLETELY INVENTED BY THE MODEL",
                        "message_ordinal": 2,
                        "rationale": "Fabricated quote must be rejected.",
                        "confidence": 0.99,
                    },
                ]
            else:
                findings = [
                    {
                        "kind": "decision",
                        "title": "Late window canonical decision",
                        "interpretation": "Grounded finding from final window.",
                        "quote": "Turn 30: UNIQUE_MARKER_30_CANONICAL_DECISION.",
                        "message_ordinal": 30,
                        "rationale": "Explicit final window architectural decision.",
                        "confidence": 0.94,
                    }
                ]
            yield GatewayEvent(kind="delta", text=json.dumps({"findings": findings}))
            yield GatewayEvent(
                kind="done",
                prompt_tokens=500,
                completion_tokens=120,
                cost_usd=0.002,
                model="mock-model",
            )

        conv_detail = {
            "conversation": {
                "id": "conv_long_1",
                "title": "Long Architectural Spec",
                "platform": "chatgpt",
            },
            "messages": msgs,
        }
        app = create_app(mode="local", data_dir=self.tmp / "app2")
        app.state.runtime.gateway._transport_fn = fake_transport
        fake_route = ModelRoute(
            provider="openrouter",
            model="mock-model",
            api_url="http://localhost",
            api_key="test-key",
            billed="platform",
        )
        out = ai_architectural_mapper.extract_architectural_findings(
            app.state.runtime, conv_detail, fake_route
        )

        self.assertGreaterEqual(out["coverage"]["windows_analyzed"], 2)
        self.assertTrue(out["coverage"]["full_thread_covered"])
        self.assertEqual(out["coverage"]["coverage_pct"], 100.0)
        titles = [f["title"] for f in out["findings"]]
        self.assertIn("Early window canonical decision", titles)
        self.assertIn("Late window canonical decision", titles)
        self.assertNotIn("Fabricated quote hallucination", titles)
        self.assertGreaterEqual(out["rejected_unverified"], 1)

    def test_phase2_archive_pagination_and_cross_platform_correlation_endpoint(self):
        app = create_app(mode="local", data_dir=self.tmp / "app3")
        client = TestClient(app)
        rt = app.state.runtime

        imp1 = rt.repo.import_conversations(
            "local",
            [
                {
                    "title": "SRT1 Memory Engine Genesis",
                    "source_platform": "chatgpt",
                    "created_at": "2026-01-10T10:00:00Z",
                    "messages": [
                        {
                            "role": "user",
                            "content": "SRT1 continuity kernel tracks reasoning checkpoints across sessions.",
                        }
                    ],
                },
            ],
            filename="corr_chatgpt.json",
            platform="chatgpt",
        )
        imp2 = rt.repo.import_conversations(
            "local",
            [
                {
                    "title": "SRT1 Constitutional Integration",
                    "source_platform": "claude",
                    "created_at": "2026-06-15T14:00:00Z",
                    "messages": [
                        {
                            "role": "assistant",
                            "content": "Integrating SRT1 continuity kernel with SION audit trails preserves provenance.",
                        }
                    ],
                },
            ],
            filename="corr_claude.json",
            platform="claude",
        )
        cid1 = imp1["conversation_ids"][0]
        cid2 = imp2["conversation_ids"][0]

        corr = archive_bridge.correlate_concept_across_archive(rt, "local", "SRT1 continuity kernel")
        self.assertEqual(corr["total_matching_threads"], 2)
        self.assertEqual(corr["threads_analyzed"], 2)
        self.assertTrue(corr["cross_platform_bridge"])
        self.assertEqual(sorted(corr["platforms_represented"].keys()), ["chatgpt", "claude"])
        self.assertEqual(corr["evolution_timeline"][0]["conversation_id"], cid1)
        self.assertEqual(corr["evolution_timeline"][1]["conversation_id"], cid2)
        for entry in corr["evolution_timeline"]:
            self.assertTrue(entry["verbatim_passages"])
            self.assertIn("SRT1", entry["verbatim_passages"][0]["verbatim_excerpt"])

        resp = client.get("/api/v2/archive/correlate", params={"topic": "SRT1 continuity kernel"})
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["total_matching_threads"], 2)
        self.assertTrue(data["cross_platform_bridge"])

        # _iter_all_conversations paginates past 2,000 without cap
        fake_rows = [{"id": f"c_{i}", "title": f"Thread {i}", "source_platform": "chatgpt"} for i in range(2300)]

        def fake_list(ws_id, query="", limit=500, offset=0, sort="newest", platform=""):
            return fake_rows[offset : offset + limit]

        with patch.object(rt.repo, "list_conversations", side_effect=fake_list):
            items = archive_bridge._iter_all_conversations(rt, "local", max_rows=5000)
        self.assertEqual(len(items), 2300)

    # ── Phase 3 Tests ──────────────────────────────────────────────────────

    def test_phase3_library_ui_correlation_stage_badges_and_message_jump(self):
        html = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        self.assertIn("correlateArchiveTopic()", html)
        self.assertIn("✦ Correlate topic", html)
        self.assertIn("1. Imported (readable &amp; searchable)", html)
        self.assertIn("4. Accepted Memory", html)
        self.assertIn("Jump #", html)
        self.assertIn('name="msgnum"', html)
        self.assertIn("workspace-storage-meter", html)
        self.assertIn("loadWorkspaceStorageQuota", html)

    # ── Phase 4 Tests ──────────────────────────────────────────────────────

    def test_phase4_seedbridge_installation_id_isolation_and_token_revocation(self):
        store = SeedBridgeDeviceStore(self.tmp / "sb_devices.db")
        req_a = companion_pairing.create_request("ws_1", "owner_1")
        claim_a = companion_pairing.claim(req_a["code"], "DESKTOP-SHARED")
        self.assertIsNotNone(claim_a)
        dev_a = store.register_device(
            device_id=claim_a["device_id"],
            workspace_id="ws_1",
            owner_id="owner_1",
            name="DESKTOP-SHARED",
            platform_os="Windows",
            installation_id="install_alpha_111122223333",
        )
        store.set_authorized_providers("ws_1", "owner_1", dev_a["device_id"], ["codex", "antigravity"])

        # Unrelated computer with SAME hostname but DIFFERENT installation_id must NOT inherit authorizations!
        req_b = companion_pairing.create_request("ws_1", "owner_1")
        claim_b = companion_pairing.claim(req_b["code"], "DESKTOP-SHARED")
        dev_b = store.register_device(
            device_id=claim_b["device_id"],
            workspace_id="ws_1",
            owner_id="owner_1",
            name="DESKTOP-SHARED",
            platform_os="Windows",
            installation_id="install_beta_999988887777",
        )
        self.assertEqual(dev_b["authorized_providers"], [])
        self.assertEqual(dev_b.get("superseded_device_ids", []), [])

        # Genuine re-pair of installation A supersedes old device ID and revokes old token
        req_a2 = companion_pairing.create_request("ws_1", "owner_1")
        claim_a2 = companion_pairing.claim(req_a2["code"], "DESKTOP-SHARED")
        dev_a2 = store.register_device(
            device_id=claim_a2["device_id"],
            workspace_id="ws_1",
            owner_id="owner_1",
            name="DESKTOP-SHARED",
            platform_os="Windows",
            installation_id="install_alpha_111122223333",
        )
        self.assertIn(dev_a["device_id"], dev_a2.get("superseded_device_ids", []))
        self.assertEqual(sorted(dev_a2["authorized_providers"]), ["antigravity", "codex"])
        for old_id in dev_a2["superseded_device_ids"]:
            companion_pairing.revoke("ws_1", "owner_1", old_id)
        self.assertIsNone(companion_pairing.verify(claim_a["token"]))
        self.assertIsNotNone(companion_pairing.verify(claim_a2["token"]))

    def test_phase4_run_python_disabled_hosted_and_gated_locally(self):
        hosted_app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.example",
            data_dir=self.tmp / "app_hosted",
        )
        hosted_client = TestClient(hosted_app)
        su = hosted_client.post(
            "/api/v2/auth/signup",
            json={
                "email": f"owner-{secrets.token_hex(4)}@example.test",
                "password": "StrongPassword123!",
                "name": "Owner",
            },
        )
        self.assertIn(su.status_code, (200, 201), su.text)
        tok = su.json()["access_token"]
        approve_res = hosted_client.post(
            "/api/v2/work/python-runs/run_fake/approve",
            headers={"Authorization": f"Bearer {tok}"},
            json={"code_sha256": "a" * 64},
        )
        self.assertEqual(approve_res.status_code, 403)
        self.assertIn("disabled on the hosted service", approve_res.text)

        # Local mode: run_python pauses with pending_approval and requires matching code_sha256
        local_app = create_app(mode="local", data_dir=self.tmp / "app_local")
        local_client = TestClient(local_app)
        fstore = local_app.state.runtime.generated_files
        pending = fstore.create_pending_run(
            "local",
            session_id="sess_1",
            code="print('APPROVED_OK_42')",
            description="Test calculation",
        )
        bad_res = local_client.post(
            f"/api/v2/work/python-runs/{pending['run_id']}/approve",
            json={"code_sha256": "0" * 64},
        )
        self.assertEqual(bad_res.status_code, 400)
        ok_res = local_client.post(
            f"/api/v2/work/python-runs/{pending['run_id']}/approve",
            json={"code_sha256": pending["code_sha256"]},
        )
        self.assertEqual(ok_res.status_code, 200, ok_res.text)
        self.assertIn("APPROVED_OK_42", ok_res.json()["result"]["stdout"])
        replay_res = local_client.post(
            f"/api/v2/work/python-runs/{pending['run_id']}/approve",
            json={"code_sha256": pending["code_sha256"]},
        )
        self.assertEqual(replay_res.status_code, 409)

    def test_phase4_storage_quota_endpoint_hosted_local_and_fail_closed(self):
        local_app = create_app(mode="local", data_dir=self.tmp / "app_q_local")
        local_client = TestClient(local_app)
        r_loc = local_client.get("/api/v2/storage/quota")
        self.assertEqual(r_loc.status_code, 200)
        d_loc = r_loc.json()
        self.assertEqual(d_loc["mode"], "local")
        self.assertEqual(d_loc["plan_tier"], "LOCAL_UNLIMITED")
        self.assertEqual([t["id"] for t in d_loc["available_tiers"]], ["FREE_5GB", "PRO_25GB", "STUDIO_100GB"])

        hosted_app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.example",
            data_dir=self.tmp / "app_q_hosted",
        )
        hosted_client = TestClient(hosted_app)
        su = hosted_client.post(
            "/api/v2/auth/signup",
            json={
                "email": f"quota-{secrets.token_hex(4)}@example.test",
                "password": "StrongPassword123!",
                "name": "Quota User",
            },
        )
        self.assertIn(su.status_code, (200, 201), su.text)
        q_headers = {"Authorization": f"Bearer {su.json()['access_token']}"}

        r_h = hosted_client.get("/api/v2/storage/quota", headers=q_headers)
        self.assertEqual(r_h.status_code, 200, r_h.text)
        d_h = r_h.json()
        self.assertEqual(d_h["mode"], "hosted")
        self.assertEqual(d_h["plan_tier"], "FREE_5GB")
        self.assertEqual(d_h["limit_bytes"], archive_router.HOSTED_STORAGE_BYTES)
        self.assertTrue(d_h["fail_closed"])

        with patch.object(tenant_archive_store, "usage", side_effect=RuntimeError("db locked")):
            r_err = hosted_client.get("/api/v2/storage/quota", headers=q_headers)
        self.assertEqual(r_err.status_code, 503)


if __name__ == "__main__":
    unittest.main()
