"""Phase 4 tests: Dark Console CSS invariants, static SPA serving, and path-traversal safety."""
from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

from scia_api.app import create_app
from support import remove_temp

ROOT = Path(__file__).resolve().parents[1]


class DarkConsoleDesignAndSpaTests(unittest.TestCase):
    def test_dark_console_css_has_zero_important_and_preserves_design_tokens(self):
        styles_dir = ROOT / "web" / "src" / "styles"
        tokens = (styles_dir / "tokens.css").read_text(encoding="utf-8")
        app_css = (styles_dir / "app.css").read_text(encoding="utf-8")
        self.assertEqual(tokens.count("!important"), 0)
        self.assertEqual(app_css.count("!important"), 0)
        for token in ("#fbfcfd", "#ffffff", "#f4f5f9", "#16794b", "#171d1b"):
            self.assertIn(token, tokens)
        # White text on primary SeedReflections Green per Mercury Daylight contrast rule
        self.assertIn("color: #ffffff;", app_css)

    def test_fastapi_serves_built_spa_and_blocks_path_traversal(self):
        dist_index = ROOT / "web" / "dist" / "index.html"
        self.assertTrue(dist_index.is_file(), "Run `npm run build` inside web/ before running Phase 4 tests")

        temp = tempfile.TemporaryDirectory()
        try:
            app = create_app(mode="local", data_dir=Path(temp.name) / "data")
            with TestClient(app) as client:
                # /workspace redirects to /app
                redir = client.get("/workspace", follow_redirects=False)
                self.assertEqual(redir.status_code, 302)
                self.assertEqual(redir.headers["location"], "/app")

                # /app serves SPA HTML with strict no-store cache control
                home = client.get("/app")
                self.assertEqual(home.status_code, 200)
                self.assertIn("text/html", home.headers["content-type"])
                self.assertIn("no-store", home.headers.get("cache-control", ""))
                self.assertIn("SeedReflections", home.text)

                # Hashed bundle asset serves with immutable cache control
                match = re.search(r'src="(/app/assets/[^"]+)"', home.text)
                self.assertIsNotNone(match)
                asset = client.get(match.group(1))
                self.assertEqual(asset.status_code, 200)
                self.assertIn("immutable", asset.headers.get("cache-control", ""))

                # SPA deep link falls back to index.html; missing file extension returns 404
                self.assertEqual(client.get("/app/review").status_code, 200)
                self.assertEqual(client.get("/app/nonexistent.js").status_code, 404)

                # Traversal attempts never escape web/dist or expose non-public files
                for bad in ("/app/../../server.py", "/app/../package.json", "/app/assets/../../web/index.html", "/app/%2e%2e/package.json"):
                    self.assertEqual(client.get(bad).status_code, 404, bad)
        finally:
            remove_temp(temp)


if __name__ == "__main__":
    unittest.main()
