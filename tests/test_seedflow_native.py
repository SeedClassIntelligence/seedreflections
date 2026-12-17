"""The 43 SeedFlow methodologies executed as code: bound to the spec, deterministic, faithful to
the inquiry's words, honest about what is inferred or unknown, and wired into chat, API and CLI."""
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

from scia_runtime.seedflow.native import CLASSES, CONFIRMED, INFERRED, UNRESOLVED, NativeSeedFlow  # noqa: E402
from scia_runtime.seedflow.native import text as T  # noqa: E402

REENTRY = "I want to establish a business that creates employment opportunities for individuals returning from incarceration."
HOUSING = ("We want to rehabilitate 20 vacant properties in Las Vegas into affordable housing for families within 18 months. "
           "We already have $400,000 in grant funding and a licensed contractor. We must keep rents below 30% of tenant income "
           "and we do not want to displace existing residents. Ideally we would use local labor, but we must use the lowest-cost bids.")
QUESTION = "Why is the sky blue?"


def texts(sub, kind, status=None, by=None):
    return [e.text for e in sub.of(kind, status=status, by=by)]


class BindingTests(unittest.TestCase):
    def test_all_43_bound_in_spec_order_with_spec_named_operations_and_checks(self):
        eng = NativeSeedFlow()
        self.assertEqual([m.id for m in eng.methodologies], [f"SF-{n:02d}" for n in range(1, 44)])
        self.assertEqual(len(CLASSES), 43)
        for m in eng.methodologies:
            with self.subTest(m.id):
                self.assertEqual(m.unresolved_names, [], "every operation and check must be one the spec defines")
                self.assertGreaterEqual(len(m.ops), 1)
                self.assertGreaterEqual(len(m.reflexes), 1)
                spec_ops = [o["operation"] for o in m.spec.operations]
                self.assertTrue(all(name in spec_ops for name, _ in m.ops))
                spec_ref = [r["examination"] for r in m.spec.reflexive_examinations]
                self.assertTrue(all(name in spec_ref for name, _ in m.reflexes))


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = NativeSeedFlow()
        cls.reentry = cls.eng.run(REENTRY)
        cls.housing = cls.eng.run(HOUSING)
        cls.question = cls.eng.run(QUESTION)

    def test_complete_verified_and_deterministic(self):
        for r in (self.reentry, self.housing, self.question):
            self.assertTrue(r.filtered.complete)
            self.assertTrue(r.filtered.verify())
            self.assertEqual(len(r.filtered.records), 43)
            self.assertEqual([x["by"] for x in r.substance.receipts], [f"SF-{n:02d}" for n in range(1, 44)])
        again = self.eng.run(REENTRY)
        self.assertEqual(again.substance.digest(), self.reentry.substance.digest())
        self.assertEqual(again.filtered.head, self.reentry.filtered.head)

    def test_confirmed_means_the_inquirys_own_words(self):
        for r in (self.reentry, self.housing):
            sub = r.substance
            for e in sub.of(status=CONFIRMED):
                spans = [b for b in e.basis if b.startswith("span:")]
                for b in spans:  # a confirmed element quotes the passage it cites
                    self.assertIn(T.clean(sub.span_text(b)).lower(), T.clean(e.text).lower(), (e.by, e.kind))
                if e.kind in ("objective", "means", "beneficiary", "requirement", "exclusion", "preference", "asset", "location", "statement"):
                    self.assertEqual(T.clean(sub.span_text(spans[0])), T.clean(e.text))  # extracted spans are verbatim
            self.assertEqual(r.substance.facts.get("confirmed_without_span"), [])

    def test_sf01_matches_the_specs_worked_example(self):
        sub = self.reentry.substance
        self.assertIn("establish a business", texts(sub, "means", CONFIRMED, "SF-01"))
        self.assertIn("creates employment opportunities for individuals returning from incarceration", texts(sub, "objective", CONFIRMED, "SF-01"))
        self.assertIn("individuals returning from incarceration", texts(sub, "beneficiary", CONFIRMED, "SF-01"))
        purpose = sub.of("purpose", by="SF-01")
        self.assertTrue(purpose and all(p.status == INFERRED for p in purpose))  # an interpretation, never a fact
        self.assertIn("reintegration", purpose[0].text.lower())
        self.assertTrue(sub.of("priority_question", status=UNRESOLVED))
        self.assertTrue(any("scale" in t for t in texts(sub, "ambiguity", UNRESOLVED)))

    def test_rich_inquiry_assets_parties_constraints_conflicts(self):
        sub = self.housing.substance
        self.assertEqual(set(texts(sub, "asset", CONFIRMED)), {"$400,000 in grant funding", "a licensed contractor"})
        self.assertIn("existing residents", " ".join(texts(sub, "protected_party")))
        self.assertNotIn("existing residents", " ".join(texts(sub, "beneficiary")))
        self.assertIn("Las Vegas", " ".join(texts(sub, "location", CONFIRMED)))
        self.assertTrue(any("target 20" in t for t in texts(sub, "target", CONFIRMED)))
        self.assertIn("must use the lowest-cost bids", texts(sub, "requirement", CONFIRMED))
        self.assertIn("Ideally we would use local labor", texts(sub, "preference", CONFIRMED))
        self.assertTrue(any(c.attrs.get("conflict_type") == "preference-constraint" for c in sub.of("conflict")))
        self.assertFalse(any(c.attrs.get("conflict_type") == "requirement-exclusion" for c in sub.of("conflict")))
        avail = " ".join(texts(sub, "resource_available"))
        self.assertIn("$400,000", avail)
        self.assertIn("contractor", avail)
        self.assertIn("Funding sufficiency", sub.facts["readiness"]["blockers"])

    def test_reasoning_layer_computes(self):
        sub = self.reentry.substance
        loops = sub.facts["loops"]
        self.assertTrue(loops)
        for loop in loops:  # loop type follows from the parity of negative links
            self.assertEqual(loop["type"], "reinforcing" if loop["polarities"].count("-") % 2 == 0 else "balancing")
            g = sub.facts["causal_graph"]
            for i, n in enumerate(loop["path"]):
                self.assertIn(loop["path"][(i + 1) % len(loop["path"])], [b for b, _ in g[n]])
        order, deps = sub.facts["sequence"], sub.facts["activity_deps"]
        pos = {a: i for i, a in enumerate(order)}
        self.assertEqual(sub.facts["sequence_cycle"], [])
        for a, ps in deps.items():
            for p in ps:
                self.assertLess(pos[p], pos[a])
        dominated = texts(sub, "dominated_option")
        self.assertIn("establish a business · Sole proprietorship or LLC · Full launch", dominated)
        front = [sub.get(i).text for i in sub.facts["pareto_front"]]
        self.assertTrue(front and all(t.startswith("establish a business") for t in front))
        cu = texts(sub, "critical_uncertainty")
        self.assertTrue(any("will in fact produce" in t for t in cu))

    def test_prepare_layer_is_honest_about_unknowns(self):
        sub = self.reentry.substance
        self.assertTrue(all(r.attrs["likelihood"] == "unestablished" for r in sub.of("risk")))
        self.assertTrue(all(f.attrs["occurrence"] == "unestablished" for f in sub.of("failure_mode")))
        ready = sub.facts["readiness"]
        self.assertTrue(ready["blocked"] and ready["blockers"])
        self.assertIn("not ready to commit resources", texts(sub, "readiness_verdict")[0])
        self.assertEqual(sub.facts["trace_roots"].get("none", 0), len([e for e in sub.elements.values() if not sub.roots(e)]))
        self.assertTrue(any(b.attrs.get("bias") == "anchoring" for b in sub.of("bias_signal")))
        crit = sub.of("critical_failure")
        self.assertEqual(len({c.basis[0] for c in crit}), len(crit))  # distinct functions

    def test_handoff_to_the_model_carries_all_43(self):
        from scia_runtime.seedflow.integration import native_substance_text
        t = native_substance_text(self.reentry)
        for n in range(1, 44):
            self.assertIn(f"[SF-{n:02d} ", t)
        self.assertNotIn("omitted for length", t)
        self.assertIn("+ means: establish a business", t)
        self.assertLess(len(t), 22000)

    def test_informational_inquiry_gets_no_invented_plan(self):
        sub = self.question.substance
        self.assertEqual(sub.facts["inquiry_type"], "informational")
        self.assertEqual(sub.of("activity"), [])
        self.assertEqual(sub.of("option"), [])
        self.assertFalse(sub.facts["readiness"].get("applicable", True))
        self.assertTrue(sub.of("limitation"))  # silent methodologies preserve that as their result

    def test_a_failing_methodology_is_preserved_not_skipped(self):
        eng = NativeSeedFlow()
        boom = eng.methodologies[19]
        with patch.object(boom, "examine", side_effect=RuntimeError("broken")):
            r = eng.run(REENTRY)
        self.assertEqual(len(r.filtered.records), 43)
        self.assertEqual([x.id for x in r.filtered.limitations], ["SF-20"])
        self.assertTrue(r.filtered.verify())
        r.filtered.records[5].output = "edited"
        self.assertFalse(r.filtered.verify())


