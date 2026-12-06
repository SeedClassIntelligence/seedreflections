"""Regression tests for partial artifact updates (content-only, title-only, export)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from scia_api.app import create_app


class ArtifactPartialUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_partial_content_update_preserves_title_kind_and_exports_markdown(self):
        app = create_app(mode="local", data_dir=self.root / "data")
        with TestClient(app) as client:
            created = client.post(
                "/api/v2/artifacts",
                json={
                    "type": "plan",
                    "title": "Journey plan",
                    "content": "Launch the beta in three steps.",
                    "evidence_manifest": [{"source_id": "c1", "quote": "three steps"}],
                },
            )
            self.assertEqual(created.status_code, 201, created.text)
            aid = created.json()["artifact"]["artifact_id"]

            # Exact journey_check.py partial edit payload (no title field)
            edited = client.post(
                f"/api/v2/artifacts/{aid}",
                json={"content": "Launch the beta in four steps."},
            )
            self.assertEqual(edited.status_code, 200, edited.text)
            art = edited.json()["artifact"]
            self.assertEqual(art["title"], "Journey plan")
            self.assertEqual(art["kind"], "plan")
            self.assertTrue(art["content"].endswith("four steps."))
            self.assertEqual(art["current_version"], 2)
            self.assertEqual(len(art.get("evidence_manifest") or []), 1)

            exported = client.get(f"/api/v2/artifacts/{aid}/export")
            self.assertEqual(exported.status_code, 200, exported.text)
            md = exported.json()["markdown"]
            self.assertIn("# Journey plan", md)
            self.assertIn("four steps", md)

            # Title-only partial edit preserves content and evidence
            renamed = client.put(
                f"/api/v2/artifacts/{aid}",
                json={"title": "Updated Journey Plan"},
            )
            self.assertEqual(renamed.status_code, 200, renamed.text)
            renamed_art = renamed.json()["artifact"]
            self.assertEqual(renamed_art["title"], "Updated Journey Plan")
            self.assertTrue(renamed_art["content"].endswith("four steps."))

            # Whitespace-only title is still rejected
            bad = client.post(f"/api/v2/artifacts/{aid}", json={"title": "   "})
            self.assertEqual(bad.status_code, 422)


if __name__ == "__main__":
    unittest.main()
