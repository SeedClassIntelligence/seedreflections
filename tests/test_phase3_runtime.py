"""Phase 3 E2E tests: persistent Work Studio diffs/409/decisions, OpenCode/Goose adapters, and full companion+MCP flow."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

import agent_tokens
import archive_store
import companion_jobs
import companion_pairing
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall
from scia_runtime import (
    CompanionWorker,
    GooseAdapter,
    OpenCodeAdapter,
    PermissionPrompt,
    TaskRequest,
    TaskResult,
    pair_device,
    sanitized_subprocess_env,
)
from support import remove_temp


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur = "message"
    for line in raw_text.splitlines():
        if line.startswith("event:"):
            cur = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((cur, json.loads(line.split(":", 1)[1].strip())))
            cur = "message"
    return events


class WorkStudioPersistenceAndProposalsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patches = [
            patch.object(archive_store, "DB_PATH", self.root / "legacy_archive.db"),
            patch.object(companion_jobs, "DB_PATH", self.root / "companion_jobs.db"),
            patch.object(companion_pairing, "DB_PATH", self.root / "companion_pairing.db"),
            patch.object(agent_tokens, "DB_PATH", self.root / "agent_tokens.db"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        remove_temp(self.temp)

    def test_persistent_session_diff_proposals_409_conflict_and_decision_accept(self):
        step = {"n": 0}
        target_artifact_id = {"id": ""}

        def scripted_transport(route, messages, tools):
            step["n"] += 1
            if step["n"] == 1:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(id="t1", name="read_saved_artifact", arguments={"artifact_id": target_artifact_id["id"]}),
                )
                yield GatewayEvent(kind="done", prompt_tokens=30, completion_tokens=10)
            elif step["n"] == 2:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="t2",
                        name="propose_revision",
                        arguments={
                            "artifact_id": target_artifact_id["id"],
                            "content_md": "# Launch Plan\n- Ship unified store\n- Ship OpenCode companion\n",
                            "summary": "Add OpenCode companion bullet",
                        },
                    ),
                )
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="t3",
                        name="propose_decision",
                        arguments={
                            "statement": "Use MIT/Apache-2.0 embedded runtimes instead of hand-rolling execution loops",
                            "rationale": "Preserves commercial white-label freedom and accelerates delivery.",
                        },
                    ),
                )
                yield GatewayEvent(kind="done", prompt_tokens=60, completion_tokens=40)
            else:
                yield GatewayEvent(kind="delta", text="Filed revision and decision proposals for your review.")
                yield GatewayEvent(kind="done", prompt_tokens=40, completion_tokens=15)

        gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: False, transport_fn=scripted_transport)
        app = create_app(mode="local", data_dir=self.root / "data", gateway=gw)
        with TestClient(app) as client:
            created_art = client.post(
                "/api/v2/artifacts",
                json={"kind": "plan", "title": "Launch Plan", "content_md": "# Launch Plan\n- Ship unified store\n"},
            ).json()["artifact"]
            target_artifact_id["id"] = created_art["id"]

            stream_resp = client.post(
                "/api/v2/work/stream",
                json={
                    "prompt": "Update the launch plan and record our runtime decision.",
                    "provider": "ollama",
                    "model": "qwen2.5:7b",
                    "tool_mode": "draft_and_propose",
                },
            )
            self.assertEqual(stream_resp.status_code, 200)
            events = _parse_sse(stream_resp.text)
            done = [p for k, p in events if k == "done"][0]
            session_id = done["session_id"]
            self.assertEqual(len(done["proposals"]), 2)

            # Session survives reload with turns and unified line diff
            reloaded = client.get(f"/api/v2/work/sessions/{session_id}").json()
            self.assertEqual(len(reloaded["turns"]), 2)
            rev_prop = next(p for p in reloaded["proposals"] if p["kind"] == "artifact_revision")
            dec_prop = next(p for p in reloaded["proposals"] if p["kind"] == "decision")
            self.assertIn("+ - Ship OpenCode companion".replace("+ ", "+"), rev_prop["payload"]["unified_diff"])

            # Artifact is untouched before human accepts
            still_v1 = client.get(f"/api/v2/artifacts/{created_art['id']}").json()["artifact"]
            self.assertEqual(still_v1["current_version"], 1)

            # User edits the artifact directly -> stale revision proposal MUST fail with 409 Conflict
            edited = client.put(
                f"/api/v2/artifacts/{created_art['id']}",
                json={"title": "Launch Plan", "content_md": "# Launch Plan\n- Manual user edit\n"},
            )
            self.assertEqual(edited.status_code, 200)
            stale = client.post(f"/api/v2/work/proposals/{rev_prop['id']}/resolve", json={"action": "accept"})
            self.assertEqual(stale.status_code, 409)
            # User edit preserved untouched
            self.assertIn("Manual user edit", client.get(f"/api/v2/artifacts/{created_art['id']}").json()["artifact"]["content_md"])

            # Accepting decision proposal records a canonical decision
            dec_res = client.post(f"/api/v2/work/proposals/{dec_prop['id']}/resolve", json={"action": "accept"})
            self.assertEqual(dec_res.status_code, 200)
            self.assertEqual(dec_res.json()["decision"]["origin"], "assistant_proposed")
            decisions = client.get("/api/v2/decisions").json()["decisions"]
            self.assertEqual(len(decisions), 1)
            self.assertIn("MIT/Apache-2.0", decisions[0]["statement"])


class CompanionEndToEndJourneyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patches = [
            patch.object(archive_store, "DB_PATH", self.root / "legacy_archive.db"),
            patch.object(companion_jobs, "DB_PATH", self.root / "companion_jobs.db"),
            patch.object(companion_pairing, "DB_PATH", self.root / "companion_pairing.db"),
            patch.object(agent_tokens, "DB_PATH", self.root / "agent_tokens.db"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        remove_temp(self.temp)

    def test_full_companion_allow_deny_and_fabricated_quote_journeys(self):
        app = create_app(mode="local", data_dir=self.root / "data", companion_enabled=True)
        with TestClient(app) as client:
            imp = app.state.runtime.repo.import_conversations(
                "local",
                [
                    {"title": "Backup Rehearsal", "platform": "claude", "messages": [
                        {"role": "user", "content": "We decided to run a full restore drill before every production launch."}
                    ]},
                    {"title": "Unrelated Private Thread", "platform": "chatgpt", "messages": [
                        {"role": "user", "content": "Private personal notes not selected for this job."}
                    ]},
                ],
            )
            selected_conv, foreign_conv = imp["conversation_ids"]

            # 1. Pair device
            pair_req = client.post("/api/v2/companion/pair/request").json()
            paired = pair_device("http://testserver", pair_req["code"], "Founder Laptop", client=client)
            device_id, device_token = paired["device_id"], paired["token"]

            # Adapter that proves every MCP boundary over real FastAPI /mcp routes
            captured = {"grant_token": "", "pre_allow_status": 0, "foreign_status": 0, "tools_seen": []}

            class VerifyingAdapter:
                runner_id = "opencode"
                license = "MIT"

                def __init__(self, fabricate_quote: bool = False):
                    self.fabricate_quote = fabricate_quote

                def prepare_workspace(self, task, work_dir):
                    return {}

                def build_command(self, task, work_dir):
                    return []

                def execute(self, task: TaskRequest, work_dir: Path, *, on_permission, on_event=None) -> TaskResult:
                    captured["grant_token"] = task.mcp_bearer_token
                    hdrs = {"Authorization": f"Bearer {task.mcp_bearer_token}"}

                    # Attempt MCP read BEFORE human approval -> MUST be blocked (403)
                    pre = client.post("/mcp", headers=hdrs, json={
                        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "read_conversation", "arguments": {"conversation_id": task.conversation_id}},
                    })
                    captured["pre_allow_status"] = pre.status_code

                    # Request exact human permission card
                    approved = on_permission(PermissionPrompt(
                        request_id="req-read-1",
                        tool="read_conversation",
                        target=task.conversation_id,
                        summary="Read selected conversation Backup Rehearsal",
                    ))
                    if not approved:
                        raise PermissionError("Denied by human")

                    # Companion grant tools/list exposes ONLY read_conversation
                    tlist = client.post("/mcp", headers=hdrs, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                    captured["tools_seen"] = [t["name"] for t in tlist.json()["result"]["tools"]]

                    # Foreign conversation read -> MUST be blocked (403)
                    foreign = client.post("/mcp", headers=hdrs, json={
                        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "read_conversation", "arguments": {"conversation_id": foreign_conv}},
                    })
                    captured["foreign_status"] = foreign.status_code

                    # Selected conversation read -> succeeds and server records ordinal 0
                    ok_read = client.post("/mcp", headers=hdrs, json={
                        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                        "params": {"name": "read_conversation", "arguments": {"conversation_id": task.conversation_id}},
                    })
                    self.assert_ok(ok_read.status_code == 200)
                    quote = "completely fabricated sentence never in source" if self.fabricate_quote else "full restore drill before every production launch"
                    return TaskResult(
                        draft_text=f"# Restore Plan\nGrounded in: \"{quote}\".",
                        source_message=0,
                        quote=quote,
                    )

                @staticmethod
                def assert_ok(cond: bool):
                    if not cond:
                        raise RuntimeError("Expected 200 on authorized MCP read")

            # ---- Journey A: ALLOW -> verified quote -> grant revoked -> save draft ----
            job_a = client.post("/api/v2/companion/jobs", json={
                "device_id": device_id,
                "conversation_id": selected_conv,
                "prompt": "Draft a restore checklist",
                "runner": "opencode",
                "capability_scope": "archive_read_draft",
            }).json()["job"]

            def approve_card(waiting_job):
                resp = client.post(
                    f"/api/v2/companion/jobs/{waiting_job['id']}/permission",
                    json={"request_id": "req-read-1", "behavior": "allow", "expected_generation": waiting_job["generation"]},
                )
                self.assertEqual(resp.status_code, 200)

            worker_allow = CompanionWorker(
                "http://testserver", device_token,
                adapters={"opencode": VerifyingAdapter(fabricate_quote=False)},
                client=client, poll_interval=0.01,
            )
            outcome = worker_allow.poll_once(on_waiting_permission=approve_card)
            self.assertEqual(outcome["status"], "completed")
            self.assertEqual(captured["pre_allow_status"], 403)
            self.assertEqual(captured["foreign_status"], 403)
            self.assertEqual(captured["tools_seen"], ["read_conversation"])

            # Grant was automatically revoked upon completion -> subsequent /mcp returns 401
            after_done = client.post("/mcp", headers={"Authorization": f"Bearer {captured['grant_token']}"}, json={"jsonrpc": "2.0", "id": 9, "method": "ping"})
            self.assertEqual(after_done.status_code, 401)

            # Save reviewed draft artifact linked to source conversation + message 0
            saved = client.post(f"/api/v2/companion/jobs/{job_a['id']}/save-draft")
            self.assertEqual(saved.status_code, 201)
            self.assertEqual(saved.json()["artifact"]["evidence_manifest"][0]["conversation_id"], selected_conv)
            self.assertEqual(saved.json()["artifact"]["evidence_manifest"][0]["messages"], [0])

            # ---- Journey B: DENY -> job cancelled, grant revoked, zero reads ----
            job_b = client.post("/api/v2/companion/jobs", json={
                "device_id": device_id,
                "conversation_id": selected_conv,
                "prompt": "Draft another plan",
                "runner": "opencode",
            }).json()["job"]

            def deny_card(waiting_job):
                resp = client.post(
                    f"/api/v2/companion/jobs/{waiting_job['id']}/permission",
                    json={"request_id": "req-read-1", "behavior": "deny", "expected_generation": waiting_job["generation"]},
                )
                self.assertEqual(resp.status_code, 200)

            outcome_deny = worker_allow.poll_once(on_waiting_permission=deny_card)
            self.assertEqual(outcome_deny["status"], "denied")
            self.assertEqual(client.get(f"/api/v2/companion/jobs/{job_b['id']}").json()["job"]["state"], "cancelled")
            self.assertEqual(
                client.post("/mcp", headers={"Authorization": f"Bearer {captured['grant_token']}"}, json={"jsonrpc": "2.0", "id": 10, "method": "ping"}).status_code,
                401,
            )

            # ---- Journey C: FABRICATED QUOTE -> rejected 400, job failed, grant revoked ----
            job_c = client.post("/api/v2/companion/jobs", json={
                "device_id": device_id,
                "conversation_id": selected_conv,
                "prompt": "Try hallucinated quote",
                "runner": "opencode",
            }).json()["job"]
            worker_bad = CompanionWorker(
                "http://testserver", device_token,
                adapters={"opencode": VerifyingAdapter(fabricate_quote=True)},
                client=client, poll_interval=0.01,
            )
            outcome_bad = worker_bad.poll_once(on_waiting_permission=approve_card)
            self.assertEqual(outcome_bad["status"], "rejected")
            self.assertEqual(outcome_bad["code"], 400)
            self.assertEqual(client.get(f"/api/v2/companion/jobs/{job_c['id']}").json()["job"]["state"], "failed")


class OpenCodeAndGooseAdapterTests(unittest.TestCase):
    def test_opencode_and_goose_enforce_scopes_and_strip_host_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "project"
            proj.mkdir()

            oc = OpenCodeAdapter()
            task_ro = TaskRequest(
                job_id="j1", workspace_id="local", conversation_id="c1", prompt="Analyze",
                runner="opencode", capability_scope="archive_read_draft",
                mcp_url="http://127.0.0.1:8476/mcp", mcp_bearer_token="srm_test",
            )
            prep_ro = oc.prepare_workspace(task_ro, root / "oc_ro")
            perms_ro = prep_ro["config"]["permission"]
            self.assertEqual(perms_ro["*"], "deny")
            self.assertEqual(perms_ro["bash"], "deny")
            self.assertEqual(perms_ro["edit"], "deny")
            self.assertEqual(perms_ro["external_directory"], "deny")
            self.assertEqual(perms_ro["webfetch"], "deny")
            self.assertEqual(perms_ro["seedreflections_*"], "allow")
            self.assertNotIn("write", perms_ro)
            self.assertIn("seedreflections", prep_ro["config"]["mcp"])

            task_sb_ok = TaskRequest(
                job_id="j2ok", workspace_id="local", conversation_id="c1", prompt="Code",
                runner="opencode", capability_scope="project_sandbox",
                mcp_url="http://127.0.0.1:8476/mcp", mcp_bearer_token="srm_test",
                project_dir=proj, profile_id="sandbox_builder",
            )
            prep_sb = oc.prepare_workspace(task_sb_ok, root / "oc_sb_ok")
            perms_sb = prep_sb["config"]["permission"]
            self.assertEqual(perms_sb["edit"], "ask")
            self.assertEqual(perms_sb["read"]["*.env"], "deny")
            self.assertEqual(perms_sb["bash"]["rm -rf*"], "deny")
            self.assertEqual(perms_sb["external_directory"], "deny")

            # project_sandbox without project_dir fails closed
            task_sb_missing = TaskRequest(
                job_id="j2", workspace_id="local", conversation_id="c1", prompt="Code",
                runner="opencode", capability_scope="project_sandbox",
                mcp_url="http://127.0.0.1:8476/mcp", mcp_bearer_token="srm_test",
            )
            with self.assertRaises(ValueError):
                oc.prepare_workspace(task_sb_missing, root / "oc_sb_bad")

            # Goose omits developer extension in archive_read_draft, includes bounded root in project_sandbox
            goose = GooseAdapter()
            g_ro = goose.prepare_workspace(
                TaskRequest(
                    job_id="j3", workspace_id="local", conversation_id="c1", prompt="Summarize",
                    runner="goose", capability_scope="archive_read_draft",
                    mcp_url="http://127.0.0.1:8476/mcp", mcp_bearer_token="srm_test",
                ),
                root / "g_ro",
            )
            self.assertNotIn("developer", g_ro["profile"]["extensions"])

            g_sb = goose.prepare_workspace(
                TaskRequest(
                    job_id="j4", workspace_id="local", conversation_id="c1", prompt="Refactor",
                    runner="goose", capability_scope="project_sandbox",
                    mcp_url="http://127.0.0.1:8476/mcp", mcp_bearer_token="srm_test", project_dir=proj,
                ),
                root / "g_sb",
            )
            self.assertEqual(g_sb["profile"]["extensions"]["developer"]["allowed_root"], str(proj.resolve()))

            # Host credentials are always stripped from runner subprocess env
            with patch.dict(os.environ, {
                "OPENAI_API_KEY": "sk-secret",
                "ANTHROPIC_API_KEY": "ant-secret",
                "GEMINI_API_KEY": "gem-secret",
                "STRIPE_SECRET_KEY": "sk_live_secret",
                "ADMIN_PASSWORD": "super-secret-password",
            }):
                env = sanitized_subprocess_env({"OPENCODE_CONFIG": "ok"})
                for leaked in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "STRIPE_SECRET_KEY", "ADMIN_PASSWORD"):
                    self.assertNotIn(leaked, env)
                self.assertEqual(env["OPENCODE_CONFIG"], "ok")


if __name__ == "__main__":
    unittest.main()
