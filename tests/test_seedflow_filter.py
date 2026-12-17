"""SeedFlow pre-model filter: registry fidelity to the spec, three-layer order, locked intent,
deterministic participation, hash-chained traceability, model-agnostic hand-off and API."""
from __future__ import annotations

import hashlib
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

from scia_runtime.seedflow import CognitiveHandoffPackage, SeedFlowFilter, filter_inquiry, load_registry  # noqa: E402

INQUIRY = "I want to establish a business that creates employment opportunities for individuals returning from incarceration."


class RegistryFidelityTests(unittest.TestCase):
    def setUp(self):
        self.reg = load_registry()

    def test_registry_is_current_with_the_spec(self):
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_seedflow_registry.py"), "--check"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_three_layers_hold_all_43_in_order(self):
        self.assertEqual(len(self.reg), 43)
        self.assertEqual([(p.name, len(p.methodologies)) for p in self.reg.phases],
                         [("Understand", 13), ("Reason", 17), ("Prepare", 13)])
        self.assertEqual([m.id for p in self.reg.phases for m in p.methodologies], [f"SF-{n:02d}" for n in range(1, 44)])

    def test_every_methodology_has_its_organs(self):
        for m in self.reg:
            with self.subTest(m.id):
                self.assertTrue(m.responsibility)
                self.assertTrue(m.core_identity)
                self.assertGreaterEqual(len(m.operations), 10)
                self.assertGreaterEqual(len(m.reflexive_examinations), 9)
                self.assertGreaterEqual(len(m.reasoning_mechanisms), 10)
                self.assertEqual(len(m.raw["correlated_methodologies"]), 42)

    def test_entries_cite_the_spec_verbatim(self):
        for phase in self.reg.data["phases"]:
            path = ROOT / phase["source"]["file"]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), phase["source"]["sha256"])
        m = self.reg.get("SF-01")
        lines = (ROOT / m.source["file"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[m.source["lines"][0] - 2], "### SF-01 — Deep Intent Mapping")
        self.assertEqual(m.operations[0]["operation"], "Intent preservation")
        self.assertEqual(m.reflexive_examinations[0], {"examination": "Fidelity examination", "deficiency": "Has the original intent been altered?"})
        self.assertEqual(self.reg.get(31).name, "Ethical Impact Assessment")
        self.assertEqual(self.reg.get("43").name, "Failure Mode Analysis")


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.f = SeedFlowFilter()

    def test_compile_is_model_free_complete_and_verifiable(self):
        out = self.f.compile(INQUIRY)
        self.assertTrue(out.complete)
        self.assertTrue(out.verify())
        msgs = out.to_messages()
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])
        sys_text = msgs[0]["content"]
        positions = [sys_text.index(f"LAYER {n} —") for n in (1, 2, 3)]
        self.assertEqual(positions, sorted(positions))
        for n in range(1, 44):
            self.assertIn(f"SF-{n:02d} —", sys_text)
        self.assertIn(INQUIRY, msgs[1]["content"])

    def test_depths_grow(self):
        sizes = [len(self.f.protocol(d)) for d in ("lean", "standard", "full")]
        self.assertEqual(sizes, sorted(sizes))
        with self.assertRaises(ValueError):
            self.f.protocol("deep")

    def test_run_passes_every_methodology_in_order_carrying_substance(self):
        seen = []

        def examiner(prompt):
            sf = prompt.split("· ", 1)[1].split(" ", 1)[0]
            seen.append((sf, "SUBSTANCE ESTABLISHED" in prompt, prompt))
            return f"CONFIRMED\n- substance from {sf}\nINFERRED\n- none\nUNRESOLVED\n- none\nREFLEXIVE FINDINGS\n- none"

        out = self.f.run(INQUIRY, examiner)
        self.assertEqual([s[0] for s in seen], [f"SF-{n:02d}" for n in range(1, 44)])
        self.assertIn("substance from SF-01", seen[1][2])
        self.assertIn("substance from SF-42", seen[42][2])
        self.assertTrue(out.complete and out.verify())
        user = out.to_messages()[1]["content"]
        self.assertIn("=== LAYER 3 ===", user)
        self.assertIn("substance from SF-43", user)

    def test_failures_are_preserved_as_limitations_never_skipped(self):
        def examiner(prompt):
            head = prompt.splitlines()[0]
            if "· SF-16 " in head:
                raise TimeoutError("model timed out")
            if "· SF-34 " in head:
                return "   "
            return "CONFIRMED\n- ok"

        out = self.f.run(INQUIRY, examiner)
        self.assertEqual(len(out.records), 43)
        self.assertEqual([r.id for r in out.limitations], ["SF-16", "SF-34"])
        self.assertFalse(out.complete)
        self.assertTrue(out.verify())
        self.assertIn("SF-16 Risk Assessment", out.to_messages()[0]["content"])

    def test_tampering_breaks_the_chain(self):
        out = self.f.run(INQUIRY, lambda p: "CONFIRMED\n- ok")
        out.records[20].output = "rewritten after the fact"
        self.assertFalse(out.verify())

    def test_locked_intent_is_immutable_and_bound_to_every_record(self):
        pkg = CognitiveHandoffPackage.build(INQUIRY, locked_intent="Create employment for returning citizens",
                                            constraints=["No displacement of existing residents"], context={"city": "Las Vegas"})
        with self.assertRaises(Exception):
            pkg.locked_intent = "something else"
        out = self.f.run(pkg, lambda p: "CONFIRMED\n- ok")
        self.assertEqual({r.intent_digest for r in out.records}, {pkg.intent_digest})
        rendered = out.to_messages()[1]["content"]
        self.assertIn("Create employment for returning citizens", rendered)
        self.assertIn("No displacement of existing residents", rendered)
        with self.assertRaises(ValueError):
            CognitiveHandoffPackage.build("   ")

    def test_phase_granularity_uses_three_calls_and_splits_by_methodology(self):
        calls = []

        def examiner(prompt):
            calls.append(prompt)
            ids = [line.split(" — ")[0] for line in prompt.splitlines() if line.startswith("SF-") and " — " in line]
            return "\n".join(f"### {i}\nCONFIRMED\n- layer finding for {i}" for i in ids if i != "SF-22")

        out = self.f.run(INQUIRY, examiner, granularity="phase")
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(out.records), 43)
        self.assertEqual([r.id for r in out.limitations], ["SF-22"])
        self.assertIn("layer finding for SF-13", out.records[12].output)
        self.assertTrue(out.verify())

    def test_one_call_entry(self):
        self.assertEqual(filter_inquiry(INQUIRY).mode, "compiled")
        self.assertEqual(filter_inquiry(INQUIRY, lambda p: "ok", granularity="phase").mode, "examined")