class SurfaceTests(unittest.TestCase):
    def test_cli(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        done = subprocess.run([sys.executable, "-m", "scia_runtime.seedflow", "native", REENTRY, "--only", "SF-37"],
                              capture_output=True, text=True, cwd=ROOT, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("trace verified", done.stdout)
        self.assertIn("=== SF-37 Readiness Scoring", done.stdout)
        self.assertNotIn("=== SF-36", done.stdout)
        done = subprocess.run([sys.executable, "-m", "scia_runtime.seedflow", "native", REENTRY, "--json"], capture_output=True, text=True, cwd=ROOT, env=env)
        self.assertTrue(json.loads(done.stdout)["filtered"]["verified"])

    def _app(self, transport):
        import archive_store
        import companion_jobs
        import companion_pairing
        from scia_api.app import create_app
        from scia_api.model_gateway_v2 import ModelGatewayV2

        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        patches = [patch.object(archive_store, "DB_PATH", root / "a.db"), patch.object(companion_jobs, "DB_PATH", root / "j.db"),
                   patch.object(companion_pairing, "DB_PATH", root / "p.db")]
        for p in patches:
            p.start()
        gw = ModelGatewayV2(monthly_budget_usd=10.0, kill_switch_fn=lambda: False, transport_fn=transport)
        return create_app(mode="local", data_dir=root / "data", gateway=gw), temp, patches

    def test_api_and_chat_modes(self):
        from fastapi.testclient import TestClient
        from scia_api.model_gateway_v2 import GatewayEvent
        from scia_runtime.seedflow.integration import EXAMINER_SYSTEM
        from support import remove_temp

        calls = []

        def transport(route, messages, tools):
            calls.append([dict(m) for m in messages])
            yield GatewayEvent(kind="delta", text="ok")
            yield GatewayEvent(kind="done", prompt_tokens=5, completion_tokens=1)

        app, temp, patches = self._app(transport)
        h = {"Host": "127.0.0.1:8476", "Origin": "http://127.0.0.1:8476"}
        try:
            with TestClient(app) as client:
                res = client.post("/api/v2/seedflow/native", headers=h, json={"inquiry": HOUSING})
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertTrue(body["filtered"]["verified"])
                self.assertIn("Readiness", body["brief"])

                base = {"prompt": REENTRY, "provider": "ollama", "model": "qwen2.5:7b"}
                resp = client.post("/api/v2/work/stream", headers=h, json={**base, "seedflow": "native"})
                self.assertEqual(resp.status_code, 200, resp.text)
                events = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
                self.assertEqual(len(calls), 1)  # native adds no model call
                system = calls[-1][0]["content"]
                self.assertIn('<seedflow_filter mode="native">', system)
                self.assertIn("Readiness", system)
                self.assertEqual(calls[-1][-1]["content"], REENTRY)
                done = events[-1]["seedflow"]
                self.assertEqual(done["depth"], "native")
                self.assertTrue(done["verified"] and done["complete"])
                self.assertGreater(done["elements"], 100)
                self.assertTrue(any(e.get("id") == "seedflow-native" for e in events))

                calls.clear()
                client.post("/api/v2/work/stream", headers=h, json={**base, "seedflow": "examined"})
                exam = [c for c in calls if c[0]["content"] == EXAMINER_SYSTEM]
                self.assertEqual(len(exam), 3)
                self.assertIn("SUBSTANCE COMPUTED BY THE 43 NATIVE METHODOLOGIES", exam[0][1]["content"])
        finally:
            for p in reversed(patches):
                p.stop()
            remove_temp(temp)


if __name__ == "__main__":
    unittest.main()
