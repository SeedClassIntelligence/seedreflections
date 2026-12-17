"""SeedFlow's purpose: what the person clarified in the conversation survives into the work.

Phase 1 understands the packet, Phase 2 consolidates the intent, Phase 3 checks it against the conversation,
and check_output() verifies the finished work honored it."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, os.path.dirname(__file__))

from scia_runtime.seedflow.packet import build_packet, check_output  # noqa: E402

ABCD = [
    {"role": "user", "content": "I want A, B, C, and D."},
    {"role": "assistant", "content": "Before I start: which of these do you need today? Should I change anything about D? Any constraints on the files?"},
    {"role": "user", "content": "A and B are for today. C is an option I want to discuss. Leave D alone, and keep all original filenames."},
]
CODE = [
    {"role": "user", "content": "Can you fix the login bug, add dark mode, update the README, and refactor the payments module?"},
    {"role": "assistant", "content": "Sure. Should I do all four now? I could also add unit tests for the login flow. Do you want the refactor to change the public API?"},
    {"role": "user", "content": "Fix the login bug and add dark mode today. The README can wait until next week. Don't touch the payments module. Yes, add the tests too. Don't rename any files."},
]
PAGES = [
    {"role": "user", "content": "I need three things: a landing page, a pricing page, and a contact form."},
    {"role": "assistant", "content": "Got it. Which one should I build first? Should the contact form send email?"},
    {"role": "user", "content": "Do the first one now. The pricing page we should talk about. Actually, skip the contact form for now."},
]
LETTER = [
    {"role": "user", "content": "Write a cover letter for the program manager job."},
    {"role": "assistant", "content": "Happy to. I could also rewrite your resume to match. What tone do you want?"},
    {"role": "user", "content": "Keep it warm and professional. Under one page."},
]


def statuses(p):
    return {i.text: i.status for i in p.items if i.confirmed}


class PacketTests(unittest.TestCase):
    def test_the_abcd_example(self):
        p = build_packet(ABCD)
        self.assertEqual(statuses(p), {"A": "today", "B": "today", "C": "discuss", "D": "excluded"})
        self.assertEqual([c.text for c in p.constraints], ["Keep all original filenames"])
        self.assertEqual(p.statement, "Do A and B today; discuss C (talk it through; do not act on it); leave D alone, and throughout: Keep all original filenames.")
        self.assertTrue(all(q.answered for q in p.questions))
        self.assertEqual(p.readiness, "ready")
        self.assertTrue(p.verify())
        for i in p.items:  # every status cites the person's own words
            self.assertEqual(p.turns[i.status_quote.turn - 1].role, "user")
            self.assertIn(i.status_quote.text, p.turns[i.status_quote.turn - 1].text)

    def test_work_that_breaks_the_clarifications_is_caught(self):
        p = build_packet(ABCD)
        bad = check_output(p, "I've done A and B today. I've also implemented C. I renamed the files to a cleaner scheme and updated D while I was there.")
        kinds = {v.kind for v in bad.violations}
        self.assertEqual(bad.status, "violated")
        self.assertEqual(kinds, {"discussion treated as assignment", "excluded item acted on", "constraint broken"})
        good = check_output(p, "A and B are done for today, with all original filenames kept. On C: here are the options we could discuss, let me know your thoughts. D was left alone.")
        self.assertEqual(good.status, "honored")
        partial = check_output(p, "A is done.")
        self.assertEqual([v.item for v in partial.blocking], ["B"])
        renamed = check_output(p, "A and B done.", changes=[{"op": "rename", "from": "report.txt", "to": "report_final.txt"}])
        self.assertIn("constraint broken", {v.kind for v in renamed.violations})

    def test_named_items_deferral_exclusion_and_a_confirmed_suggestion(self):
        p = build_packet(CODE)
        self.assertEqual(statuses(p), {"fix the login bug": "today", "add dark mode": "today", "update the README": "deferred",
                                       "refactor the payments module": "excluded", "add unit tests for the login flow": "requested"})
        self.assertEqual([c.text for c in p.constraints], ["Don't rename any files"])
        self.assertTrue(all(q.answered for q in p.questions))  # "all four now?" answered by statuses; the refactor question is moot
        out = check_output(p, "I fixed the login bug and added dark mode. I also refactored the payments module.")
        self.assertEqual({(v.kind, v.item) for v in out.blocking},
                         {("missing", "add unit tests for the login flow"), ("excluded item acted on", "refactor the payments module")})

    def test_ordinals_corrections_and_discussion(self):
        p = build_packet(PAGES)
        self.assertEqual(statuses(p), {"landing page": "today", "pricing page": "discuss", "contact form": "deferred"})
        bad = check_output(p, "Here is the landing page. I also built the contact form with email delivery.")
        self.assertEqual([(v.kind, v.item) for v in bad.blocking], [("deferred item acted on", "contact form")])
        self.assertEqual(check_output(p, "The landing page is built. On the pricing page, here are two options to discuss. The contact form is on hold for later.").status, "honored")

    def test_an_unconfirmed_suggestion_never_becomes_the_intent(self):
        p = build_packet(LETTER)
        sug = [i for i in p.items if i.by_assistant]
        self.assertEqual(len(sug), 1)
        self.assertFalse(sug[0].confirmed)
        self.assertNotIn("resume", p.statement)
        self.assertEqual({c.text for c in p.constraints}, {"Keep it warm and professional", "Under one page"})
        out = check_output(p, "Here is your cover letter for the program manager job. I've also rewritten your resume to match.")
        self.assertEqual([v.kind for v in out.blocking], ["unconfirmed suggestion acted on"])

    def test_contradiction_in_one_message_blocks(self):
        p = build_packet([{"role": "user", "content": "Please update the logo and the footer."},
                          {"role": "assistant", "content": "Which should I do?"},
                          {"role": "user", "content": "Do the logo today and leave the logo alone."}])
        self.assertEqual(p.readiness, "needs_clarification")
        self.assertIn("contradiction", {f.kind for f in p.blocking})

    def test_later_answer_overrides_earlier(self):
        p = build_packet([{"role": "user", "content": "Update the logo and the footer."},
                          {"role": "assistant", "content": "Today?"},
                          {"role": "user", "content": "The footer is for today."},
                          {"role": "assistant", "content": "Starting."},
                          {"role": "user", "content": "Actually, hold off on the footer."}])
        self.assertEqual(statuses(p), {"Update the logo": "requested", "Update the footer": "deferred"})
        self.assertTrue(any(f.kind == "override" for f in p.flags))


class PacketSurfaceTests(unittest.TestCase):
    def test_cli_and_mcp(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(ABCD, fh)
        done = subprocess.run([sys.executable, "-m", "scia_runtime.seedflow", "packet", fh.name, "--check", "I implemented C."],
                              capture_output=True, text=True, cwd=ROOT, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("[Discuss only (do not act on it)] C", done.stdout)
        self.assertIn("CHECK: violated", done.stdout)
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "seedflow_packet", "arguments": {"conversation": ABCD}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "seedflow_check_work", "arguments": {"conversation": ABCD, "output": "Done A and B, implemented C, updated D."}}}]
        code = "import sys, runpy; sys.modules['httpx'] = None; runpy.run_path(sys.argv[1], run_name='__main__')"
        res = subprocess.run([sys.executable, "-c", code, str(ROOT / "scia_runtime/seedflow/mcp_server.py")],
                             input="\n".join(map(json.dumps, msgs)) + "\n", capture_output=True, text=True, cwd="/")
        out = {r["id"]: r for r in map(json.loads, res.stdout.splitlines())}
        self.assertIn("Do A and B today", out[2]["result"]["content"][0]["text"])
        chk = json.loads(out[3]["result"]["content"][0]["text"])
        self.assertEqual(chk["status"], "violated")
        self.assertIn("SEEDFLOW CHECK", chk["correction"])

    def test_chat_route_uses_the_whole_session_and_checks_the_answer(self):
        import archive_store
        import companion_jobs
        import companion_pairing
        from fastapi.testclient import TestClient
        from scia_api.app import create_app
        from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2
        from support import remove_temp

        calls, replies = [], []

        def transport(route, messages, tools):
            calls.append([dict(m) for m in messages])
            yield GatewayEvent(kind="delta", text=replies.pop(0))
            yield GatewayEvent(kind="done", prompt_tokens=5, completion_tokens=1)

        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        patches = [patch.object(archive_store, "DB_PATH", root / "a.db"), patch.object(companion_jobs, "DB_PATH", root / "j.db"),
                   patch.object(companion_pairing, "DB_PATH", root / "p.db")]
        for p in patches:
            p.start()
        try:
            gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: False, transport_fn=transport)
            h = {"Host": "127.0.0.1:8476", "Origin": "http://127.0.0.1:8476"}
            with TestClient(create_app(mode="local", data_dir=root / "data", gateway=gw)) as client:
                base = {"provider": "ollama", "model": "qwen2.5:7b"}
                replies[:] = ["Before I start: which of these do you need today? Should I change anything about D? Any constraints on the files?"]
                r1 = client.post("/api/v2/work/stream", headers=h, json={**base, "prompt": "I want A, B, C, and D."})
                sid = [json.loads(l[6:]) for l in r1.text.splitlines() if l.startswith("data: ")][-1]["session_id"]
                calls.clear()
                replies[:] = ["I've done A and B today. I've also implemented C. I renamed the files and updated D.",
                              "A and B are done for today, with all original filenames kept. On C: here are the options we could discuss. D was left alone."]
                r2 = client.post("/api/v2/work/stream", headers=h, json={**base, "session_id": sid,
                                 "prompt": "A and B are for today. C is an option I want to discuss. Leave D alone, and keep all original filenames."})
                events = [json.loads(l[6:]) for l in r2.text.splitlines() if l.startswith("data: ")]
                system = calls[0][0]["content"]
                self.assertIn("<seedflow_packet>", system)
                self.assertIn("Do A and B today; discuss C", system)  # built from the whole session, not the last message
                sf = events[-1]["seedflow"]
                self.assertEqual(sf["depth"], "packet")
                self.assertEqual({i["text"]: i["status"] for i in sf["items"]}, {"A": "today", "B": "today", "C": "discuss", "D": "excluded"})
                self.assertEqual(len(calls), 2)  # the answer broke three clarifications and earned one revision
                self.assertIn("SEEDFLOW CHECK", calls[1][-1]["content"])
                self.assertEqual(sf["output_check"]["status"], "honored")
                self.assertEqual(sf["output_check"]["before_revision"]["status"], "violated")
                saved = json.dumps(client.get(f"/api/v2/work/sessions/{sid}", headers=h).json())
                self.assertIn("D was left alone", saved)
                self.assertNotIn("implemented C", saved)
        finally:
            for p in reversed(patches):
                p.stop()
            remove_temp(temp)


if __name__ == "__main__":
    unittest.main()
