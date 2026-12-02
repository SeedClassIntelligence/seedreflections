"""Durability and isolation of local companion job records."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))
from support import remove_temp
import companion_jobs


class CompanionJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "companion_jobs.db"
        self.patch = patch.object(companion_jobs, "DB_PATH", self.database)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        remove_temp(self.temp)

    def test_job_survives_reopen_and_other_workspace_cannot_read_it(self):
        made = companion_jobs.create("ws-a", "user-a", "device-a", "conv-a", "Make a plan", seed_id="idea-a")
        self.assertTrue(self.database.exists())
        self.assertEqual(companion_jobs.get("ws-a", made["id"])["prompt"], "Make a plan")
        self.assertIsNone(companion_jobs.get("ws-b", made["id"]))
        self.assertIsNone(companion_jobs.events("ws-b", made["id"]))
        self.assertEqual(companion_jobs.list_jobs("ws-b"), [])
        self.assertEqual(companion_jobs.events("ws-a", made["id"])[0]["kind"], "queued")
        self.assertEqual(companion_jobs.next_queued("ws-a", "user-a", "device-a")["id"], made["id"])
        self.assertIsNone(companion_jobs.next_queued("ws-a", "user-a", "other-device"))

    def test_state_event_and_grant_updates_are_atomic_and_replay_safe(self):
        made = companion_jobs.create("ws-a", "user-a", "device-a", "conv-a", "Make a plan")
        running = companion_jobs.transition("ws-a", made["id"], "queued", "running", "claimed",
                                            {"runner_version": "0.1.175"}, grant_id="grant-a",
                                            expected_generation=0)
        self.assertEqual((running["state"], running["grant_id"], running["generation"]),
                         ("running", "grant-a", 1))
        self.assertIsNone(companion_jobs.transition("ws-a", made["id"], "queued", "running", "claimed"))
        self.assertIsNone(companion_jobs.transition("ws-b", made["id"], "running", "completed", "finished"))
        paused = companion_jobs.transition("ws-a", made["id"], "running", "needs_input", "permission",
                                           {"request_id": "request-a"}, expected_generation=1)
        self.assertEqual(paused["generation"], 2)
        self.assertIsNone(companion_jobs.transition("ws-a", made["id"], "needs_input", "running", "approved",
                                                     expected_generation=1))
        resumed = companion_jobs.transition("ws-a", made["id"], "needs_input", "running", "approved",
                                            expected_generation=2)
        finished = companion_jobs.transition("ws-a", made["id"], "running", "completed", "draft_saved",
                                             {"source_id": "conv-a"}, artifact_id="artifact-a",
                                             expected_generation=resumed["generation"])
        self.assertEqual(finished["artifact_id"], "artifact-a")
        self.assertEqual([event["sequence"] for event in companion_jobs.events("ws-a", made["id"])],
                         [1, 2, 3, 4, 5])
        with self.assertRaises(ValueError):
            companion_jobs.transition("ws-a", made["id"], "completed", "running", "again")

    def test_competing_claims_choose_only_one_runner(self):
        made = companion_jobs.create("ws-a", "user-a", "device-a", "conv-a", "Make a plan")
        barrier = threading.Barrier(3)
        claimed = []
        def claim():
            barrier.wait()
            claimed.append(companion_jobs.transition("ws-a", made["id"], "queued", "running", "claimed"))
        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(sum(item is not None for item in claimed), 1)
        self.assertEqual(len(companion_jobs.events("ws-a", made["id"])), 2)

    def test_invalid_inputs_leave_no_partial_job_or_event(self):
        with self.assertRaises(ValueError):
            companion_jobs.create("ws-a", "user-a", "device-a", "conv-a", "")
        with self.assertRaises(ValueError):
            companion_jobs.create("ws-a", "user-a", "device-a", "conv-a", "x" * 20001)
        made = companion_jobs.create("ws-a", "user-a", "device-a", "conv-a", "Make a plan")
        for payload in ([], {"text": "x" * 17000}):
            with self.assertRaises(ValueError):
                companion_jobs.transition("ws-a", made["id"], "queued", "running", "claimed", payload)
        self.assertEqual(companion_jobs.get("ws-a", made["id"])["state"], "queued")
        self.assertEqual(len(companion_jobs.events("ws-a", made["id"])), 1)


if __name__ == "__main__":
    unittest.main()
