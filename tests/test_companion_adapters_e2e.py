"""Real-subprocess E2E verification for OpenCode & Goose adapters, Agent Profiles, and CLI worker handoff."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CLI_ROOT = ROOT / "cli"
if str(CLI_ROOT) not in sys.path:
    sys.path.insert(0, str(CLI_ROOT))

import agent_tokens
import archive_store
import companion_jobs
import companion_pairing
from scia_api.app import create_app
from scia_runtime.profiles import extract_verified_result, list_profiles


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_runner_shim(directory: Path, name: str, mode: str, *, version: str = "1.19.6") -> Path:
    """Create a real executable shim that supports --version, reads the generated config, calls /mcp, and emits output."""
    py_script = directory / f"{name}_shim.py"
    py_script.write_text(
        f"""
import json, os, re, sys, urllib.request

if "--version" in sys.argv[1:]:
    print({version!r})
    sys.exit(0)

mode = {mode!r}
assert "OPENAI_API_KEY" not in os.environ, "Host OPENAI_API_KEY leaked into runner subprocess!"
if mode == "opencode":
    cfg_path = os.environ["OPENCODE_CONFIG"]
    cfg = json.loads(open(cfg_path, encoding="utf-8").read())
    assert "write" not in cfg["permission"], "Invalid 'write' permission key found in opencode.json"
    assert cfg["permission"]["*"] == "deny"
    assert cfg["permission"]["external_directory"] == "deny"
    mcp_cfg = cfg["mcp"]["seedreflections"]
    mcp_url = mcp_cfg["url"]
    auth_hdr = mcp_cfg["headers"]["Authorization"]
else:
    prof_path = os.environ["GOOSE_PROFILE_PATH"]
    prof = json.loads(open(prof_path, encoding="utf-8").read())
    mcp_cfg = prof["extensions"]["seedreflections"]
    mcp_url = mcp_cfg["uri"]
    auth_hdr = mcp_cfg["headers"]["Authorization"]

# Extract conversation ID from the governed prompt passed on argv
prompt_text = " ".join(sys.argv[1:])
match = re.search(r"Authorized conversation ID:\\s*([A-Za-z0-9_-]+)", prompt_text)
conv_id = match.group(1) if match else ""
assert conv_id, f"Missing conversation ID in prompt: {{prompt_text[:200]}}"

req = urllib.request.Request(
    mcp_url,
    data=json.dumps({{
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {{"name": "read_conversation", "arguments": {{"conversation_id": conv_id}}}},
    }}).encode("utf-8"),
    headers={{"Authorization": auth_hdr, "Content-Type": "application/json"}},
    method="POST",
)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({{}}))
with opener.open(req, timeout=10) as resp:
    data = json.loads(resp.read().decode("utf-8"))
text_blob = data["result"]["content"][0]["text"]
quote = "Keep every runner grounded in verbatim source evidence"
assert quote in text_blob, f"Expected quote in MCP response: {{text_blob[:200]}}"
result_obj = {{
    "source_message": 0,
    "quote": quote,
    "draft_text": f"# Verified Draft\\nGrounded in source: \\"{{quote}}\\"."
}}
if mode == "opencode":
    # Authentic OpenCode `--format json` NDJSON event stream
    print(json.dumps({{"type": "step_start", "part": {{"type": "step-start"}}}}))
    print(json.dumps({{"type": "text", "part": {{"type": "text", "text": json.dumps(result_obj)}}}}))
    print(json.dumps({{"type": "step_finish", "part": {{"type": "step-finish"}}}}))
else:
    print("```json\\n" + json.dumps(result_obj, indent=2) + "\\n```")
