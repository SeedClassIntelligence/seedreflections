"""Regression tests for Standalone Module System, Conversation-Card LLM Classifier,
resumable checkpointing, 429 Retry-After handling, Context Packets, Portfolio Ask,
on-demand 4-layer MI/MKH/MIKH/MIE dissection, and Per-Provider Config Slots."""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import archive_store
import companion_pairing
import tenant_archive_store
import workspace_store
from scia_api import module_system as sms
from scia_api.app import create_app

ROOT = Path(__file__).resolve().parents[1]


class StandaloneModuleSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sr_sms_"))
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

    def test_qwen3_think_strip_and_conversation_card_builder(self) -> None:
        raw = '<think>Let me analyze these cards carefully.\n{"fake": 1}</think>\n```json\n{"classifications":[{"conversation_id":"c1","module_set":"scia"}]}\n```'
        parsed = sms.parse_llm_json_safely(raw)
        self.assertEqual(parsed["classifications"][0]["module_set"], "scia")

        turns = [
            {"turn_id": "t001", "speaker": "owner", "text": "ok"},
            {"turn_id": "t002", "speaker": "owner", "text": "Design SRT1 thread continuity integration for SeedReflections."},
            {"turn_id": "t003", "speaker": "assistant", "text": "Wrong assumption about deleting archives."},
            {"turn_id": "t004", "speaker": "owner", "text": "No, that's wrong — never delete archives, quarantine drift instead."},
            {"turn_id": "t005", "speaker": "assistant", "text": "## SRT1 Continuity Ledger\n### Drift Quarantine Rules\nImmutable append-only ledger."},
            {"turn_id": "t006", "speaker": "owner", "text": "Finalize the SRT1 integration spec."},
        ]
        card, drift_cnt = sms.build_conversation_card("conv_srt1", "SRT1 System Integration", "chatgpt", turns, max_chars=1200)
        self.assertEqual(drift_cnt, 1)
        self.assertLessEqual(len(card), 1200)
        self.assertIn("TITLE: SRT1 System Integration", card)
        self.assertIn("SRT1 Continuity Ledger", card)
        self.assertNotIn("Wrong assumption about deleting archives", card)

    def test_http_429_retry_after_honored_and_no_silent_regex_fallback(self) -> None:
        sleeps: list[float] = []
        attempts = {"n": 0}

        class _FakeResp:
            def __init__(self, payload: dict):
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=120):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    {"Retry-After": "2.5"},
                    io.BytesIO(b'{"error":{"message":"Rate limit reached"}}'),
                )
            return _FakeResp({
                "choices": [{"message": {"content": '<think>ok</think>{"ok": true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            })

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            parsed, _meta = sms.call_llm_json(
                provider_kind="openai_compatible",
                api_url="https://api.groq.com/openai/v1",
                model="qwen/qwen3.8-27b",
                api_key="gsk_test_key",
                system_prompt="sys",
                user_prompt="usr",
                sleep_fn=lambda s: sleeps.append(s),
            )
        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(attempts["n"], 2)
        self.assertEqual(sleeps, [2.5])

    def test_pause_resume_checkpointing_and_zero_silent_fallback_on_error(self) -> None:
        store = sms.ModuleSystemStore(self.tmp / "sms.db")
        for i in range(6):
            store.upsert_session_card(
                "local",
                conversation_id=f"c{i}",
                platform="chatgpt",
                title=f"SRT1 Spec Part {i}",
                turns=[{"turn_id": "t001", "speaker": "owner", "text": f"Build SRT1 module part {i}"}],
            )

        pause_ev = threading.Event()
        calls = {"n": 0}

        def fake_llm_pause(**kwargs):
            calls["n"] += 1
            # Extract IDs from prompt
            ids = [line.split("ID: ", 1)[1].strip() for line in kwargs["user_prompt"].splitlines() if line.startswith("ID: ")]
            if calls["n"] == 1:
                # Pause right after first batch succeeds!
                pause_ev.set()
                return {
                    "classifications": [
                        {
                            "conversation_id": cid,
                            "module_set": "scia",
                            "project_module": "SRT-1",
                            "core_ideal": f"Building SRT1 continuity part {cid}.",
                            "value_tier": "CORE_PROJECT",
                        }
                        for cid in ids
                    ]
                }, {"model": "qwen/qwen3.8-27b"}
            raise AssertionError("Should have paused before second batch")

        job1 = store.run_classification_sync(
            "local",
            batch_size=2,
            inter_batch_delay_s=0.0,
            override_config={"slot": "groq_qwen", "provider_kind": "openai_compatible", "api_url": "https://api.groq.com/openai/v1", "model": "qwen/qwen3.8-27b", "api_key": "k"},
            llm_caller=fake_llm_pause,
            pause_event=pause_ev,
        )
        self.assertEqual(job1["status"], "paused")
        self.assertEqual(job1["classified_count"], 2)

        # Resume: simulate batch 2 failing with LLM error (must NOT fall back to regex!) and batch 3 succeeding
        resume_calls = {"n": 0}

        def fake_llm_resume(**kwargs):
            resume_calls["n"] += 1
            ids = [line.split("ID: ", 1)[1].strip() for line in kwargs["user_prompt"].splitlines() if line.startswith("ID: ")]
            if resume_calls["n"] == 1:
                raise sms.LLMCallError("Simulated Groq 503 outage", status_code=503, provider="groq_qwen", model="qwen/qwen3.8-27b")
            return {
                "classifications": [
                    {
                        "conversation_id": cid,
                        "module_set": "scia",
                        "project_module": "SRT1",
                        "core_ideal": f"Building SRT1 continuity part {cid}.",
                        "value_tier": "CORE_PROJECT",
                    }
                    for cid in ids
                ]
            }, {"model": "qwen/qwen3.8-27b"}

        job2 = store.run_classification_sync(
            "local",
            batch_size=2,
            inter_batch_delay_s=0.0,
            override_config={"slot": "groq_qwen", "provider_kind": "openai_compatible", "api_url": "https://api.groq.com/openai/v1", "model": "qwen/qwen3.8-27b", "api_key": "k"},
            llm_caller=fake_llm_resume,
        )
        self.assertEqual(job2["status"], "completed_with_errors")
        self.assertEqual(job2["classified_count"], 2)
        self.assertEqual(job2["error_count"], 2)

        ov = store.get_overview("local")
        self.assertEqual(ov["status_counts"]["classified"], 4)
        self.assertEqual(ov["status_counts"]["error"], 2)
        self.assertEqual(len(ov["llm_errors"]), 2)
        # Verify failed threads were NOT silently classified by regex!
        err_rows = store.list_sessions("local", status="error")["sessions"]
        self.assertEqual(len(err_rows), 2)
        self.assertTrue(all(r["module_set"] == "" for r in err_rows))

        # Now resume_failed_only=True should retry ONLY those 2 error rows
        def fake_llm_retry(**kwargs):
            ids = [line.split("ID: ", 1)[1].strip() for line in kwargs["user_prompt"].splitlines() if line.startswith("ID: ")]
            self.assertEqual(len(ids), 2)
            return {
                "classifications": [
                    {
                        "conversation_id": cid,
                        "module_set": "scia",
                        "project_module": "SRT1",
                        "core_ideal": f"Recovered SRT1 part {cid}.",
                        "value_tier": "CORE_PROJECT",
                    }
                    for cid in ids
                ]
            }, {"model": "qwen/qwen3.8-27b"}

        job3 = store.run_classification_sync(
            "local",
            batch_size=2,
            resume_failed_only=True,
            inter_batch_delay_s=0.0,
            override_config={"slot": "groq_qwen", "provider_kind": "openai_compatible", "api_url": "https://api.groq.com/openai/v1", "model": "qwen/qwen3.8-27b", "api_key": "k"},
            llm_caller=fake_llm_retry,
        )
        self.assertEqual(job3["status"], "completed")
        self.assertEqual(store.get_overview("local")["status_counts"]["classified"], 6)
        self.assertEqual(store.get_overview("local")["status_counts"]["error"], 0)

    def test_full_api_workflow_context_packet_reassign_dissect_and_provider_slots(self) -> None:
        app = create_app(mode="local", data_dir=self.tmp / "app1")
        rt = app.state.runtime
        client = TestClient(app)

        # Seed two conversations into archive
        imp = rt.repo.import_conversations(
            "local",
            [
                {
                    "title": "Digital Product Research",
                    "source_platform": "chatgpt",
                    "messages": [
                        {"role": "user", "content": "Help me research digital products and templates we can sell online."},
                        {"role": "assistant", "content": "## Digital Product Roadmap\nStep 1: validate niche templates.\nStep 2: launch landing page and checkout."},
                    ],
                },
                {
                    "title": "Biznetiks Agent Genome",
                    "source_platform": "claude",
                    "messages": [
                        {"role": "user", "content": "Build the biological executive genome for Biznetiks with strict MI principles and MKH steps."},
                        {"role": "assistant", "content": "Core principle: every agent must maintain biological alignment. Step 1: define the executive genome schema."},
                    ],
                },
            ],
            filename="seed.json",
            platform="chatgpt",
        )
        cid_dp, cid_bio = imp["conversation_ids"][0], imp["conversation_ids"][1]

        # 1) Sync archive at $0 tokens
        sync_resp = client.post("/api/v2/modules/sync-archive", json={"limit": 100})
        self.assertEqual(sync_resp.status_code, 200, sync_resp.text)
        self.assertEqual(sync_resp.json()["inserted"], 2)

        # 2) Reassign & merge controls
        r_move = client.post(
            "/api/v2/modules/reassign-session",
            json={
                "conversation_id": cid_dp,
                "module_set": "digital-products-and-business",
                "project_module": "Digital Products",
                "value_tier": "PRODUCT_IDEA",
                "core_ideal": "Researching high-margin digital product templates and monetization channels.",
            },
        )
        self.assertEqual(r_move.status_code, 200, r_move.text)
        self.assertEqual(r_move.json()["session"]["classification_status"], "manual")

        client.post(
            "/api/v2/modules/reassign-session",
            json={
                "conversation_id": cid_bio,
                "module_set": "scia",
                "project_module": "Biznetiks",
                "value_tier": "CORE_PROJECT",
                "core_ideal": "Designing the 36 biological executive agent genomes for Bionetiks.",
            },
        )
        r_merge = client.post(
            "/api/v2/modules/merge-projects",
            json={"source_project_module": "Biznetiks", "target_project_module": "Bionetiks"},
        )
        self.assertEqual(r_merge.status_code, 200, r_merge.text)
        self.assertEqual(r_merge.json()["merged_count"], 1)

        # 3) On-demand 4-layer MI/MKH/MIKH/MIE dissection (anti-premature-MIE guard verified!)
        def fake_dissect_llm(**kwargs):
            return {
                "seeds": [
                    {
                        "title": "Bionetiks Biological Executive Genome",
                        "description": "Design biologically aligned executive agent genomes.",
                        "status": "growing",
                        "MI": [{"statement": "Agents maintain biological alignment", "turn_id": "t002", "verbatim_quote": "every agent must maintain biological alignment"}],
                        "MKH": [{"statement": "Define genome schema", "turn_id": "t002", "verbatim_quote": "define the executive genome schema"}],
                        "MIKH": [],
                        # Attempt to sneak a fabricated/wishful MIE quote -> must be rejected by verifier!
                        "MIE": [{"statement": "Maybe launch later", "turn_id": "t002", "verbatim_quote": "every agent must maintain biological alignment"}],
                        "next_watering_needed": [],
                    }
                ]
            }, {"model": "qwen/qwen3.8-27b"}

        dis_res = rt.module_system.dissect_on_demand(
            rt,
            "local",
            conversation_id=cid_bio,
            override_config={"slot": "groq_qwen", "provider_kind": "openai_compatible", "api_url": "https://api.groq.com/openai/v1", "model": "qwen/qwen3.8-27b", "api_key": "k"},
            llm_caller=fake_dissect_llm,
        )
        self.assertEqual(dis_res["seeds_created"], 1)
        seed = dis_res["dissections"][0]
        self.assertEqual(seed["scia_maturity_stage"], "UNFOLDING_MKH")
        self.assertEqual(seed["scia_4layer_profile"]["MIE"]["status"], "DORMANT_NEEDS_WATERING")
        self.assertTrue(any("MIE" in w for w in seed["next_watering_needed"]))

        # 4) Context Packet with source refs & reduction telemetry
        pkt_resp = client.post(
            "/api/v2/modules/context-packet",
            json={"module_set": "scia", "project_module": "Bionetiks", "include_4layer": True},
        )
        self.assertEqual(pkt_resp.status_code, 200, pkt_resp.text)
        pkt = pkt_resp.json()
        self.assertEqual(pkt["session_count"], 1)
        self.assertEqual(pkt["dissection_count"], 1)
        self.assertIn("Bionetiks", pkt["packet_md"])
        self.assertTrue(pkt["source_references"])

        # 5) Export Qwen3 QLoRA training JSONL
        jsonl_resp = client.post("/api/v2/modules/export-qwen-training-jsonl")
        self.assertEqual(jsonl_resp.status_code, 200)
        self.assertEqual(jsonl_resp.headers.get("X-Exported-Examples"), "1")
        parsed_line = json.loads(jsonl_resp.text.strip().splitlines()[0])
        self.assertEqual(len(parsed_line["messages"]), 3)

        # 6) Per-Provider Saved Config Slots — switching slots never overwrites another provider's URL/model
        s1 = client.post(
            "/api/v2/settings/provider-slots",
            json={"slot": "groq_qwen", "api_url": "https://api.groq.com/openai/v1", "model": "qwen/qwen3.8-27b", "set_active": True},
        )
        self.assertEqual(s1.status_code, 200, s1.text)
        s2 = client.post(
            "/api/v2/settings/provider-slots",
            json={"slot": "ollama", "api_url": "http://127.0.0.1:11434", "model": "qwen4:35b", "set_active": True},
        )
        self.assertEqual(s2.status_code, 200, s2.text)
        slots = {s["slot"]: s for s in s2.json()["slots"]}
        self.assertEqual(slots["groq_qwen"]["api_url"], "https://api.groq.com/openai/v1")
        self.assertEqual(slots["groq_qwen"]["model"], "qwen/qwen3.8-27b")
        self.assertEqual(slots["ollama"]["model"], "qwen4:35b")

        # 7) JS syntax check & dashboard wiring check
        node = shutil.which("node")
        self.assertIsNotNone(node)
        chk = subprocess.run([node, "--check", "assets/module-system.js"], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)
        dash = (ROOT / "consumer-dashboard.html").read_text(encoding="utf-8")
        self.assertIn('id="section-modules"', dash)
        self.assertRegex(dash, r'assets/module-system\.js\?v=\d{8}-\d+')
        self.assertIn("testSmsProviderSlot()", dash)

    def test_embedded_code_fence_json_and_multichunk_merge(self) -> None:
        raw = json.dumps(
            {
                "seeds": [
                    {
                        "title": "SCIA Code Audit",
                        "MI": [{"statement": "Keep modules isolated", "turn_id": "t001", "verbatim_quote": "```python\n(status, resp) = run()\n```"}],
                    }
                ]
            }
        )
        parsed = sms.parse_llm_json_safely(raw)
        self.assertEqual(parsed["seeds"][0]["title"], "SCIA Code Audit")

        s1 = {
            "title": "LegalTrigger Enforcement Architecture",
            "description": "Deterministic legal workflow.",
            "status": "growing",
            "scia_maturity_stage": "UNFOLDING_MKH",
            "scia_4layer_profile": {
                "MI": {"status": "POPULATED_FROM_SEED", "entries": [{"statement": "Zero hallucinated citations", "turn_id": "t001", "verbatim_quote": "zero hallucinated citations allowed", "grounding_verified": True}]},
                "MKH": {"status": "POPULATED_FROM_SEED", "entries": [{"statement": "Run statute parser", "turn_id": "t002", "verbatim_quote": "run statute parser on notice", "grounding_verified": True}]},
                "MIKH": {"status": "DORMANT_NEEDS_WATERING", "entries": []},
                "MIE": {"status": "DORMANT_NEEDS_WATERING", "entries": []},
            },
            "next_watering_needed": ["MIE: Define concrete executable deliverables, postconditions, and rollback criteria."],
            "drift_correction_log": [],
            "grounding_stats": {"total_layer_entries": 2, "verified_grounded_entries": 2, "rejected_entries": 0},
        }
        s2 = {
            "title": "LegalTrigger Enforcement Architecture",
            "description": "Deterministic legal workflow.",
            "status": "growing",
            "scia_maturity_stage": "INTERLOCKED_MIKH",
            "scia_4layer_profile": {
                "MI": {"status": "POPULATED_FROM_SEED", "entries": [{"statement": "Dup quote ignored", "turn_id": "t001", "verbatim_quote": "zero hallucinated citations allowed", "grounding_verified": True}]},
                "MKH": {"status": "DORMANT_NEEDS_WATERING", "entries": []},
                "MIKH": {"status": "POPULATED_FROM_SEED", "entries": [{"statement": "Block dispatch if citation fails", "turn_id": "t006", "verbatim_quote": "block dispatch whenever citation verification fails", "grounding_verified": True}]},
                "MIE": {"status": "POPULATED_FROM_SEED", "entries": [{"statement": "Generate signed PDF dispute packet", "turn_id": "t008", "verbatim_quote": "generate signed pdf dispute packet deliverable", "grounding_verified": True}]},
            },
            "next_watering_needed": ["Add automated FCRA deadline tracker"],
            "drift_correction_log": [],
            "grounding_stats": {"total_layer_entries": 3, "verified_grounded_entries": 3, "rejected_entries": 0},
        }
        merged = sms.merge_4layer_seeds([s1, s2])
        self.assertEqual(len(merged), 1)
        m = merged[0]
        self.assertEqual(len(m["scia_4layer_profile"]["MI"]["entries"]), 1)
        self.assertEqual(len(m["scia_4layer_profile"]["MIKH"]["entries"]), 1)
        self.assertEqual(len(m["scia_4layer_profile"]["MIE"]["entries"]), 1)
        self.assertEqual(m["scia_maturity_stage"], "EXECUTABLE_MIE_CANDIDATE")

        # Markdown bold formatting (**...**) in source turn should not reject an exact word-for-word quote
        v_seeds, v_stats = sms.verify_and_normalize_4layer_seeds(
            {
                "seeds": [
                    {
                        "title": "Formatting Guard Test",
                        "description": "Ensure bold stars do not break verbatim matching.",
                        "MI": [{"statement": "Violation is asset", "turn_id": "t001", "verbatim_quote": "The violation is the asset in consumer disputes."}],
                    }
                ]
            },
            [{"turn_id": "t001", "speaker": "assistant", "text": "Core rule: **The violation is the asset** in consumer disputes."}],
            [],
        )
        self.assertEqual(len(v_seeds[0]["scia_4layer_profile"]["MI"]["entries"]), 1)
        self.assertEqual(v_stats["verified_grounded_entries"], 1)


if __name__ == "__main__":
    unittest.main()
