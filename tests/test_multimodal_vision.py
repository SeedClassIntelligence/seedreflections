"""Tests for end-to-end Multimodal Image Vision across ModelGatewayV2, work router, and CLI."""
from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from click.testing import CliRunner
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CLI_ROOT = ROOT / "cli"
if str(CLI_ROOT) not in sys.path:
    sys.path.insert(0, str(CLI_ROOT))

from cli_anything.seedreflections.seedreflections_cli import cli
from model_invoke import ModelCallError
from scia_api.app import create_app
from scia_api.model_gateway_v2 import (
    GatewayEvent,
    ModelGatewayV2,
    ModelRoute,
    build_provider_request,
    estimate_reservation_usd,
    normalize_message_images,
)

# Minimal valid 1x1 PNG pixel
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a8bQAAAAASUVORK5CYII="
)
TINY_PNG_B64 = base64.b64encode(TINY_PNG).decode("ascii")


class MultimodalVisionGatewayTests(unittest.TestCase):
    def test_provider_payload_shapes_for_anthropic_gemini_openai_and_ollama(self) -> None:
        messages = [
            {"role": "system", "content": "Be concise."},
            {
                "role": "user",
                "content": "What color is this pixel?",
                "images": [{"mime_type": "image/png", "data_b64": TINY_PNG_B64, "filename": "pixel.png"}],
            },
        ]

        # Anthropic: content blocks with type=image base64 + type=text
        _url, _hdr, anth = build_provider_request(
            ModelRoute(provider="anthropic", model="claude-sonnet-4-20250514", api_key="sk-ant-test"),
            messages,
        )
        anth_content = anth["messages"][0]["content"]
        self.assertIsInstance(anth_content, list)
        self.assertEqual(anth_content[0]["type"], "image")
        self.assertEqual(anth_content[0]["source"]["media_type"], "image/png")
        self.assertEqual(anth_content[0]["source"]["data"], TINY_PNG_B64)
        self.assertEqual(anth_content[1], {"type": "text", "text": "What color is this pixel?"})

        # Gemini: inlineData + text parts, key strictly in header
        gem_url, gem_hdr, gem = build_provider_request(
            ModelRoute(provider="gemini", model="gemini-2.5-flash", api_key="AIza-test-secret"),
            messages,
        )
        self.assertNotIn("AIza-test-secret", gem_url)
        self.assertEqual(gem_hdr["x-goog-api-key"], "AIza-test-secret")
        gem_parts = gem["contents"][0]["parts"]
        self.assertEqual(gem_parts[0], {"inlineData": {"mimeType": "image/png", "data": TINY_PNG_B64}})
        self.assertEqual(gem_parts[1], {"text": "What color is this pixel?"})

        # OpenAI: text + image_url data URI, no stray images key
        _url, _hdr, oai = build_provider_request(
            ModelRoute(provider="openai", model="gpt-4o", api_key="sk-oai-test"),
            messages,
        )
        oai_user = oai["messages"][1]
        self.assertNotIn("images", oai_user)
        self.assertEqual(oai_user["content"][0], {"type": "text", "text": "What color is this pixel?"})
        self.assertEqual(
            oai_user["content"][1],
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{TINY_PNG_B64}"}},
        )

        # Ollama: images array of raw base64 strings
        _url, _hdr, oll = build_provider_request(
            ModelRoute(provider="ollama", model="qwen2.5vl:7b"),
            messages,
        )
        self.assertEqual(oll["messages"][1]["images"], [TINY_PNG_B64])

    def test_validation_rejects_svg_and_bad_base64_and_updates_reservation(self) -> None:
        with self.assertRaises(ModelCallError):
            normalize_message_images([{"mime_type": "image/svg+xml", "data_b64": TINY_PNG_B64}])
        with self.assertRaises(ModelCallError):
            normalize_message_images([{"mime_type": "image/png", "data_b64": "not-valid-base64!!!"}])

        route = ModelRoute(provider="anthropic", model="claude-sonnet-4-20250514", api_key="k", billed="platform")
        base_est = estimate_reservation_usd(route, [{"role": "user", "content": "hi"}])
        img_est = estimate_reservation_usd(
            route,
            [{"role": "user", "content": "hi", "images": [{"mime_type": "image/png", "data_b64": TINY_PNG_B64}]}],
        )
        self.assertGreater(img_est, base_est)


class MultimodalVisionEndToEndTests(unittest.TestCase):
    def test_extract_stream_session_hygiene_and_cli_image_flag(self) -> None:
        captured_messages: list[list[dict]] = []

        def fake_transport(route, messages, tools):
            captured_messages.append(messages)
            img_count = len(messages[-1].get("images") or [])
            yield GatewayEvent(kind="delta", text=f"Analyzed {img_count} image(s) successfully.")
            yield GatewayEvent(kind="done", prompt_tokens=120, completion_tokens=15)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            gw = ModelGatewayV2(transport_fn=fake_transport)
            app = create_app(
                mode="local",
                data_dir=base / "data",
                gateway=gw,
                legacy_platform_enabled=False,
            )
            client = TestClient(app, base_url="http://127.0.0.1:18477")
            try:
                # 1. Extract attachment with generic octet-stream falls back to .png extension
                ext_resp = client.post(
                    "/api/v2/work/extract-attachment",
                    files={"file": ("diagram.png", TINY_PNG, "application/octet-stream")},
                )
                self.assertEqual(ext_resp.status_code, 200, ext_resp.text)
                extracted = ext_resp.json()
                self.assertEqual(extracted["kind"], "image")
                self.assertEqual(extracted["mime_type"], "image/png")
                self.assertEqual(extracted["data_b64"], TINY_PNG_B64)

                # 2. Stream via API and verify real base64 image reaches gateway but NOT persisted session text
                stream_resp = client.post(
                    "/api/v2/work/stream",
                    json={
                        "prompt": "Summarize this architecture diagram.",
                        "provider": "ollama",
                        "model": "qwen2.5vl:7b",
                        "attached_files": [extracted],
                    },
                )
                self.assertEqual(stream_resp.status_code, 200)
                self.assertIn("Attached 1 image(s) for visual analysis", stream_resp.text)
                self.assertIn("Analyzed 1 image(s) successfully.", stream_resp.text)
                self.assertEqual(len(captured_messages), 1)
                self.assertEqual(captured_messages[0][-1]["images"][0]["data_b64"], TINY_PNG_B64)

                sessions = client.get("/api/v2/work/sessions").json()["sessions"]
                self.assertEqual(len(sessions), 1)
                detail = client.get(f"/api/v2/work/sessions/{sessions[0]['id']}").json()
                self.assertNotIn(TINY_PNG_B64, json.dumps(detail))

                # 3. CLI `--image` flag sends the PNG through end-to-end!
                png_path = base / "shot.png"
                png_path.write_bytes(TINY_PNG)
                runner = CliRunner()
                cli_res = runner.invoke(
                    cli,
                    [
                        "--json",
                        "--server",
                        "http://127.0.0.1:18477",
                        "--session-file",
                        str(base / "cli_sess.json"),
                        "work",
                        "ask",
                        "What is in this screenshot?",
                        "--image",
                        str(png_path),
                    ],
                    obj=SimpleNamespace(_test_transport=client._transport),
                    catch_exceptions=False,
                )
                self.assertEqual(cli_res.exit_code, 0, cli_res.output)
                out = json.loads(cli_res.output)
                self.assertEqual(out["answer"], "Analyzed 1 image(s) successfully.")
                self.assertEqual(captured_messages[-1][-1]["images"][0]["mime_type"], "image/png")
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