""".strip(),
        encoding="utf-8",
    )
    if os.name == "nt":
        wrapper = directory / f"{name}.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{py_script}" %*\r\n', encoding="utf-8")
        return wrapper
    wrapper = directory / name
    wrapper.write_text(f'#!/usr/bin/env sh\nexec "{sys.executable}" "{py_script}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper


class CompanionRealSubprocessE2ETests(unittest.TestCase):
    def test_extract_verified_result_rejects_missing_quote_and_parses_opencode_ndjson(self) -> None:
        with self.assertRaises(RuntimeError):
            extract_verified_result("Plain prose without any citation.", runner_version="opencode")
        ndjson = "\n".join(
            [
                json.dumps({"type": "text", "part": {"text": '{"source_message": 1, "quote": "Exact verbatim evidence sentence", "draft_text": "Summary quoting Exact verbatim evidence sentence."}'}}),
            ]
        )
        parsed = extract_verified_result(ndjson, runner_version="opencode", is_opencode_json=True)
        self.assertEqual(parsed.source_message, 1)
        self.assertEqual(parsed.quote, "Exact verbatim evidence sentence")
        self.assertIn(parsed.quote, parsed.draft_text)

    def test_cli_companion_worker_end_to_end_for_opencode_and_goose_over_real_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            port = _free_port()
            server_url = f"http://127.0.0.1:{port}"
            patches = [
                patch.object(archive_store, "DB_PATH", root / "legacy_archive.db"),
                patch.object(companion_jobs, "DB_PATH", root / "companion_jobs.db"),
                patch.object(companion_pairing, "DB_PATH", root / "companion_pairing.db"),
                patch.object(agent_tokens, "DB_PATH", root / "agent_tokens.db"),
            ]
            for p in patches:
                p.start()

            app = create_app(
                mode="local",
                data_dir=root / "data",
                companion_enabled=True,
                legacy_platform_enabled=False,
            )
            imp = app.state.runtime.repo.import_conversations(
                "local",
                [
                    {
                        "id": "conv-runtime-proof",
                        "title": "Runtime Governance Proof",
                        "platform": "claude",
                        "messages": [
                            {
                                "ordinal": 0,
                                "role": "user",
                                "content": "Keep every runner grounded in verbatim source evidence before storing drafts.",
                            }
                        ],
                    }
                ],
                filename="proof.json",
                platform="claude",
            )
            conv_id = imp["conversation_ids"][0]

            import asyncio

            config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", loop="asyncio")
            server = uvicorn.Server(config)
            server.install_signal_handlers = lambda: None
            srv_err: dict[str, str] = {"err": ""}

            def _run_srv() -> None:
                try:
                    asyncio.run(server.serve())
                except Exception as exc:
                    srv_err["err"] = repr(exc)

            thread = threading.Thread(target=_run_srv, daemon=True)
            thread.start()

            try:
                http = httpx.Client(trust_env=False, timeout=5.0)
                # Wait for real HTTP server to listen
                started = False
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    try:
                        if http.get(f"{server_url}/api/v2/health", timeout=1.0).status_code == 200:
                            started = True
                            break
                    except Exception:
                        time.sleep(0.1)
                self.assertTrue(started, f"Uvicorn test server did not start: {srv_err['err']}")

                # Verify truthful /api/v2/runners installation probe and agent profiles
                runners_data = http.get(f"{server_url}/api/v2/runners").json()
                by_id = {r["id"]: r for r in runners_data["runners"]}
                self.assertTrue(by_id["builtin"]["installed"])
                self.assertEqual(by_id["opencode"]["installed"], bool(shutil.which("opencode")))
                self.assertEqual(by_id["goose"]["installed"], bool(shutil.which("goose")))
                self.assertEqual({p["id"] for p in runners_data["profiles"]}, {p["id"] for p in list_profiles()})

                for runner_name in ("opencode", "goose"):
                    shim = _write_runner_shim(root, f"fake_{runner_name}", runner_name)
                    pair_code = http.post(f"{server_url}/api/v2/companion/pair/request").json()["code"]
                    state: dict = {"job_id": "", "error": ""}

                    def orchestrate_job() -> None:
                        try:
                            dev_id = ""
                            t_end = time.monotonic() + 15.0
                            while time.monotonic() < t_end and not dev_id:
                                devs = http.get(f"{server_url}/api/v2/companion/devices").json().get("devices") or []
                                for d in devs:
                                    if d.get("name") == f"E2E-{runner_name}":
                                        dev_id = d["id"]
                                        break
                                if not dev_id:
                                    time.sleep(0.15)
                            if not dev_id:
                                state["error"] = "Worker never paired device"
                                return
                            # Verify fail-closed validation on disabled project_sandbox and unknown profile_id
                            bad_scope = http.post(
                                f"{server_url}/api/v2/companion/jobs",
                                json={
                                    "device_id": dev_id,
                                    "conversation_id": conv_id,
                                    "prompt": "Blocked sandbox job",
                                    "runner": runner_name,
                                    "capability_scope": "project_sandbox",
                                    "profile_id": "archive_analyst",
                                },
                            )
                            if bad_scope.status_code != 400:
                                state["error"] = f"Expected 400 for project_sandbox, got {bad_scope.status_code}"
                                return
                            bad_prof = http.post(
                                f"{server_url}/api/v2/companion/jobs",
                                json={
                                    "device_id": dev_id,
                                    "conversation_id": conv_id,
                                    "prompt": "Blocked profile job",
                                    "runner": runner_name,
                                    "capability_scope": "archive_read_draft",
                                    "profile_id": "nonexistent_profile",
                                },
                            )
                            if bad_prof.status_code != 400:
                                state["error"] = f"Expected 400 for bad profile_id, got {bad_prof.status_code}"
                                return
                            created = http.post(
                                f"{server_url}/api/v2/companion/jobs",
                                json={
                                    "device_id": dev_id,
                                    "conversation_id": conv_id,
                                    "prompt": "Draft a concise summary with a verbatim quote.",
                                    "runner": runner_name,
                                    "capability_scope": "archive_read_draft",
                                    "profile_id": "seed_synthesizer",
                                },
                            ).json()["job"]
                            if created.get("profile_id") != "seed_synthesizer":
                                state["error"] = f"Expected persisted profile_id='seed_synthesizer', got {created.get('profile_id')}"
                                return
                            state["job_id"] = created["id"]
                            while time.monotonic() < t_end:
                                payload = http.get(f"{server_url}/api/v2/companion/jobs/{created['id']}").json()
                                snap = payload["job"]
                                if snap["state"] == "needs_input":
                                    evs = payload.get("events") or []
                                    req_ev = next((e for e in reversed(evs) if e.get("kind") == "permission_request"), None)
                                    req_id = req_ev["payload"]["request_id"] if req_ev else ""
                                    resp_p = http.post(
                                        f"{server_url}/api/v2/companion/jobs/{created['id']}/permission",
                                        json={
                                            "request_id": req_id,
                                            "behavior": "allow",
                                            "expected_generation": snap["generation"],
                                        },
                                    )
                                    if resp_p.status_code != 200:
                                        state["error"] = f"Permission approval failed ({resp_p.status_code}): {resp_p.text}"
                                    return
                                if snap["state"] in {"completed", "failed", "cancelled"}:
                                    return
                                time.sleep(0.15)
                        except Exception as exc:
                            state["error"] = str(exc)

                    env = os.environ.copy()
                    env["OPENAI_API_KEY"] = "sk-host-secret-must-be-stripped"
                    env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{CLI_ROOT}"

                    # Run real `seedreflections companion worker` CLI command (verifies Defect #1 fixed!)
                    worker_proc = subprocess.Popen(
                        [
                            sys.executable,
                            "-m",
                            "cli_anything.seedreflections.seedreflections_cli",
                            "--server",
                            server_url,
                            "--session-file",
                            str(root / f"sess_{runner_name}.json"),
                            "companion",
                            "worker",
                            "--runner",
                            runner_name,
                            "--pair-code",
                            pair_code,
                            "--name",
                            f"E2E-{runner_name}",
                            "--profile",
                            "archive_analyst",
                            "--binary",
                            str(shim),
                        ],
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                    try:
                        orch = threading.Thread(target=orchestrate_job, daemon=True)
                        orch.start()
                        orch.join(timeout=20.0)
                        self.assertEqual(state["error"], "", state["error"])
                        self.assertTrue(state["job_id"], "Expected companion job to be created")

                        final_job = None
                        wait_until = time.monotonic() + 20.0
                        while time.monotonic() < wait_until:
                            final_job = http.get(f"{server_url}/api/v2/companion/jobs/{state['job_id']}").json()["job"]
                            if final_job["state"] in {"completed", "failed"}:
                                break
                            time.sleep(0.2)
                        self.assertIsNotNone(final_job)
                        self.assertEqual(
                            final_job["state"],
                            "completed",
                            f"{runner_name} job failed: {final_job}",
                        )
                        self.assertIn("Keep every runner grounded in verbatim source evidence", final_job["draft_text"])
                        saved_resp = http.post(f"{server_url}/api/v2/companion/jobs/{state['job_id']}/save-draft")
                        self.assertEqual(saved_resp.status_code, 201, saved_resp.text)
                    finally:
                        worker_proc.terminate()
                        try:
                            worker_proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            worker_proc.kill()
                            worker_proc.wait(timeout=5)
                        if worker_proc.stdout is not None:
                            worker_proc.stdout.close()
                        if worker_proc.stderr is not None:
                            worker_proc.stderr.close()
                http.close()
            finally:
                server.should_exit = True
                thread.join(timeout=5)
                for p in reversed(patches):
                    p.stop()

    def test_opencode_adapter_enforces_pinned_version_range(self) -> None:
        from scia_runtime.opencode_adapter import OpenCodeAdapter

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ok_bin = _write_runner_shim(root, "oc_119", "opencode", version="1.19.6")
            v2_bin = _write_runner_shim(root, "oc_200", "opencode", version="2.0.0")
            old_bin = _write_runner_shim(root, "oc_118", "opencode", version="1.18.9")

            self.assertEqual(OpenCodeAdapter(binary=str(ok_bin)).verify_binary_version(root / "w_ok"), "1.19.6")
            with self.assertRaises(RuntimeError):
                OpenCodeAdapter(binary=str(v2_bin)).verify_binary_version(root / "w_v2")
            with self.assertRaises(RuntimeError):
                OpenCodeAdapter(binary=str(old_bin)).verify_binary_version(root / "w_old")

    @unittest.skipUnless(shutil.which("opencode"), "Upstream opencode binary not installed on PATH")
    def test_live_upstream_opencode_binary_end_to_end(self) -> None:
        """Prove the REAL upstream `opencode` CLI enforces SeedReflections permissions, calls live /mcp, and passes quote verification."""
        import asyncio
        from scia_runtime.opencode_adapter import OpenCodeAdapter
        from scia_runtime.worker_cli import CompanionWorker

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            port = _free_port()
            llm_port = _free_port()
            server_url = f"http://127.0.0.1:{port}"
            patches = [
                patch.object(archive_store, "DB_PATH", root / "legacy_archive.db"),
                patch.object(companion_jobs, "DB_PATH", root / "companion_jobs.db"),
                patch.object(companion_pairing, "DB_PATH", root / "companion_pairing.db"),
                patch.object(agent_tokens, "DB_PATH", root / "agent_tokens.db"),
            ]
            for p in patches:
                p.start()

            app = create_app(mode="local", data_dir=root / "data", companion_enabled=True, legacy_platform_enabled=False)
            imp = app.state.runtime.repo.import_conversations(
                "local",
                [{
                    "id": "conv-live-oc",
                    "title": "Upstream OpenCode Proof",
                    "platform": "claude",
                    "messages": [{
                        "ordinal": 0,
                        "role": "user",
                        "content": "Keep every runner grounded in verbatim source evidence before storing drafts.",
                    }],
                }],
                filename="live_proof.json",
                platform="claude",
            )
            conv_id = imp["conversation_ids"][0]
            llm_state: dict = {"calls": 0, "tool_names": []}

            class DeterministicOpenAIHandler(BaseHTTPRequestHandler):
                def log_message(self, fmt, *args):
                    pass

                def do_POST(self):
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8"))
                    llm_state["calls"] += 1
                    tools = body.get("tools") or []
                    llm_state["tool_names"] = [t.get("function", {}).get("name") for t in tools if isinstance(t, dict)]
                    messages = body.get("messages") or []
                    tool_msgs = [m for m in messages if m.get("role") == "tool"]
                    stream = bool(body.get("stream"))
                    if not tool_msgs:
                        mcp_tool = next((n for n in llm_state["tool_names"] if "read_conversation" in str(n)), "seedreflections_read_conversation")
                        tool_args = json.dumps({"conversation_id": conv_id})
                        chunks = [
                            {"id": "c1", "object": "chat.completion.chunk", "created": 1700000000, "model": "sr-test",
                             "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": mcp_tool, "arguments": tool_args}}]}, "finish_reason": None}]},
                            {"id": "c1", "object": "chat.completion.chunk", "created": 1700000000, "model": "sr-test",
                             "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
                        ]
                    else:
                        raw_out = str(tool_msgs[-1].get("content") or "")
                        quote = "Keep every runner grounded in verbatim source evidence"
                        assert quote in raw_out, f"MCP response missing quote: {raw_out[:200]}"
                        payload = json.dumps({"source_message": 0, "quote": quote, "draft_text": f"Upstream OpenCode draft quoting \"{quote}\"."})
                        chunks = [
                            {"id": "c2", "object": "chat.completion.chunk", "created": 1700000001, "model": "sr-test",
                             "choices": [{"index": 0, "delta": {"role": "assistant", "content": payload}, "finish_reason": None}]},
                            {"id": "c2", "object": "chat.completion.chunk", "created": 1700000001, "model": "sr-test",
                             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                        ]
                    if stream:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.end_headers()
                        for ch in chunks:
                            self.wfile.write(f"data: {json.dumps(ch)}\n\n".encode("utf-8"))
                        self.wfile.write(b"data: [DONE]\n\n")
                        self.wfile.flush()
                    else:
                        msg = chunks[0]["choices"][0]["delta"]
                        resp = json.dumps({"id": "c", "object": "chat.completion", "created": 1700000000, "model": "sr-test", "choices": [{"index": 0, "message": msg, "finish_reason": chunks[1]["choices"][0]["finish_reason"]}]}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(resp)))
                        self.end_headers()
                        self.wfile.write(resp)

            llm_srv = HTTPServer(("127.0.0.1", llm_port), DeterministicOpenAIHandler)
            threading.Thread(target=llm_srv.serve_forever, daemon=True).start()

            config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", loop="asyncio")
            server = uvicorn.Server(config)
            server.install_signal_handlers = lambda: None
            thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
            thread.start()
            try:
                http = httpx.Client(trust_env=False, timeout=10.0)
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    try:
                        if http.get(f"{server_url}/api/v2/health", timeout=1.0).status_code == 200:
                            break
                    except Exception:
                        time.sleep(0.1)

                pair = http.post(f"{server_url}/api/v2/companion/pair/request").json()
                claimed = http.post(f"{server_url}/api/v2/companion/pair/claim", json={"code": pair["code"], "name": "real-oc"}).json()
                job = http.post(
                    f"{server_url}/api/v2/companion/jobs",
                    json={
                        "device_id": claimed["device_id"],
                        "conversation_id": conv_id,
                        "prompt": "Summarize with a verbatim source quote.",
                        "runner": "opencode",
                        "capability_scope": "archive_read_draft",
                    },
                ).json()["job"]
                job_id = job["id"]

                def approve_when_asked(job_snap: dict) -> None:
                    detail = http.get(f"{server_url}/api/v2/companion/jobs/{job_id}").json()
                    req_ev = next(e for e in reversed(detail["events"]) if e["kind"] == "permission_request")
                    dec = http.post(
                        f"{server_url}/api/v2/companion/jobs/{job_id}/permission",
                        json={
                            "request_id": req_ev["payload"]["request_id"],
                            "behavior": "allow",
                            "expected_generation": detail["job"]["generation"],
                        },
                    )
                    self.assertEqual(dec.status_code, 200, dec.text)

                worker = CompanionWorker(
                    server_url,
                    claimed["token"],
                    adapters={"opencode": OpenCodeAdapter(binary=shutil.which("opencode") or "opencode")},
                    profile_id="archive_analyst",
                    model_provider="localtest",
                    model_id="sr-test",
                    model_base_url=f"http://127.0.0.1:{llm_port}/v1",
                )
                try:
                    outcome = worker.poll_once(on_waiting_permission=approve_when_asked)
                finally:
                    worker.close()

                self.assertEqual(outcome["status"], "completed", f"Real OpenCode worker failed: {outcome}")
                self.assertEqual(llm_state["tool_names"], ["seedreflections_read_conversation"])
                self.assertGreaterEqual(llm_state["calls"], 2)
                saved = http.post(f"{server_url}/api/v2/companion/jobs/{job_id}/save-draft")
                self.assertEqual(saved.status_code, 201, saved.text)
                http.close()
            finally:
                llm_srv.shutdown()
                llm_srv.server_close()
                server.should_exit = True
                thread.join(timeout=5)
                for p in reversed(patches):
                    p.stop()


if __name__ == "__main__":
    unittest.main()
