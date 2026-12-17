"""SeedFlow filter from the command line.

    python -m scia_runtime.seedflow list
    python -m scia_runtime.seedflow show SF-31
    python -m scia_runtime.seedflow compile "inquiry text" [--depth lean|standard|full] [--json]
    python -m scia_runtime.seedflow run "inquiry text" --cmd "ollama run llama3" [--granularity stage|phase] [--json]
    python -m scia_runtime.seedflow native "inquiry text" [--only SF-01,SF-37] [--json]
    python -m scia_runtime.seedflow executive "inquiry text" [--json]
    python -m scia_runtime.seedflow packet conversation.json [--check "response text"] [--json]

`run --cmd` pipes each filter prompt to any command on stdin and reads its stdout, so any
local or hosted model CLI can be the examiner.
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys

from scia_runtime.seedflow import SeedFlowFilter, StageFrame, load_registry


def _command_examiner(cmd: str, timeout: int):
    argv = shlex.split(cmd)

    def examine(prompt: str) -> str:
        done = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=timeout)
        if done.returncode != 0:
            raise RuntimeError(done.stderr.strip()[:400] or f"exit {done.returncode}")
        return done.stdout
    return examine


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="seedflow", description="SeedFlow pre-model cognitive filter")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    s = sub.add_parser("show"); s.add_argument("id")
    c = sub.add_parser("compile"); c.add_argument("inquiry"); c.add_argument("--depth", default="lean", choices=["lean", "standard", "full"]); c.add_argument("--json", action="store_true")
    r = sub.add_parser("run"); r.add_argument("inquiry"); r.add_argument("--cmd", required=True)
    r.add_argument("--granularity", default="stage", choices=["stage", "phase"]); r.add_argument("--timeout", type=int, default=600); r.add_argument("--json", action="store_true")
    n = sub.add_parser("native"); n.add_argument("inquiry"); n.add_argument("--only", default=""); n.add_argument("--json", action="store_true")
    pk = sub.add_parser("packet"); pk.add_argument("conversation", help="JSON file: [{role, content}, ...] in order")
    pk.add_argument("--check", default=None, help="a response or work summary to check against the packet"); pk.add_argument("--json", action="store_true")
    x = sub.add_parser("executive"); x.add_argument("inquiry"); x.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    reg = load_registry()

    if a.cmd == "list":
        for phase in reg.phases:
            print(f"Layer {phase.number} — {phase.name}: {phase.responsibility}")
            for m in phase.methodologies:
                print(f"  {m.id}  {m.name:<32} ops {len(m.operations):>3}  checks {len(m.reflexive_examinations):>3}  {m.cite()}")
        return 0
    if a.cmd == "show":
        m = reg.get(a.id)
        print(StageFrame(m).render("full")); print(f"\nCore identity: {m.core_identity}\nSource: {m.cite()}")
        return 0
    if a.cmd == "packet":
        from scia_runtime.seedflow.packet import build_packet, check_output
        with open(a.conversation, encoding="utf-8") as fh:
            packet = build_packet(json.load(fh))
        chk = check_output(packet, a.check) if a.check is not None else None
        if a.json:
            print(json.dumps({"packet": packet.to_dict(), **({"check": chk.to_dict()} if chk else {})}, indent=1, ensure_ascii=False, default=str))
        else:
            print(packet.handoff())
            print(f"\n(trace {'verified' if packet.verify() else 'BROKEN'})")
            if chk:
                print(f"\nCHECK: {chk.status}")
                for v in chk.violations:
                    print(f"  - [{v.severity}] {v.detail}")
        return 0
    if a.cmd == "executive":
        from scia_runtime.seedflow.executive import ExecutiveEngine
        res = ExecutiveEngine(reg).run(a.inquiry)
        if a.json:
            print(json.dumps(res.to_dict(), indent=1, ensure_ascii=False, default=str))
        else:
            print(f"SeedFlow Executive Engine · {res.elapsed_ms} ms · trace {'verified' if res.verify() else 'BROKEN'} · "
                  f"{len(res.ran)} operations run, {len(res.strategic.skipped)} skipped by complexity\n")
            print(res.handoff())
        return 0
    if a.cmd == "native":
        from scia_runtime.seedflow.native import NativeSeedFlow
        res = NativeSeedFlow(reg).run(a.inquiry)
        if a.json:
            print(json.dumps(res.to_dict(), indent=1, ensure_ascii=False, default=str))
            return 0
        only = {x.strip().upper() for x in a.only.split(",") if x.strip()}
        print(f"SeedFlow native · {len(res.substance.elements)} findings · {sum(c.passed for c in res.substance.checks)}/{len(res.substance.checks)} reflexive checks held · {res.elapsed_ms} ms · trace {'verified' if res.filtered.verify() else 'BROKEN'}\n")
        print(res.brief())
        for rec in res.filtered.records:
            if not only or rec.id in only:
                print(f"\n=== {rec.id} {rec.name}" + (" [LIMITATION]" if rec.status == "limitation" else "") + f"\n{rec.output}")
        return 0
    f = SeedFlowFilter(reg)
    if a.cmd == "compile":
        out = f.compile(a.inquiry, depth=a.depth)
    else:
        out = f.run(a.inquiry, _command_examiner(a.cmd, a.timeout), granularity=a.granularity,
                    on_stage=lambda rec: print(f"{rec.id} {rec.status} {rec.elapsed_ms}ms", file=sys.stderr))
    print(json.dumps(out.to_dict(), indent=1, ensure_ascii=False) if a.json else out.to_prompt())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
