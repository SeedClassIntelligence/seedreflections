"""End-to-end tests for Milestone 1: SeedCoder Local Repo Coding Companion.

Covers:
  1. Strict repo sandbox path containment & secret-file / destructive-command blocking.
  2. 1-click standalone SeedCoder installer ZIP packaging (/api/v2/companion/download).
  3. Full SeedCoder project_sandbox job lifecycle through /device/jobs/{id}/llm proxy:
     read_file -> Permission Card pause -> Allow edit_file -> Permission Card pause ->
     Allow run_command -> unified diff + changed_files + save-draft artifact.
  4. Permission Card Deny leaves files on disk 100% untouched and cancels the job.
  5. Hosted tenant isolation across accounts (401/404).
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

import agent_tokens
import archive_store
import auth_store
import companion_jobs
import companion_pairing
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ToolCall
from scia_runtime.seed_coder import SeedCoderAdapter, _check_safe_command, safe_repo_path
from scia_runtime.worker_cli import CompanionWorker, pair_device
from support import remove_temp


class SeedCoderSandboxUnitTests(unittest.TestCase):
    def test_safe_repo_path_blocks_traversal_and_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            root.mkdir()
            (root / "src").mkdir()
            (root / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")

            resolved, norm = safe_repo_path(root, "src/main.py")
            self.assertEqual(norm, "src/main.py")
            self.assertEqual(resolved, (root / "src" / "main.py").resolve())

            for bad in ("../outside.txt", "/etc/passwd", ".env", ".env.production", "certs/server.key", "keys/id_rsa", ".git/config", "credentials.json"):
                with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad}"):
                    safe_repo_path(root, bad)

    def test_dangerous_commands_blocked(self) -> None:
        self.assertEqual(_check_safe_command("pytest -q"), "pytest -q")
        for bad in ("rm -rf /", "rm -rf ~", "shutdown -h now", "del /s /q C:\\Windows"):
            with self.assertRaises(ValueError, msg=f"Expected block for {bad}"):
                _check_safe_command(bad)

    def test_openrouter_provider_request_accepts_normalized_seed_coder_tools_and_tool_turns(self) -> None:
        from scia_api.model_gateway_v2 import ModelRoute, build_provider_request
        from scia_runtime.seed_coder import SEED_CODER_TOOLS

        flat_tools = [
            {
                "name": t["function"]["name"],
                "description": t["function"]["description"],
                "inputSchema": t["function"]["parameters"],
            }
            for t in SEED_CODER_TOOLS
        ]
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "fix calc.py"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"calc.py"}'}}],
            },
            {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": '{"ok":true}'},
        ]
        route = ModelRoute(provider="openrouter", model="z-ai/glm-5.3", api_url="https://openrouter.ai/api/v1", api_key="sk-or-test")
        url, headers, payload = build_provider_request(route, msgs, flat_tools, stream=True)
        self.assertTrue(url.endswith("/chat/completions"))
        self.assertEqual(len(payload["tools"]), len(SEED_CODER_TOOLS))
        self.assertEqual(payload["messages"][2]["tool_calls"][0]["id"], "c1")
        self.assertEqual(payload["messages"][3]["tool_call_id"], "c1")


class SeedCoderEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo_dir = self.root / "demo_repo"
        self.repo_dir.mkdir()
        (self.repo_dir / "app.py").write_text('def greet() -> str:\n    return "hello"\n', encoding="utf-8")
        self.patches = [
            patch.object(archive_store, "DB_PATH", self.root / "legacy_archive.db"),
            patch.object(auth_store, "DB_PATH", self.root / "legacy_archive.db"),
            patch.object(companion_jobs, "DB_PATH", self.root / "companion_jobs.db"),
            patch.object(companion_pairing, "DB_PATH", self.root / "companion_pairing.db"),
            patch.object(agent_tokens, "DB_PATH", self.root / "agent_tokens.db"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        remove_temp(self.temp)

    def test_download_standalone_zip_contains_worker_and_bootstrap(self) -> None:
        app = create_app(mode="local", data_dir=self.root / "data", companion_enabled=True)
        with TestClient(app) as client:
            pair_req = client.post("/api/v2/companion/pair/request").json()
            code = pair_req["code"]
            dl = client.get(
                f"/api/v2/companion/download?code={code}&workspace_path={self.repo_dir}"
            )
            self.assertEqual(dl.status_code, 200)
            self.assertEqual(dl.headers["content-type"], "application/zip")
            with zipfile.ZipFile(io.BytesIO(dl.content), "r") as zf:
                names = set(zf.namelist())
                self.assertIn("SeedCoder/seed_coder_worker.py", names)
                self.assertIn("SeedCoder/Run-Companion.cmd", names)
                self.assertIn("SeedCoder/run-companion.sh", names)
                self.assertIn("SeedCoder/README.txt", names)
                self.assertIn("SeedCoder/pair_bootstrap.json", names)
                boot = json.loads(zf.read("SeedCoder/pair_bootstrap.json").decode("utf-8"))
                self.assertEqual(boot["code"], code)
                self.assertEqual(boot["workspace_path"], str(self.repo_dir))
                worker_src = zf.read("SeedCoder/seed_coder_worker.py").decode("utf-8")
                compile(worker_src, "seed_coder_worker.py", "exec")

            # Verify 1-click Private Local Launcher ZIP endpoint as well
            local_dl = client.get("/api/v2/local/download")
            self.assertEqual(local_dl.status_code, 200)
            self.assertEqual(local_dl.headers["content-type"], "application/zip")
            with zipfile.ZipFile(io.BytesIO(local_dl.content), "r") as zf:
                lnames = set(zf.namelist())
                self.assertIn("SeedReflections-Local/Start-Private-Local.cmd", lnames)
                self.assertIn("SeedReflections-Local/start-private-local.sh", lnames)
                self.assertIn("SeedReflections-Local/README-Private-Local.txt", lnames)
                cmd_body = zf.read("SeedReflections-Local/Start-Private-Local.cmd").decode("utf-8")
                self.assertIn("SEED_REFLECTIONS_MODE=local", cmd_body)
                self.assertIn("127.0.0.1", cmd_body)

    def test_seed_coder_e2e_allow_edit_and_command_via_llm_proxy(self) -> None:
        turn = {"n": 0}

        def scripted_llm(route, messages, tools):
            turn["n"] += 1
            if turn["n"] == 1:
                yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="c1", name="list_files", arguments={"path": "."}))
                yield GatewayEvent(kind="tool_call", tool_call=ToolCall(id="c2", name="read_file", arguments={"path": "app.py"}))
                yield GatewayEvent(kind="done", prompt_tokens=100, completion_tokens=30, model="z-ai/glm-5.3")
            elif turn["n"] == 2:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="c3",
                        name="edit_file",
                        arguments={
                            "path": "app.py",
                            "old_text": 'return "hello"',
                            "new_text": 'return "hello seed"',
                            "summary": "Update greeting in app.py",
                        },
                    ),
                )
                yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=40, model="z-ai/glm-5.3")
            elif turn["n"] == 3:
                yield GatewayEvent(
                    kind="tool_call",
                    tool_call=ToolCall(
                        id="c4",
                        name="run_command",
                        arguments={
                            "command": f'"{sys.executable}" -c "import app; assert app.greet() == \'hello seed\'; print(\'VERIFIED\')"',
                            "summary": "Verify greet() returns 'hello seed'",
                        },
                    ),
                )
                yield GatewayEvent(kind="done", prompt_tokens=140, completion_tokens=35, model="z-ai/glm-5.3")
            else:
                yield GatewayEvent(kind="delta", text="Updated `app.py` so `greet()` returns `'hello seed'` and verified via Python.")
                yield GatewayEvent(kind="done", prompt_tokens=160, completion_tokens=25, model="z-ai/glm-5.3")

        gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: False, transport_fn=scripted_llm)
        app = create_app(mode="local", data_dir=self.root / "data", gateway=gw, companion_enabled=True)

        with TestClient(app) as client:
            # Verify /api/v2/runners advertises seed_coder with project_sandbox
            runners = {r["id"]: r for r in client.get("/api/v2/runners").json()["runners"]}
            self.assertIn("seed_coder", runners)
            self.assertIn("project_sandbox", runners["seed_coder"]["allowed_scopes"])

            pair_req = client.post("/api/v2/companion/pair/request").json()
            paired = pair_device("http://testserver", pair_req["code"], "Founder-PC", client=client)

            # Create project_sandbox job with NO conversation_id required!
            created = client.post(
                "/api/v2/companion/jobs",
                json={
                    "device_id": paired["device_id"],
                    "runner": "seed_coder",
                    "capability_scope": "project_sandbox",
                    "workspace_path": str(self.repo_dir),
                    "prompt": "Update greet() in app.py to return 'hello seed' and verify.",
                },
            )
            self.assertEqual(created.status_code, 201, created.text)
            job_id = created.json()["job"]["id"]

            # Route SeedCoder's _call_llm through TestClient's /api/v2/companion/device/jobs/{id}/llm!
            def proxy_via_testclient(messages, tools, task):
                r = client.post(
                    f"/api/v2/companion/device/jobs/{task.job_id}/llm",
                    headers={"Authorization": f"Bearer {paired['token']}"},
                    json={"messages": messages, "tools": tools, "model": "auto"},
                )
                self.assertEqual(r.status_code, 200, r.text)
                return r.json()

            seen_permissions: list[str] = []

            def approve_card(snapshot: dict) -> None:
                detail = client.get(f"/api/v2/companion/jobs/{job_id}").json()["job"]
                self.assertEqual(detail["state"], "needs_input")
                perm = detail["pending_permission"]
                self.assertIsNotNone(perm)
                seen_permissions.append(perm["tool"])
                resp = client.post(
                    f"/api/v2/companion/jobs/{job_id}/permission",
                    json={
                        "request_id": perm["request_id"],
                        "behavior": "allow",
                        "expected_generation": perm["generation"],
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)

            worker = CompanionWorker(
                "http://testserver",
                paired["token"],
                adapters={"seed_coder": SeedCoderAdapter(llm_caller=proxy_via_testclient)},
                client=client,
                project_dir=self.repo_dir,
                poll_interval=0.01,
            )
            outcome = worker.poll_once(on_waiting_permission=approve_card)
            self.assertEqual(outcome["status"], "completed", outcome)
            self.assertEqual(seen_permissions, ["edit_file", "run_command"])

            # Verify actual file on disk was edited!
            self.assertIn('return "hello seed"', (self.repo_dir / "app.py").read_text(encoding="utf-8"))

            # Verify completed job payload includes diff, changed_files, command_results, and progress steps
            final = client.get(f"/api/v2/companion/jobs/{job_id}").json()["job"]
            self.assertEqual(final["state"], "completed")
            self.assertEqual(final["changed_files"], ["app.py"])
            self.assertIn('-    return "hello"', final["diff_text"])
            self.assertIn('+    return "hello seed"', final["diff_text"])
            self.assertEqual(len(final["command_results"]), 1)
            self.assertEqual(final["command_results"][0]["exit_code"], 0)
            self.assertIn("VERIFIED", final["command_results"][0]["stdout"])
            self.assertGreaterEqual(len(final["recent_steps"]), 3)

            # Save report to Library artifacts
            saved = client.post(f"/api/v2/companion/jobs/{job_id}/save-draft")
            self.assertEqual(saved.status_code, 201, saved.text)
            self.assertIn("app.py", saved.json()["artifact"]["content_md"])

    def test_seed_coder_permission_deny_leaves_file_untouched(self) -> None:
        def scripted_llm(route, messages, tools):
            yield GatewayEvent(
                kind="tool_call",
                tool_call=ToolCall(
                    id="c1",
                    name="edit_file",
                    arguments={
                        "path": "app.py",
                        "old_text": 'return "hello"',
                        "new_text": 'return "hacked"',
                        "summary": "Unwanted edit",
                    },
                ),
            )
            yield GatewayEvent(kind="done", prompt_tokens=50, completion_tokens=20)

        gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: False, transport_fn=scripted_llm)
        app = create_app(mode="local", data_dir=self.root / "data", gateway=gw, companion_enabled=True)

        with TestClient(app) as client:
            pair_req = client.post("/api/v2/companion/pair/request").json()
            paired = pair_device("http://testserver", pair_req["code"], "Founder-PC", client=client)
            job_id = client.post(
                "/api/v2/companion/jobs",
                json={
                    "device_id": paired["device_id"],
                    "runner": "seed_coder",
                    "capability_scope": "project_sandbox",
                    "workspace_path": str(self.repo_dir),
                    "prompt": "Try editing app.py",
                },
            ).json()["job"]["id"]

            def proxy_via_testclient(messages, tools, task):
                r = client.post(
                    f"/api/v2/companion/device/jobs/{task.job_id}/llm",
                    headers={"Authorization": f"Bearer {paired['token']}"},
                    json={"messages": messages, "tools": tools},
                )
                return r.json()

            def deny_card(snapshot: dict) -> None:
                detail = client.get(f"/api/v2/companion/jobs/{job_id}").json()["job"]
                perm = detail["pending_permission"]
                resp = client.post(
                    f"/api/v2/companion/jobs/{job_id}/permission",
                    json={"permission_id": perm["id"], "decision": "deny"},
                )
                self.assertEqual(resp.status_code, 200, resp.text)

            worker = CompanionWorker(
                "http://testserver",
                paired["token"],
                adapters={"seed_coder": SeedCoderAdapter(llm_caller=proxy_via_testclient)},
                client=client,
                project_dir=self.repo_dir,
                poll_interval=0.01,
            )
            outcome = worker.poll_once(on_waiting_permission=deny_card)
            self.assertEqual(outcome["status"], "denied")
            self.assertIn('return "hello"', (self.repo_dir / "app.py").read_text(encoding="utf-8"))
            self.assertNotIn("hacked", (self.repo_dir / "app.py").read_text(encoding="utf-8"))
            self.assertEqual(client.get(f"/api/v2/companion/jobs/{job_id}").json()["job"]["state"], "cancelled")

    def test_hosted_tenant_isolation_for_seed_coder_jobs_and_llm_proxy(self) -> None:
        app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.test",
            data_dir=self.root / "hosted_data",
            companion_enabled=True,
        )
        with TestClient(app) as client:
            alice = client.post(
                "/api/v2/auth/signup",
                json={"name": "Alice", "email": "alice-sc@example.com", "password": "alice-password-123"},
            ).json()["access_token"]
            bob = client.post(
                "/api/v2/auth/signup",
                json={"name": "Bob", "email": "bob-sc@example.com", "password": "bob-password-123"},
            ).json()["access_token"]
            ah = {"Authorization": f"Bearer {alice}"}
            bh = {"Authorization": f"Bearer {bob}"}

            pair_a = client.post("/api/v2/companion/pair/request", headers=ah).json()
            dev_a = client.post("/api/v2/companion/pair/claim", json={"code": pair_a["code"], "name": "Alice-PC"}).json()
            pair_b = client.post("/api/v2/companion/pair/request", headers=bh).json()
            dev_b = client.post("/api/v2/companion/pair/claim", json={"code": pair_b["code"], "name": "Bob-PC"}).json()

            # Bob cannot queue jobs on Alice's device
            self.assertEqual(
                client.post(
                    "/api/v2/companion/jobs",
                    headers=bh,
                    json={"device_id": dev_a["device_id"], "runner": "seed_coder", "capability_scope": "project_sandbox", "prompt": "peek"},
                ).status_code,
                404,
            )
            # Alice creates a job, Bob cannot see it, and Bob's device token cannot hit Alice's LLM proxy
            job_a = client.post(
                "/api/v2/companion/jobs",
                headers=ah,
                json={"device_id": dev_a["device_id"], "runner": "seed_coder", "capability_scope": "project_sandbox", "prompt": "inspect"},
            ).json()["job"]
            self.assertEqual(client.get(f"/api/v2/companion/jobs/{job_a['id']}", headers=bh).status_code, 404)
            self.assertEqual(
                client.post(
                    f"/api/v2/companion/device/jobs/{job_a['id']}/llm",
                    headers={"Authorization": f"Bearer {dev_b['token']}"},
                    json={"messages": [{"role": "user", "content": "hi"}]},
                ).status_code,
                404,
            )


if __name__ == "__main__":
    unittest.main()
