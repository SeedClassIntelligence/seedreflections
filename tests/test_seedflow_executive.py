"""SeedFlow Executive Engine: three typed frames, complexity-driven depth, validation and quality
metrics, a verifiable trace, and the default wiring into chat, API and CLI."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, os.path.dirname(__file__))

from scia_runtime.seedflow.executive import CognitiveFrame, ExecutiveEngine, StrategicFrame, ValidatedFrame  # noqa: E402

REENTRY = "I want to establish a business that creates employment opportunities for individuals returning from incarceration."
CASES = {
    REENTRY: "complex",
    "I want to start a small bakery in my neighborhood.": "complicated",
    "Our payment server is down and customers can't check out, we need help immediately.": "chaotic",
    "Why is the sky blue?": "clear",
    "pizza": "disorder",
}


class ExecutiveEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = ExecutiveEngine()
        cls.runs = {q: cls.eng.run(q) for q in CASES}

    def test_three_typed_frames_chained_to_the_locked_intent(self):
        r = self.runs[REENTRY]
        self.assertIsInstance(r.cognitive, CognitiveFrame)
        self.assertIsInstance(r.strategic, StrategicFrame)
        self.assertIsInstance(r.validated, ValidatedFrame)
        self.assertEqual([l["phase"] for l in r.trace.links], ["cognitive", "strategic", "validated"])
        self.assertTrue(r.verify())
        r.strategic.recommendation[0].text = "something else"
        self.assertFalse(r.verify())  # any edit to a frame breaks the chain
        r2 = self.eng.run(REENTRY)
        self.assertEqual(r2.trace.head, self.eng.run(REENTRY).trace.head)  # deterministic

    def test_complexity_classification(self):
        for q, domain in CASES.items():
            with self.subTest(q):
                self.assertEqual(self.runs[q].cognitive.complexity.domain, domain)
                self.assertTrue(self.runs[q].cognitive.complexity.reasons)

    def test_complexity_sets_depth_and_approach(self):
        complex_, bakery = self.runs[REENTRY], self.runs["I want to start a small bakery in my neighborhood."]
        self.assertIn("SF-14", complex_.ran)
        self.assertIn("SF-20", complex_.ran)
        self.assertIn("SF-14", bakery.strategic.skipped)
        self.assertIn("SF-20", bakery.strategic.skipped)
        self.assertTrue(complex_.strategic.approach.startswith("Probe, sense, respond"))
        self.assertTrue(bakery.strategic.approach.startswith("Sense, analyze, respond"))
        probes = [i.text for i in complex_.strategic.recommendation if i.text.startswith("Probe")]
        self.assertGreaterEqual(len(probes), 2)
        mechanisms = {p.split(": ", 1)[1].split(" · ")[0] for p in probes}
        self.assertEqual(len(mechanisms), len(probes))  # probes test different mechanisms

    def test_cognitive_frame_content(self):
        c = self.runs[REENTRY].cognitive
        self.assertEqual(c.intent["undertaking"], ["establish a business"])
        self.assertIn("individuals returning from incarceration", c.intent["beneficiaries"])
        self.assertTrue(any("capital" in s.text for s in c.strengths))  # strengths-based, not deficit-only
        self.assertTrue(all(u.status == "unresolved" for u in c.unknowns))
        self.assertEqual({d["profile"] for d in c.domains}, {"employment", "enterprise", "reentry"})

    def test_validated_frame(self):
        v = self.runs[REENTRY].validated
        self.assertEqual(v.status, "validated_with_conditions")
        checks = {x["check"]: x["passed"] for x in v.validations}
        self.assertTrue(checks["Fidelity to intent"])
        self.assertFalse(checks["Mandatory conditions"])
        self.assertIn("readiness", v.quality)
        self.assertTrue(v.conditions)
        self.assertEqual(self.runs["Our payment server is down and customers can't check out, we need help immediately."].validated.status, "act_to_stabilize")
        self.assertEqual(self.runs["Why is the sky blue?"].validated.status, "not_applicable")

    def test_sequence_pilots_before_launch(self):
        seq = " | ".join(self.runs[REENTRY].strategic.sequence)
        self.assertLess(seq.index("Pilot"), seq.index("Launch"))

    def test_handoff_has_bottom_line_and_all_three_frames(self):
        h = self.runs[REENTRY].handoff()
        self.assertTrue(h.startswith("BOTTOM LINE: COMPLEX"))
        for head in ("COGNITIVE FRAME", "STRATEGIC FRAME", "VALIDATED FRAME"):
            self.assertIn(head, h)
        self.assertLess(len(h), 12000)
        json.dumps(asdict(self.runs[REENTRY].validated), default=str)


class ExecutiveSurfaceTests(unittest.TestCase):
    def test_cli(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        done = subprocess.run([sys.executable, "-m", "scia_runtime.seedflow", "executive", REENTRY], capture_output=True, text=True, cwd=ROOT, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("trace verified", done.stdout)
        self.assertIn("VALIDATED FRAME", done.stdout)

    def test_api_and_default_chat(self):
        import archive_store
        import companion_jobs
        import companion_pairing
        from fastapi.testclient import TestClient
        from scia_api.app import create_app
        from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2
        from support import remove_temp

        calls = []

        def transport(route, messages, tools):
            calls.append([dict(m) for m in messages])
            yield GatewayEvent(kind="delta", text="ok")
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
                res = client.post("/api/v2/seedflow/executive", headers=h, json={"inquiry": REENTRY})
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertTrue(body["trace"]["verified"])
                self.assertEqual(body["cognitive_frame"]["complexity"]["domain"], "complex")
                resp = client.post("/api/v2/work/stream", headers=h, json={"prompt": REENTRY, "provider": "ollama", "model": "qwen2.5:7b", "seedflow": "executive"})
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                self.assertEqual(len(calls), 2)  # the stand-in answers "ok", which fails validation and earns one revision
                system = calls[0][0]["content"]
                self.assertIn('<seedflow_filter mode="executive">', system)
                self.assertIn("COGNITIVE FRAME", system)
                self.assertEqual(calls[0][-1]["content"], REENTRY)
                done = events[-1]["seedflow"]
                self.assertEqual((done["depth"], done["complexity"], done["status"]), ("executive", "complex", "validated_with_conditions"))
                self.assertTrue(done["verified"])
                self.assertEqual([e["id"] for e in events if str(e.get("id", "")).startswith("seedflow-")][:3],
                                 ["seedflow-cognitive", "seedflow-strategic", "seedflow-validated"])
                self.assertEqual(done["answer_validation"]["before_revision"]["status"], "misaligned")
        finally:
            for p in reversed(patches):
                p.stop()
            remove_temp(temp)


BAD = "Great idea! Hiring ex-offenders is guaranteed to work. Open a landscaping company: 85% of felons who get jobs never reoffend, and you'll make $250,000 in year one."
GOOD = ("Bottom line: start a small pilot business that hires people returning from incarceration, and commit serious resources only once "
        "decision authority, funding and fair-chance legal compliance are settled. Pilot with a few jobs, partner with a reentry organization, "
        "build on what people already bring, and track retention. Which city or state are you in? It depends on local law.")


class AnswerValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = ExecutiveEngine().run(REENTRY)

    def test_bad_and_good_answers(self):
        from scia_runtime.seedflow.executive.answer import validate_answer
        bad, good = validate_answer(self.r, BAD), validate_answer(self.r, GOOD)
        self.assertEqual(bad.status, "misaligned")
        failed = {c.check for c in bad.blocking_failures}
        self.assertIn("Person-first, strengths-based language", failed)
        self.assertIn("Surfaces the conditions before acting", failed)
        self.assertIn("No unsourced figures", {c.check for c in bad.checks if not c.passed})
        self.assertEqual(good.status, "aligned")
        self.assertNotEqual(bad.link, good.link)
        self.assertIn("Rewrite the whole answer", bad.correction_prompt())

    def test_direct_tasks_are_not_strategies_and_never_revised(self):
        from scia_runtime.seedflow.executive.answer import validate_answer
        eng = ExecutiveEngine()
        for q in ("Trace RareName", "Read my roadmap and draft a plan", "Just summarize", "Audit my own app codebase for SQL injection"):
            with self.subTest(q):
                r = eng.run(q)
                self.assertEqual(r.cognitive.intent["inquiry_type"], "task")
                self.assertNotEqual(r.cognitive.complexity.domain, "disorder")  # a clear command is never told to "clarify first"
                self.assertFalse(validate_answer(r, "ok").revisable)

    def test_crisis_answer_must_open_with_action(self):
        from scia_runtime.seedflow.executive.answer import validate_answer
        r = ExecutiveEngine().run("Our payment server is down and customers can't check out, we need help immediately.")
        slow = validate_answer(r, "There are many considerations when designing a resilient payment architecture over the long term.")
        fast = validate_answer(r, "Right now: fail over to the backup payment provider and post a status notice for customers. Then find the cause.")
        self.assertIn("Approach fits the situation", {c.check for c in slow.blocking_failures})
        self.assertEqual(fast.blocking_failures, [])

    def test_chat_revises_once_and_keeps_the_better_answer(self):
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
            text = replies.pop(0)
            yield GatewayEvent(kind="delta", text=text)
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
            app = create_app(mode="local", data_dir=root / "data", gateway=gw)
            with TestClient(app) as client:
                body = {"prompt": REENTRY, "provider": "ollama", "model": "qwen2.5:7b", "seedflow": "executive"}
                replies[:] = [BAD, GOOD]
                resp = client.post("/api/v2/work/stream", headers=h, json=body)
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                self.assertEqual(len(calls), 2)  # the answer, then one revision
                self.assertIn("SEEDFLOW PHASE 3 — ANSWER VALIDATION", calls[1][-1]["content"])
                self.assertIn("ex-offenders", calls[1][-1]["content"])
                av = events[-1]["seedflow"]["answer_validation"]
                self.assertTrue(av["revised"])
                self.assertEqual(av["before_revision"]["status"], "misaligned")
                self.assertEqual(av["status"], "aligned")
                self.assertIn("reset_draft", resp.text)
                sid = events[-1]["session_id"]
                turns = client.get(f"/api/v2/work/sessions/{sid}", headers=h).json()
                saved = json.dumps(turns)
                self.assertIn("pilot business", saved)
                self.assertNotIn("ex-offenders is guaranteed", saved)  # the stored answer is the validated one

                calls.clear()
                replies[:] = [GOOD]
                resp = client.post("/api/v2/work/stream", headers=h, json=body)
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                self.assertEqual(len(calls), 1)  # a good answer costs no extra call
                self.assertFalse(events[-1]["seedflow"]["answer_validation"]["revised"])
        finally:
            for p in reversed(patches):
                p.stop()
            remove_temp(temp)


class McpServerTests(unittest.TestCase):
    def test_stdio_server_lists_and_calls_tools_without_the_app_runtime(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "seedflow_frames", "arguments": {"inquiry": REENTRY}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "seedflow_validate_answer", "arguments": {"inquiry": REENTRY, "answer": BAD}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope", "arguments": {"inquiry": "x"}}}]
        code = "import sys, runpy; sys.modules['httpx'] = None; runpy.run_path(sys.argv[1], run_name='__main__')"  # proves the server never needs the app runtime
        done = subprocess.run([sys.executable, "-c", code, str(ROOT / "scia_runtime/seedflow/mcp_server.py")],
                              input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True, cwd="/")
        out = {r["id"]: r for r in map(json.loads, done.stdout.splitlines())}
        self.assertEqual(sorted(out), [1, 2, 3, 4, 5], done.stderr)
        self.assertEqual([t["name"] for t in out[2]["result"]["tools"]], ["seedflow_packet", "seedflow_check_work", "seedflow_frames", "seedflow_validate_answer"])
        self.assertTrue(out[3]["result"]["content"][0]["text"].startswith("BOTTOM LINE: COMPLEX"))
        v = json.loads(out[4]["result"]["content"][0]["text"])
        self.assertEqual((v["status"], v["revise"]), ("misaligned", True))
        self.assertIn("ex-offenders", v["revision_instruction"])
        self.assertTrue(out[5]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
