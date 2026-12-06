"""End-to-end tests for private AI chat link detection in web_fetch and Browser Clipper ZIP download."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import web_fetch
from scia_api.app import create_app
from support import remove_temp


class WebClipperAndPrivateLinksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        remove_temp(self.temp)

    def test_private_ai_chat_links_fail_fast_with_actionable_guidance(self):
        samples = [
            ("https://chatgpt.com/c/6a56250e-af50-83e8-9f9c-50c866e2dbcc", "ChatGPT"),
            ("https://chat.openai.com/c/6a56250e-af50-83e8-9f9c-50c866e2dbcc", "ChatGPT"),
            ("https://claude.ai/chat/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "Claude"),
            ("https://gemini.google.com/app/abcdef123456", "Gemini"),
        ]
        for url, expected in samples:
            with self.subTest(url=url):
                self.assertEqual(web_fetch.detect_private_ai_chat_provider(url), expected)
                with self.assertRaises(web_fetch.FetchError) as ctx:
                    web_fetch.fetch_page(url)
                msg = str(ctx.exception)
                self.assertIn(expected, msg)
                self.assertIn("Browser Clipper", msg)
                self.assertIn("Paste Notes", msg)

        # Normal public URLs are not misclassified
        self.assertIsNone(web_fetch.detect_private_ai_chat_provider("https://example.com/article"))
        self.assertIsNone(web_fetch.detect_private_ai_chat_provider("https://chatgpt.com/"))

    def test_extension_zip_download_contains_valid_mv3_package(self):
        app = create_app(
            mode="hosted",
            public_origin="https://seedreflections.com",
            data_dir=self.root / "data",
            legacy_platform_enabled=False,
        )
        with TestClient(app, base_url="https://seedreflections.com") as client:
            resp = client.get("/api/v2/extension/download")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("application/zip", resp.headers.get("content-type", ""))
            self.assertIn("seedreflections-browser-clipper.zip", resp.headers.get("content-disposition", ""))

            with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
                names = set(zf.namelist())
                self.assertIn("seedreflections-browser-clipper/manifest.json", names)
                self.assertIn("seedreflections-browser-clipper/popup.html", names)
                self.assertIn("seedreflections-browser-clipper/popup.js", names)
                self.assertIn("seedreflections-browser-clipper/lib/extract.js", names)
                self.assertIn("seedreflections-browser-clipper/lib/send.js", names)

                manifest = json.loads(zf.read("seedreflections-browser-clipper/manifest.json").decode("utf-8"))
                self.assertEqual(manifest["manifest_version"], 3)
                self.assertEqual(sorted(manifest["permissions"]), ["activeTab", "scripting", "storage"])
                self.assertNotIn("host_permissions", manifest)
                self.assertNotIn("background", manifest)

                popup_html = zf.read("seedreflections-browser-clipper/popup.html").decode("utf-8")
                self.assertIn("https://seedreflections.com", popup_html)


if __name__ == "__main__":
    unittest.main()