class CliTests(unittest.TestCase):
    def test_cli_compile_and_run_with_any_command(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        done = subprocess.run([sys.executable, "-m", "scia_runtime.seedflow", "compile", INQUIRY, "--json"],
                              capture_output=True, text=True, cwd=ROOT, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["verified"])
        echo = f'{sys.executable} -c "import sys; d=sys.stdin.read(); print(\'CONFIRMED - \' + str(len(d)))"'
        done = subprocess.run([sys.executable, "-m", "scia_runtime.seedflow", "run", INQUIRY, "--cmd", echo,
                               "--granularity", "phase", "--json"], capture_output=True, text=True, cwd=ROOT, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(json.loads(done.stdout)["records"]), 43)


class ApiTests(unittest.TestCase):
    def test_routes(self):
        import archive_store
        import companion_jobs
        import companion_pairing
        from fastapi.testclient import TestClient
        from scia_api.app import create_app
        from support import remove_temp

        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        patches = [patch.object(archive_store, "DB_PATH", root / "a.db"), patch.object(companion_jobs, "DB_PATH", root / "j.db"),
                   patch.object(companion_pairing, "DB_PATH", root / "p.db")]
        for p in patches:
            p.start()
        try:
            h = {"Host": "127.0.0.1:8476", "Origin": "http://127.0.0.1:8476"}
            with TestClient(create_app(mode="local", data_dir=root / "data")) as client:
                layers = client.get("/api/v2/seedflow/layers", headers=h)
                self.assertEqual(layers.status_code, 200, layers.text)
                self.assertEqual([len(l["methodologies"]) for l in layers.json()["layers"]], [13, 17, 13])
                self.assertEqual(client.get("/api/v2/seedflow/methodologies/SF-36", headers=h).json()["name"], "Traceability Setup")
                self.assertEqual(client.get("/api/v2/seedflow/methodologies/SF-99", headers=h).status_code, 404)
                res = client.post("/api/v2/seedflow/compile", headers=h, json={"inquiry": INQUIRY, "depth": "standard"})
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertTrue(body["complete"])
                self.assertEqual(len(body["records"]), 43)
                self.assertEqual(client.post("/api/v2/seedflow/compile", headers=h, json={"inquiry": INQUIRY, "depth": "x"}).status_code, 422)
        finally:
            for p in reversed(patches):
                p.stop()
            remove_temp(temp)


class ChatRouteTests(unittest.TestCase):
    """SeedFlow sits in front of /api/v2/work/stream by default and can be turned off per turn."""

    def test_chat_turn_is_filtered_by_default_and_can_opt_out(self):
        import archive_store
        import companion_jobs
        import companion_pairing
        from fastapi.testclient import TestClient
        from scia_api.app import create_app
        from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2
        from support import remove_temp

        seen: list[list[dict]] = []

        def transport(route, messages, tools):
            seen.append([dict(m) for m in messages])
            yield GatewayEvent(kind="delta", text="ok")
            yield GatewayEvent(kind="done", prompt_tokens=10, completion_tokens=2)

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
                base = {"prompt": INQUIRY, "provider": "ollama", "model": "qwen2.5:7b"}
                resp = client.post("/api/v2/work/stream", headers=h, json=base)  # no seedflow field: the default
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                self.assertEqual(events[-1]["seedflow"]["depth"], "executive")
                self.assertIn('<seedflow_filter mode="executive">', seen[0][0]["content"])
                # The filter itself adds no model call; the stand-in's "ok" fails answer validation and earns one revision.
                self.assertEqual(len(seen), 2)
                self.assertIn("ANSWER VALIDATION", seen[1][-1]["content"])
                resp = client.post("/api/v2/work/stream", headers=h, json={**base, "seedflow": "lean"})
                self.assertEqual(resp.status_code, 200, resp.text)
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                system = seen[-1][0]["content"]
                self.assertIn("<seedflow_filter>", system)
                for n in (1, 2, 3):
                    self.assertIn(f"LAYER {n} —", system)
                self.assertIn("SF-43 —", system)
                self.assertEqual(seen[-1][-1]["content"], INQUIRY)  # the inquiry itself is untouched
                done = events[-1]
                self.assertEqual(done["seedflow"]["methodologies"], 43)
                self.assertTrue(done["seedflow"]["verified"] and done["seedflow"]["complete"])
                self.assertEqual(done["seedflow"]["intent_digest"], CognitiveHandoffPackage.build(INQUIRY).intent_digest)
                self.assertTrue(any(e.get("id") == "seedflow" for e in events))

                resp = client.post("/api/v2/work/stream", headers=h, json={**base, "seedflow": "off"})
                self.assertEqual(resp.status_code, 200, resp.text)
                self.assertNotIn("<seedflow_filter>", seen[-1][0]["content"])
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                self.assertIsNone(events[-1]["seedflow"])

                self.assertEqual(client.post("/api/v2/work/stream", headers=h, json={**base, "seedflow": "full"}).status_code, 422)
        finally:
            for p in reversed(patches):
                p.stop()
            remove_temp(temp)


    def test_examined_mode_runs_three_layers_before_the_answer(self):
        import re as _re
        import archive_store
        import companion_jobs
        import companion_pairing
        from fastapi.testclient import TestClient
        from scia_api.app import create_app
        from scia_api.model_gateway_v2 import GatewayEvent, ModelGatewayV2
        from scia_runtime.seedflow.integration import EXAMINER_SYSTEM
        from support import remove_temp

        calls: list[list[dict]] = []
        skip_layer = {"n": 0}

        def transport(route, messages, tools):
            calls.append([dict(m) for m in messages])
            if messages[0]["content"] == EXAMINER_SYSTEM:
                prompt = messages[1]["content"]
                layer = int(_re.search(r"Layer (\d):", prompt).group(1))
                ids = _re.findall(r"^(SF-\d\d) — ", prompt, _re.M)
                if layer != skip_layer["n"]:
                    yield GatewayEvent(kind="delta", text="\n".join(f"### {i}\nCONFIRMED\n- finding {i}" for i in ids))
                yield GatewayEvent(kind="done", prompt_tokens=100, completion_tokens=50)
                return
            yield GatewayEvent(kind="delta", text="answer")
            yield GatewayEvent(kind="done", prompt_tokens=10, completion_tokens=2)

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
                body = {"prompt": INQUIRY, "provider": "ollama", "model": "qwen2.5:7b", "seedflow": "examined"}
                resp = client.post("/api/v2/work/stream", headers=h, json=body)
                self.assertEqual(resp.status_code, 200, resp.text)
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                exam = [c for c in calls if c[0]["content"] == EXAMINER_SYSTEM]
                self.assertEqual(len(exam), 3)  # one call per layer, in order
                self.assertIn("Layer 1: Understand", exam[0][1]["content"])
                self.assertIn("finding SF-13", exam[1][1]["content"])  # Layer 1 substance carried into Layer 2
                answer = [c for c in calls if c[0]["content"] != EXAMINER_SYSTEM][0]  # the first answering call (a revision may follow)
                self.assertIn('<seedflow_filter mode="examined">', answer[0]["content"])
                self.assertIn("finding SF-43", answer[0]["content"])
                self.assertEqual(answer[-1]["content"], INQUIRY)
                done = events[-1]["seedflow"]
                self.assertTrue(done["complete"] and done["verified"])
                self.assertEqual(done["limitations"], [])
                self.assertEqual(done["examination_usage"]["prompt_tokens"], 300)
                self.assertGreaterEqual(events[-1]["usage"]["prompt_tokens"], 310)
                steps = [e for e in events if str(e.get("id", "")).startswith("seedflow-layer-") and e.get("status") == "done"]
                self.assertEqual(len(steps), 3)

                # A layer that yields nothing is preserved as limitations, and the answer still runs.
                skip_layer["n"] = 2
                calls.clear()
                resp = client.post("/api/v2/work/stream", headers=h, json=body)
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                done = events[-1]["seedflow"]
                self.assertEqual(done["limitations"], [f"SF-{n}" for n in range(14, 31)])
                self.assertFalse(done["complete"])
                self.assertTrue(done["verified"])
                self.assertIn("Limitations preserved: SF-14", [c for c in calls if c[0]["content"] != EXAMINER_SYSTEM][0][0]["content"])
        finally:
            for p in reversed(patches):
                p.stop()
            remove_temp(temp)


if __name__ == "__main__":
    unittest.main()
