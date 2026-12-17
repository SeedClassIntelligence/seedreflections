# SeedFlow: the pre-model cognitive filter

SeedFlow sits between the point where an inquiry enters and the model that answers it. It works with any model and calls none itself. Every inquiry passes through three layers in order, and no methodology is skipped.

| Layer | Name | Methodologies | Responsibility |
|---|---|---|---|
| 1 | Understand | SF-01 – SF-13 | Establish understanding. |
| 2 | Reason | SF-14 – SF-30 | Transform established understanding into validated reasoning. |
| 3 | Prepare | SF-31 – SF-43 | Translate validated reasoning into ethically, practically and accountably prepared action. |

## Sources (canonical, verbatim)

- `phase-1-understand-sf-01-to-sf-13.md`: MIKH ordinals 430–454
- `phase-2-reason-sf-14-to-sf-30.md`: MIKH ordinals 456–488
- `phase-3-prepare-sf-31-to-sf-43.md`: MIKH ordinals 490–514

These files are never edited. `scripts/build_seedflow_registry.py` derives `scia_runtime/seedflow/registry.json` from them. Each of the 43 entries carries its responsibility, core identity, foundations, principles, ontology, epistemology, thinking patterns, reasoning mechanisms, procedural operations, reflexive examinations, correlations, overlaps and anatomy counts, plus the source file, SHA-256 and line range. `--check` fails when the registry is out of date with the spec.

## Using the filter

```python
from scia_runtime.seedflow import SeedFlowFilter, CognitiveHandoffPackage

pkg = CognitiveHandoffPackage.build(inquiry, locked_intent="...", constraints=[...], context={...})
f = SeedFlowFilter()

filtered = f.compile(pkg, depth="lean")          # no model: three-layer protocol plus the inquiry
filtered = f.run(pkg, examiner)                  # examiner: any str -> str (hosted, local or human)
filtered = f.run(pkg, examiner, granularity="phase")   # 3 calls in place of 43

filtered.to_messages()   # role/content messages for whichever model answers
filtered.verify()        # re-checks the hash chain and the locked-intent binding
```

```bash
python -m scia_runtime.seedflow list
python -m scia_runtime.seedflow show SF-31
python -m scia_runtime.seedflow compile "inquiry" --depth standard
python -m scia_runtime.seedflow run "inquiry" --cmd "ollama run llama3" --granularity phase
```

## In front of workspace chat

Every `/api/v2/work/stream` turn, and every Deep Work job built from one, goes through SeedFlow by default. The user's own prompt is the locked intent. Attachments stay untrusted context outside the intent. The three-layer protocol is appended to the system message before the model is called, and no extra model call is made. The turn shows a `seedflow` step, and the final `done` event carries `seedflow: {depth, layers, methodologies, complete, verified, intent_digest, trace_head}`. You choose the filter per turn with `"seedflow": "lean"` (the default), `"standard"`, `"examined"` or `"off"`.

`"examined"` makes three extra model calls on the same model as the turn, one per layer, before the answer. Each layer's findings are recorded in the hash-chained trace and carried into the next layer. The recorded substance then goes into the answering call's system message, so the user message stays unchanged. Each layer streams as a `seedflow-layer-N` step. Examination spend counts toward the turn's usage and is capped at half the per-turn cost guardrail. Past that cap, or when a layer returns nothing, its methodologies are kept as limitations, which the answering model is told about. The `done` event adds `limitations` and `examination_usage`.

Visual: `seedflow-filter.html` is an interactive three-layer map built from the registry.

API (authenticated): `GET /api/v2/seedflow/layers`, `GET /api/v2/seedflow/methodologies/{SF-NN}`, `POST /api/v2/seedflow/compile`.

## What the code enforces

- **Locked intent.** The package is immutable. Every stage record carries its intent digest, and the run fails if the intent ever changes.
- **Deterministic participation.** All 43 methodologies run in sequence. A stage that returns nothing, or whose examiner fails, is kept as a limitation, never skipped. The limitation is passed to the downstream model.
- **Traceability.** Each record is hash-chained to the previous one and cites its spec lines. If a record is tampered with, `verify()` fails.
- **Epistemic separation.** Stage output is requested as CONFIRMED / INFERRED / UNRESOLVED / REFLEXIVE FINDINGS. The downstream model is told to keep that separation.

The filter does not check meaning. It can't tell whether an examiner's prose quietly reinterprets the intent. The reflexive examinations in each stage prompt ask the examiner to report that, and the trace keeps what was said for audit.
