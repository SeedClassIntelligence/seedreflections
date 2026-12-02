"""Feature-gated companion pairing and job creation through real HTTP routes."""
import json
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))
from support import remove_temp
import archive_store
import agent_tokens
import companion_jobs
import companion_pairing
import server
from test_unified_runtime import UnifiedRuntime


class CompanionRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.patches = [patch.object(server, "DATA_FILE", str(root / "seeds.json")),
                        patch.object(server, "CONFIG_FILE", str(root / "config.json")),
                        patch.object(server, "COMPANION_API_ENABLED", True),
                        patch.object(archive_store, "DB_PATH", root / "archive.db"),
                        patch.object(companion_jobs, "DB_PATH", root / "jobs.db"),
                        patch.object(agent_tokens, "DB_PATH", root / "agent_tokens.db"),
                        patch.object(companion_pairing, "DB_PATH", root / "pairing.db")]
        for item in self.patches:
            item.start()
        archive_store.initialize()
        archive_store.import_text("We decided to rehearse a restore before launch.", title="Hosting and backups")
        self.conversation_id = archive_store.list_conversations()[0]["id"]
        sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
        self.httpd = server.HTTPServer(("127.0.0.1", port), server.SeedReflectionAPIHandler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{port}"

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        for item in reversed(self.patches):
            item.stop()
        remove_temp(self.temp)

    def request(self, method, path, body=None, token=None):
        payload = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=payload, method=method,
                                         headers={"Content-Type":"application/json",
                                                  **({"Authorization":"Bearer "+token} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read())
            finally:
                error.close()

    def test_pair_then_create_a_selected_source_job(self):
        status, pending = self.request("POST", "/api/v2/companion/pair/request", {})
        self.assertEqual(status, 201)
        status, paired = self.request("POST", "/api/v2/companion/pair/claim",
                                      {"code":pending["code"], "name":"My computer"})
        self.assertEqual(status, 201)
        self.assertNotIn("code", paired)
        self.assertEqual(self.request("POST", "/api/v2/companion/pair/claim",
                          {"code":pending["code"], "name":"Replay"})[0], 400)
        status, created = self.request("POST", "/api/v2/companion/jobs", {
            "device_id":paired["device_id"], "conversation_id":self.conversation_id,
            "prompt":"Draft a restore plan"})
        self.assertEqual(status, 201)
        self.assertEqual(created["job"]["state"], "queued")
        self.assertEqual(created["job"]["conversation_id"], self.conversation_id)
        self.assertEqual(self.request("GET", "/api/v2/companion/device/next")[0], 401)
        self.assertEqual(self.request("GET", "/api/v2/companion/device/next", token="srdevice_wrong")[0], 401)
        status, offered = self.request("GET", "/api/v2/companion/device/next", token=paired["token"])
        self.assertEqual(status, 200)
        self.assertEqual(offered["job"]["id"], created["job"]["id"])
        with patch.object(companion_jobs, "transition", side_effect=RuntimeError("simulated job store failure")):
            self.assertEqual(self.request("POST", "/api/v2/companion/device/jobs/" + created["job"]["id"] + "/claim",
                              {}, token=paired["token"])[0], 500)
        self.assertTrue(all(not item["active"] for item in agent_tokens.list_tokens("local")))
        status, claimed = self.request("POST", "/api/v2/companion/device/jobs/" + created["job"]["id"] + "/claim",
                                       {}, token=paired["token"])
        self.assertEqual(status, 200)
        self.assertEqual(claimed["job"]["state"], "running")
        self.assertIsNotNone(agent_tokens.verify(claimed["source_grant_token"]))
        self.assertEqual(self.request("POST", "/api/v2/companion/device/jobs/" + created["job"]["id"] + "/claim",
                          {}, token=paired["token"])[0], 409)
        self.assertIsNone(self.request("GET", "/api/v2/companion/device/next", token=paired["token"])[1]["job"])
        status, fetched = self.request("GET", "/api/v2/companion/jobs/" + created["job"]["id"])
        self.assertEqual(status, 200)
        self.assertEqual(fetched["events"][0]["kind"], "queued")
        self.assertEqual(len(self.request("GET", "/api/v2/companion/jobs")[1]["jobs"]), 1)
        self.assertEqual(self.request("POST", "/api/v2/companion/devices/revoke",
                         {"id":paired["device_id"]})[0], 200)
        self.assertEqual(self.request("GET", "/api/v2/companion/device/next", token=paired["token"])[0], 401)
        self.assertIsNone(agent_tokens.verify(claimed["source_grant_token"]))
        self.assertEqual(companion_jobs.get("local",created["job"]["id"])["state"], "cancelled")
        self.assertEqual(self.request("POST", "/api/v2/companion/jobs", {
            "device_id":paired["device_id"], "conversation_id":self.conversation_id,
            "prompt":"Try again"})[0], 404)

    def test_invalid_source_and_disabled_feature(self):
        pending = self.request("POST", "/api/v2/companion/pair/request", {})[1]
        paired = self.request("POST", "/api/v2/companion/pair/claim",
                              {"code":pending["code"], "name":"Computer"})[1]
        self.assertEqual(self.request("POST", "/api/v2/companion/jobs", {
            "device_id":paired["device_id"], "conversation_id":"foreign",
            "prompt":"Read foreign data"})[0], 404)
        with patch.object(server, "COMPANION_API_ENABLED", False):
            self.assertEqual(self.request("GET", "/api/v2/companion/jobs")[0], 404)
            self.assertEqual(self.request("POST", "/api/v2/companion/pair/request", {})[0], 404)

    def test_user_cancel_rejects_later_claim_and_revokes_running_grant(self):
        pending = self.request("POST", "/api/v2/companion/pair/request", {})[1]
        device = self.request("POST", "/api/v2/companion/pair/claim",
                              {"code":pending["code"], "name":"Computer"})[1]
        request = {"device_id":device["device_id"], "conversation_id":self.conversation_id,
                   "prompt":"Draft a plan"}
        queued = self.request("POST", "/api/v2/companion/jobs", request)[1]["job"]
        self.assertEqual(self.request("POST", f"/api/v2/companion/jobs/{queued['id']}/cancel", {})[1]["job"]["state"],
                         "cancelled")
        self.assertEqual(self.request("POST", f"/api/v2/companion/device/jobs/{queued['id']}/claim",
                                      {}, token=device["token"])[0], 409)
        running = self.request("POST", "/api/v2/companion/jobs", request)[1]["job"]
        grant = self.request("POST", f"/api/v2/companion/device/jobs/{running['id']}/claim",
                             {}, token=device["token"])[1]["source_grant_token"]
        self.assertIsNotNone(agent_tokens.verify(grant))
        self.assertEqual(self.request("POST", f"/api/v2/companion/jobs/{running['id']}/cancel", {})[1]["job"]["state"],
                         "cancelled")
        self.assertIsNone(agent_tokens.verify(grant))

    def test_result_requires_server_recorded_read_and_exact_quote(self):
        pending = self.request("POST", "/api/v2/companion/pair/request", {})[1]
        device = self.request("POST", "/api/v2/companion/pair/claim",
                              {"code":pending["code"], "name":"Computer"})[1]
        made = self.request("POST", "/api/v2/companion/jobs", {
            "device_id":device["device_id"], "conversation_id":self.conversation_id,
            "prompt":"Draft a restore plan"})[1]["job"]
        grant = self.request("POST",f"/api/v2/companion/device/jobs/{made['id']}/claim",
                             {},token=device["token"])[1]["source_grant_token"]
        result = {"source_message":0,"source_quote":"We decided to rehearse a restore before launch.",
                  "output":"Draft plan: We decided to rehearse a restore before launch."}
        complete = f"/api/v2/companion/device/jobs/{made['id']}/complete"
        self.assertEqual(self.request("POST",complete,result,token=device["token"])[0],400)
        self.assertEqual(self.request("POST","/mcp",{"jsonrpc":"2.0","id":1,"method":"tools/call",
            "params":{"name":"search_archive","arguments":{"query":"restore"}}},token=grant)[0],403)
        self.assertEqual(self.request("POST","/mcp",{"jsonrpc":"2.0","id":2,"method":"tools/call",
            "params":{"name":"read_conversation","arguments":{"conversation_id":"other"}}},token=grant)[0],403)
        read_request={"jsonrpc":"2.0","id":3,"method":"tools/call",
            "params":{"name":"read_conversation","arguments":{"conversation_id":self.conversation_id}}}
        with patch.object(server,"COMPANION_API_ENABLED",False):
            self.assertEqual(self.request("POST","/mcp",read_request,token=grant)[0],403)
        self.assertEqual(self.request("POST","/mcp",read_request,token=grant)[0],403)
        permission_path=f"/api/v2/companion/device/jobs/{made['id']}/permission"
        card={"requestId":"request-0000000001","requestType":"permission",
              "title":"Read selected source","subtitle":json.dumps({"conversation_id":self.conversation_id}),
              "tool_name":"seedreflections_read_conversation"}
        status, pause=self.request("POST",permission_path,{"card":card},token=device["token"])
        self.assertEqual(status,200)
        respond_path=f"/api/v2/companion/jobs/{made['id']}/respond"
        denied={"request_id":card["requestId"],"behavior":"deny","generation":pause["job"]["generation"]}
        self.assertEqual(self.request("POST",respond_path,denied)[0],200)
        self.assertEqual(self.request("POST","/mcp",read_request,token=grant)[0],403)
        card={**card,"requestId":"request-0000000002"}
        pause=self.request("POST",permission_path,{"card":card},token=device["token"])[1]
        self.assertEqual(self.request("POST",respond_path,denied)[0],409)
        allowed={"request_id":card["requestId"],"behavior":"allow","generation":pause["job"]["generation"]}
        self.assertEqual(self.request("POST",respond_path,allowed)[0],200)
        self.assertEqual(self.request("POST",respond_path,allowed)[0],409)
        status, read = self.request("POST","/mcp",read_request,token=grant)
        self.assertEqual(status,200)
        self.assertIn("rehearse a restore",read["result"]["content"][0]["text"])
        self.assertTrue(companion_jobs.was_read("local",made["id"],0))
        self.assertEqual(self.request("POST","/mcp",read_request,token=grant)[0],403)
        self.assertEqual(self.request("POST",complete,{**result,"source_quote":"An invented source passage"},
                                      token=device["token"])[0],400)
        self.assertEqual(self.request("POST",complete,{**result,"source_message":1},token=device["token"])[0],400)
        self.assertEqual(self.request("POST",complete,{**result,"source_title":"Other conversation"},
                                      token=device["token"])[0],400)
        status, saved = self.request("POST",complete,result,token=device["token"])
        self.assertEqual(status,200)
        self.assertEqual(saved["job"]["state"],"completed")
        self.assertEqual(saved["evidence_status"],"quote_matched")
        self.assertEqual(saved["job"]["draft_text"],result["output"])
        self.assertIsNone(agent_tokens.verify(grant))
        self.assertEqual(self.request("POST",complete,result,token=device["token"])[0],409)
        save_path=f"/api/v2/companion/jobs/{made['id']}/save-draft"
        self.assertEqual(self.request("POST",save_path,{"type":"invalid"})[0],400)
        status, reviewable=self.request("POST",save_path,{"title":"Restore rehearsal","type":"plan"})
        self.assertEqual(status,201)
        self.assertEqual(reviewable["artifact"]["status"],"draft")
        self.assertEqual(reviewable["artifact"]["source_refs"][0]["message"],0)
        self.assertEqual(reviewable["artifact"]["evidence_status"],"quote_matched")
        self.assertEqual(reviewable["job"]["artifact_id"],reviewable["artifact"]["artifact_id"])
        repeat=self.request("POST",save_path,{"title":"Different title"})
        self.assertEqual(repeat[0],200)
        self.assertEqual(repeat[1]["artifact"]["title"],"Restore rehearsal")
        artifacts=self.request("GET","/api/v2/artifacts")[1]["artifacts"]
        self.assertEqual(sum(item["artifact_id"]==reviewable["artifact"]["artifact_id"] for item in artifacts),1)

    def test_expired_grant_marks_crashed_job_and_blocks_result(self):
        pending=self.request("POST","/api/v2/companion/pair/request",{})[1]
        device=self.request("POST","/api/v2/companion/pair/claim",
                            {"code":pending["code"],"name":"Computer"})[1]
        made=self.request("POST","/api/v2/companion/jobs",{
            "device_id":device["device_id"],"conversation_id":self.conversation_id,
            "prompt":"Make a plan"})[1]["job"]
        claimed=self.request("POST",f"/api/v2/companion/device/jobs/{made['id']}/claim",
                             {},token=device["token"])[1]
        with sqlite3.connect(companion_jobs.DB_PATH) as db:
            db.execute("UPDATE companion_jobs SET grant_expires_at='2000-01-01T00:00:00Z' WHERE id=?",(made["id"],))
        status,detail=self.request("GET",f"/api/v2/companion/jobs/{made['id']}")
        self.assertEqual(status,200)
        self.assertEqual(detail["job"]["state"],"expired")
        self.assertIsNone(agent_tokens.verify(claimed["source_grant_token"]))
        self.assertEqual(self.request("POST",f"/api/v2/companion/device/jobs/{made['id']}/complete",
                          {"source_message":0,"source_quote":"We decided to rehearse a restore before launch.",
                           "output":"We decided to rehearse a restore before launch."},token=device["token"])[0],409)


class HostedCompanionRouteTests(unittest.TestCase):
    def test_other_account_cannot_use_device_or_read_job(self):
        runtime = UnifiedRuntime("hosted", {"SEED_REFLECTIONS_COMPANION_ENABLED":"1"})
        try:
            _, alice = runtime.request("POST", "/api/v2/auth/signup", {
                "name":"Alice", "email":"alice@example.com", "password":"alice-password-123"})
            _, bob = runtime.request("POST", "/api/v2/auth/signup", {
                "name":"Bob", "email":"bob@example.com", "password":"bob-password-123"})
            a, b = alice["access_token"], bob["access_token"]
            runtime.request("POST", "/api/v2/imports", {"filename":"a.json", "data":[{
                "id":"a-source", "title":"Alice private source", "messages":[{
                    "id":"a-message", "role":"user", "content":"Keep this private"}]}]}, token=a)
            _, archive = runtime.request("GET", "/api/v2/conversations", token=a)
            source_id = archive["conversations"][0]["id"]
            _, pending = runtime.request("POST", "/api/v2/companion/pair/request", {}, token=a)
            _, device = runtime.request("POST", "/api/v2/companion/pair/claim", {
                "code":pending["code"], "name":"Alice computer"})
            request = {"device_id":device["device_id"], "conversation_id":source_id, "prompt":"Draft a plan"}
            self.assertEqual(runtime.request("POST", "/api/v2/companion/jobs", request, token=b)[0], 404)
            status, made = runtime.request("POST", "/api/v2/companion/jobs", request, token=a)
            self.assertEqual(status, 201)
            self.assertEqual(runtime.request("GET", "/api/v2/companion/jobs/"+made["job"]["id"], token=b)[0], 404)
            self.assertEqual(runtime.request("GET", "/api/v2/companion/jobs", token=b)[1]["jobs"], [])
            self.assertEqual(len(runtime.request("GET", "/api/v2/companion/jobs", token=a)[1]["jobs"]), 1)
        finally:
            runtime.close()


if __name__ == "__main__":
    unittest.main()
