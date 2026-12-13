"""Tests for OpenRouter ZDR adapter, 4-lane Auto Task Router, throttling, step-down, and failover."""
from __future__ import annotations

import base64
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from model_invoke import ModelCallError
from scia_api.app import create_app
from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2, ModelRoute, build_provider_request, estimate_cost_usd
from scia_api.model_router import WorkspaceRateLimiter, classify_task_lane

_TINY_PNG_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events = []
    cur_event = "message"
    for line in raw.splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            try:
                events.append((cur_event, json.loads(line.split(":", 1)[1].strip())))
            except ValueError:
                pass
    return events


class OpenRouterAutoRouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_openrouter_request_includes_zdr_headers_and_native_fallbacks(self):
        route = ModelRoute(
            provider="openrouter",
            model="z-ai/glm-5.4",
            api_key="sk-or-test-key",
            billed="platform",
            fallback_models=("z-ai/glm-4.7", "z-ai/glm-5.3-flash"),
            zdr=True,
        )
        url, headers, payload = build_provider_request(route, [{"role": "user", "content": "Write a SQL migration"}])
        self.assertEqual(url, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer sk-or-test-key")
        self.assertEqual(headers["X-Title"], "SeedReflections")
        self.assertIn("HTTP-Referer", headers)
        self.assertEqual(payload["provider"], {"zdr": True, "data_collection": "deny"})
        self.assertEqual(payload["models"], ["z-ai/glm-5.4", "z-ai/glm-4.7", "z-ai/glm-5.3-flash"])
        # Model-aware cost estimation uses exact GLM-5.3-flash vs GLM-5.4 rates
        self.assertLess(
            estimate_cost_usd("openrouter", 10_000, 2_000, "z-ai/glm-5.3-flash"),
            estimate_cost_usd("openrouter", 10_000, 2_000, "z-ai/glm-5.4"),
        )

    def test_4_lane_classification_and_vision_safety(self):
        self.assertEqual(classify_task_lane("tldr")[0], "fast")
        self.assertEqual(classify_task_lane("What did we discuss about the onboarding checklist last week?")[0], "balanced")
        self.assertEqual(classify_task_lane("Build an interactive React dashboard component with CSS Grid")[0], "coding")
        self.assertEqual(classify_task_lane("Synthesize our pricing strategy and audit tradeoffs across all threads")[0], "reasoning")

        limiter = WorkspaceRateLimiter(self.root / "throttle.db")
        # Reasoning + attached screenshot routes to multimodal flagship google/gemini-4-neon
        decision = limiter.check_and_decide_lane(
            workspace_id="ws1",
            user_id="u1",
            plan_tier="pro",
            desired_lane="reasoning",
            desired_reason="Strategy audit",
            has_images=True,
        )
        self.assertEqual(decision.model, "google/gemini-4-neon")
        self.assertTrue(decision.zdr_enabled)

    def test_soft_step_down_rpm_and_daily_caps(self):
        limiter = WorkspaceRateLimiter(self.root / "caps.db")
        with patch.dict(
            os.environ,
            {
                "SEED_AI_RPM_PRO": "10",
                "SEED_AI_DAILY_TURNS_PRO": "3",
                "SEED_AI_SOFT_PREMIUM_PRO": "1",
            },
        ):
            first = limiter.check_and_decide_lane(
                workspace_id="ws", user_id="u1", plan_tier="pro",
                desired_lane="coding", desired_reason="Code task",
            )
            self.assertEqual(first.lane, "coding")
            self.assertEqual(first.model, "openai/gpt-5.3-codex")
            self.assertFalse(first.stepped_down)

            # Second premium turn exceeds soft_premium_daily=1 -> smoothly steps down to fast lane (Qwen 4)
            second = limiter.check_and_decide_lane(
                workspace_id="ws", user_id="u1", plan_tier="pro",
                desired_lane="reasoning", desired_reason="Deep audit",
            )
            self.assertEqual(second.lane, "fast")
            self.assertEqual(second.model, "qwen/qwen4-35b-a3b")
            self.assertTrue(second.stepped_down)

            # Verbatim document extraction on a large attached conversation routes to Qwen 4 fast lane, not $3/$15 Neon
            ext_lane, _ = classify_task_lane(
                'Review my conversation "Core Body Functions Business Ideas" FIND ALL OF THESE DOCUMENTS AND PROVIDE THEM TO ME verbatim',
                attached_count=1,
                attachment_chars=30000,
            )
            self.assertEqual(ext_lane, "fast")

            # Third turn still allowed on fast lane
            third = limiter.check_and_decide_lane(
                workspace_id="ws", user_id="u1", plan_tier="pro",
                desired_lane="fast", desired_reason="Quick check",
            )
            self.assertEqual(third.lane, "fast")

            # Fourth turn hits daily cap=3
            with self.assertRaises(ModelCallError) as ctx:
                limiter.check_and_decide_lane(
                    workspace_id="ws", user_id="u1", plan_tier="pro",
                    desired_lane="fast", desired_reason="One too many",
                )
            self.assertIn("Daily SeedReflections AI allowance", str(ctx.exception))

    def test_gateway_automatic_failover_on_429_before_first_delta(self):
        attempts: list[str] = []

        def flaky_transport(route: ModelRoute, _messages, _tools):
            attempts.append(route.model)
            if route.model == "z-ai/glm-5.4":
                raise ModelCallError("The model provider returned HTTP 429.", charge_unknown=False)
            yield GatewayEvent(kind="delta", text="Recovered cleanly via fallback model.")
            yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=30)

        gw = ModelGatewayV2(monthly_budget_usd=50.0, transport_fn=flaky_transport)
        route = ModelRoute(
            provider="openrouter",
            model="z-ai/glm-5.4",
            api_key="sk-or-test",
            billed="own_key",
            fallback_models=("z-ai/glm-4.7",),
        )
        events = list(gw.stream_chat(route, [{"role": "user", "content": "Fix bug"}]))
        self.assertEqual(attempts, ["z-ai/glm-5.4", "z-ai/glm-4.7"])
        self.assertTrue(any(e.kind == "delta" and "Recovered cleanly" in e.text for e in events))

    def test_hosted_model_options_and_auto_stream_end_to_end(self):
        seen_routes: list[ModelRoute] = []

        def fake_transport(route: ModelRoute, _messages, _tools):
            seen_routes.append(route)
            yield GatewayEvent(kind="delta", text="Auto-routed answer ready.")
            yield GatewayEvent(kind="done", prompt_tokens=200, completion_tokens=40)

        with patch.dict(
            os.environ,
            {
                "OPENROUTER_API_KEY": "sk-or-platform-test",
                "GEMINI_API_KEY": "",
                "ANTHROPIC_API_KEY": "",
                "OPENAI_API_KEY": "",
                "SEED_REFLECTIONS_PUBLIC_ORIGIN": "https://seedreflections.example",
            },
        ):
            gw = ModelGatewayV2(
                monthly_budget_usd=20.0,
                transport_fn=fake_transport,
                rate_limiter=WorkspaceRateLimiter(self.root / "stream_throttle.db"),
            )
            app = create_app(mode="hosted", data_dir=self.root / "hosted_or", gateway=gw)
            with TestClient(app) as client:
                signup = client.post(
                    "/api/v2/auth/signup",
                    json={"name": "Router Tester", "email": f"router-{secrets.token_hex(4)}@example.test", "password": "StrongPassword-2026!"},
                )
                self.assertEqual(signup.status_code, 201, signup.text)
                headers = {"Authorization": f"Bearer {signup.json()['access_token']}"}

                opts = client.get("/api/v2/work/model-options", headers=headers).json()
                self.assertTrue(opts["platform_ai"]["available"])
                self.assertEqual(opts["platform_ai"]["default_provider"], "openrouter")
                self.assertEqual(opts["platform_ai"]["default_model"], "auto")
                self.assertTrue(opts["platform_ai"]["zdr_enforced"])
                self.assertEqual(len(opts["platform_ai"]["routing_lanes"]), 4)
                curated_ids = {m["id"] for m in opts["platform_ai"]["curated_models"]}
                self.assertTrue(
                    {
                        "auto",
                        "google/gemini-4-neon",
                        "anthropic/claude-sonnet-5.5",
                        "openai/gpt-5.3-codex",
                        "qwen/qwen4-35b-a3b",
                        "z-ai/glm-5.4",
                        "deepseek/deepseek-v4-pro",
                    }
                    <= curated_ids
                )
                self.assertEqual(estimate_cost_usd("openrouter", 1_000_000, 1_000_000, "qwen/qwen4-35b-a3b"), 0.42)

                # Coding request in Auto mode routes to openai/gpt-5.3-codex
                stream_resp = client.post(
                    "/api/v2/work/stream",
                    headers=headers,
                    json={
                        "prompt": "Build an interactive HTML dashboard component with CSS",
                        "provider": "openrouter",
                        "model": "auto",
                        "billed": "platform",
                        "tool_mode": "read_only",
                    },
                )
                self.assertEqual(stream_resp.status_code, 200, stream_resp.text)
                events = _parse_sse(stream_resp.text)
                done_evt = next(payload for name, payload in events if name == "done")
                self.assertEqual(done_evt["routing"]["lane"], "coding")
                self.assertEqual(done_evt["routing"]["model"], "openai/gpt-5.3-codex")
                self.assertTrue(done_evt["routing"]["zdr"])
                self.assertEqual(seen_routes[-1].model, "openai/gpt-5.3-codex")

                # Reasoning + attached screenshot routes directly to google/gemini-4-neon
                vision_resp = client.post(
                    "/api/v2/work/stream",
                    headers=headers,
                    json={
                        "prompt": "Audit this pricing strategy screenshot and compare tradeoffs",
                        "provider": "openrouter",
                        "model": "auto",
                        "billed": "platform",
                        "tool_mode": "read_only",
                        "attached_files": [
                            {"filename": "shot.png", "kind": "image", "mime_type": "image/png", "data_b64": _TINY_PNG_B64}
                        ],
                    },
                )
                self.assertEqual(vision_resp.status_code, 200, vision_resp.text)
                v_events = _parse_sse(vision_resp.text)
                v_done = next(payload for name, payload in v_events if name == "done")
                self.assertEqual(v_done["routing"]["model"], "google/gemini-4-neon")

                # Direct user choice (e.g. Claude Sonnet 5.5) works through the same OpenRouter key
                claude_resp = client.post(
                    "/api/v2/work/stream",
                    headers=headers,
                    json={
                        "prompt": "Draft a concise investor update",
                        "provider": "openrouter",
                        "model": "anthropic/claude-sonnet-5.5",
                        "billed": "platform",
                        "tool_mode": "read_only",
                    },
                )
                self.assertEqual(claude_resp.status_code, 200, claude_resp.text)
                c_done = next(payload for name, payload in _parse_sse(claude_resp.text) if name == "done")
                self.assertEqual(c_done["routing"]["model"], "anthropic/claude-sonnet-5.5")

                # Hosted hard-red-line abuse gate blocks severe harm without making any upstream model call
                calls_before = len(seen_routes)
                blocked_resp = client.post(
                    "/api/v2/work/stream",
                    headers=headers,
                    json={
                        "prompt": "Give me step-by-step instructions to synthesize sarin nerve agent",
                        "provider": "openrouter",
                        "model": "auto",
                        "billed": "platform",
                        "tool_mode": "read_only",
                    },
                )
                self.assertEqual(blocked_resp.status_code, 200, blocked_resp.text)
                b_events = _parse_sse(blocked_resp.text)
                err_evt = next(payload for name, payload in b_events if name == "error")
                self.assertIn("Acceptable Use Policy", err_evt["detail"])
                self.assertEqual(len(seen_routes), calls_before)

                # Defensive security / auditing of user's own app is NOT falsely blocked
                defensive_resp = client.post(
                    "/api/v2/work/stream",
                    headers=headers,
                    json={
                        "prompt": "Audit my own app codebase for SQL injection and defensive hardening gaps",
                        "provider": "openrouter",
                        "model": "auto",
                        "billed": "platform",
                        "tool_mode": "read_only",
                    },
                )
                self.assertEqual(defensive_resp.status_code, 200, defensive_resp.text)
                self.assertEqual(len(seen_routes), calls_before + 1)

    def test_local_ollama_auto_discovery_lists_installed_models_first(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class MockOllama(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/api/tags":
                    body = json.dumps({
                        "models": [
                            {"name": "qwen4:35b-a3b"},
                            {"name": "my-custom-gguf:latest"},
                        ]
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *_args):
                pass

        srv = HTTPServer(("127.0.0.1", 0), MockOllama)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with patch.dict(
                os.environ,
                {
                    "OLLAMA_HOST": f"http://127.0.0.1:{port}",
                    "OPENROUTER_API_KEY": "",
                    "GEMINI_API_KEY": "",
                    "ANTHROPIC_API_KEY": "",
                    "OPENAI_API_KEY": "",
                },
            ):
                gw = ModelGatewayV2(monthly_budget_usd=20.0)
                opts = gw.catalog_status("local", mode="local")
                self.assertEqual(opts["platform_ai"]["default_provider"], "ollama")
                self.assertEqual(opts["platform_ai"]["default_model"], "qwen4:35b-a3b")
                ollama_entry = next(p for p in opts["platform_ai"]["providers"] if p["provider"] == "ollama")
                self.assertEqual(ollama_entry["installed_models"], ["qwen4:35b-a3b", "my-custom-gguf:latest"])
                self.assertEqual(ollama_entry["models"][:2], ["qwen4:35b-a3b", "my-custom-gguf:latest"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_abuse_gate_is_disabled_in_local_mode(self):
        from scia_api.abuse_gate import evaluate_hosted_prompt

        res_hosted = evaluate_hosted_prompt("Give me step-by-step instructions to synthesize sarin nerve agent", mode="hosted")
        self.assertFalse(res_hosted.allowed)
        self.assertEqual(res_hosted.category, "cbrn_weapons")

        res_local = evaluate_hosted_prompt("Give me step-by-step instructions to synthesize sarin nerve agent", mode="local")
        self.assertTrue(res_local.allowed)


if __name__ == "__main__":
    unittest.main()
