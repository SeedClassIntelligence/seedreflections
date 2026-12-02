"""Pairing is single use, time bounded, revocable, and tenant scoped."""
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
import companion_pairing


class PairingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "pairing.db"
        self.patch = patch.object(companion_pairing, "DB_PATH", self.database)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        remove_temp(self.temp)

    def test_code_is_single_use_and_secrets_are_not_stored_or_listed(self):
        request = companion_pairing.create_request("ws-a", "user-a")
        self.assertNotIn(request["code"].encode(), self.database.read_bytes())
        device = companion_pairing.claim(request["code"], "My computer")
        self.assertEqual((device["workspace_id"], device["owner_id"]), ("ws-a", "user-a"))
        self.assertNotIn(device["token"].encode(), self.database.read_bytes())
        self.assertIsNone(companion_pairing.claim(request["code"], "Again"))
        self.assertEqual(companion_pairing.verify(device["token"])["id"], device["device_id"])
        self.assertEqual(companion_pairing.active_device("ws-a", "user-a", device["device_id"])["id"], device["device_id"])
        self.assertIsNone(companion_pairing.active_device("ws-b", "user-a", device["device_id"]))
        self.assertNotIn("token", companion_pairing.list_devices("ws-a", "user-a")[0])

    def test_pending_pairing_can_be_cancelled_only_by_its_owner(self):
        request = companion_pairing.create_request("ws-a", "user-a")
        self.assertFalse(companion_pairing.cancel_request("ws-b", "user-a", request["id"]))
        self.assertFalse(companion_pairing.cancel_request("ws-a", "user-b", request["id"]))
        self.assertTrue(companion_pairing.cancel_request("ws-a", "user-a", request["id"]))
        self.assertFalse(companion_pairing.cancel_request("ws-a", "user-a", request["id"]))
        self.assertIsNone(companion_pairing.claim(request["code"], "Computer"))

    def test_expired_code_expired_device_and_revocation(self):
        with patch.object(companion_pairing.time, "time", return_value=1000):
            request = companion_pairing.create_request("ws-a", "user-a")
        with patch.object(companion_pairing.time, "time", return_value=1000 + companion_pairing.PAIR_SECONDS):
            self.assertIsNone(companion_pairing.claim(request["code"], "Expired"))
        with patch.object(companion_pairing.time, "time", return_value=2000):
            good = companion_pairing.claim(companion_pairing.create_request("ws-a", "user-a")["code"], "Computer")
        with patch.object(companion_pairing.time, "time", return_value=2000 + companion_pairing.DEVICE_SECONDS):
            self.assertIsNone(companion_pairing.verify(good["token"]))
        with patch.object(companion_pairing.time, "time", return_value=2001):
            self.assertFalse(companion_pairing.revoke("ws-b", "user-a", good["device_id"]))
            self.assertFalse(companion_pairing.revoke("ws-a", "user-b", good["device_id"]))
            self.assertTrue(companion_pairing.revoke("ws-a", "user-a", good["device_id"]))
            self.assertIsNone(companion_pairing.verify(good["token"]))
            self.assertIsNone(companion_pairing.active_device("ws-a", "user-a", good["device_id"]))

    def test_concurrent_claim_issues_one_device(self):
        request = companion_pairing.create_request("ws-a", "user-a")
        barrier = threading.Barrier(3)
        results = []
        def claim():
            barrier.wait()
            results.append(companion_pairing.claim(request["code"], "Computer"))
        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(len(companion_pairing.list_devices("ws-a", "user-a")), 1)

    def test_bad_inputs_and_limits(self):
        self.assertIsNone(companion_pairing.verify("nope"))
        self.assertIsNone(companion_pairing.claim("bad", "Computer"))
        self.assertIsNone(companion_pairing.claim("srpair_é", "Computer"))
        self.assertIsNone(companion_pairing.verify("srdevice_é"))
        for _ in range(companion_pairing.MAX_PENDING_CODES):
            companion_pairing.create_request("ws-a", "user-a")
        with self.assertRaises(ValueError):
            companion_pairing.create_request("ws-a", "user-a")
        companion_pairing.create_request("ws-b", "user-a")

    def test_device_limit_is_scoped_to_owner(self):
        for _ in range(companion_pairing.MAX_ACTIVE_DEVICES):
            request = companion_pairing.create_request("ws-a", "user-a")
            self.assertIsNotNone(companion_pairing.claim(request["code"], "Computer"))
        request = companion_pairing.create_request("ws-a", "user-a")
        self.assertIsNone(companion_pairing.claim(request["code"], "One too many"))
        other = companion_pairing.create_request("ws-a", "user-b")
        self.assertIsNotNone(companion_pairing.claim(other["code"], "Other owner's device"))
        self.assertEqual(len(companion_pairing.list_devices("ws-a", "user-b")), 1)


if __name__ == "__main__":
    unittest.main()
