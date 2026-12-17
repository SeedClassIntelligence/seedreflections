# SeedFlow

## What it is for

The conversation clarifies what you want. SeedFlow makes sure those clarifications survive into the answer or the work. It doesn't answer anything itself.

You say "I want A, B, C and D." The assistant asks questions. You answer: "A and B are for today. C is an option I want to discuss. Leave D alone, and keep all original filenames." That whole exchange is the Seed Packet.

1. **Phase 1, understand the packet.** A and B become today's work, C becomes discussion only, D becomes excluded, and "original filenames" becomes a constraint. Every item and constraint carries the turn and the quote it came from. "The first one", "both", "it" and "the rest" are resolved to the right item. Suggestions the assistant made that you never confirmed stay out of your intent.
2. **Phase 2, consolidate the intent.** One statement: "Do A and B today; discuss C (talk it through; do not act on it); leave D alone, and throughout: keep all original filenames." Later answers override earlier ones, and repeats merge. Nothing you didn't say is added.
3. **Phase 3, check against the conversation.** Every status traces to your own words. A contradiction inside one message, or a to-do item that would break a constraint, is flagged as blocking. An open question that affects the work is flagged too.
4. **On the way out (`check_output`).** The finished response or work is checked against the packet:
   - every item to do is addressed;
   - nothing marked discuss-only was acted on;
   - nothing left alone or held for later was touched;
   - every constraint held, including any file renames in the list of changes;
   - no unconfirmed suggestion was carried out.

   A response that asks clarifying questions is never counted as missing the work.

`scia_runtime/seedflow/packet.py` uses the standard library only and calls no model. In the SeedReflections chat this is the default (`"seedflow": "packet"`). Each turn builds the packet from the whole session and hands the clarified intent to the model. The answer is then checked, and a violation earns one revision. MCP tools: `seedflow_packet`, `seedflow_check_work`. CLI: `python -m scia_runtime.seedflow packet conversation.json --check "response"`.

### Which of the 43 have a job in the filter
A method stays only if removing it could make the receiving AI miss or distort what was clarified:
- Phase 1: SF-01, 05, 06, 07, 08, 09, 10, 12.
- Phase 2: SF-26, 28, 33.
- Phase 3: SF-34, 35, 36, 37, 38, 39, 40.

The other 25 are analysis the receiving AI does downstream. They remain available as the `native` and `executive` engines below.

## Other engines

## The Executive Engine (the default filter)

`scia_runtime/seedflow/executive/` turns an inquiry into three typed frames, one per phase, before any model sees it. It uses no model and takes about 30 ms.

| Phase | Function | Output |
|---|---|---|
| 1. Domain Pattern Recognition | Pattern recognition, domain classification, complexity analysis (Cynefin: clear, complicated, complex, chaotic, disorder) | `CognitiveFrame`: locked intent broken into undertaking, objectives, purpose and beneficiaries; recognized domains with their signal words; complexity with reasons; knowns; unknowns; people involved; strengths (including the capital beneficiaries already hold); constraints; assumptions to test; expressed signals |
| 2. Strategic Synthesis | The approach comes from the complexity domain: established practice (clear), analyze options (complicated), safe-to-fail probes across different mechanisms (complex), stabilize first (chaotic), clarify first (disorder) | `StrategicFrame`: approach and rationale, recommendation, options (non-dominated first), criteria, and the supporting analysis this complexity calls for, with root causes, scenarios, feedback loops, sequence, resources, opportunities and risks |
| 3. Validation & Quality Assessment | Checks fidelity to intent, mandatory conditions, feasibility, risk coverage, ethics, bias, conflicts and stakeholder coverage, then computes quality metrics | `ValidatedFrame`: verdict and status (validated, validated with conditions, not validated, act to stabilize, not applicable), each validation result, quality metrics (readiness, confirmed/inferred/unresolved share, share traced to the inquiry, reflexive checks, predictability), the conditions to meet before acting, and the highest-criticality failure modes |

Each frame is built from the previous frames and hashed into a chain bound to the locked intent; `ExecutiveResult.verify()` re-checks it. Complexity sets the depth: a complex inquiry runs scenario, systems and innovation analysis, while a complicated or clear one skips them, and the frame says why. The 43-methodology specification stays as a coverage map: each frame lists the SF methodologies it satisfies, plus those skipped and why.

### Phase 3 on the way out: validating the model's answer

After the model answers, `scia_runtime/seedflow/executive/answer.py` checks the answer against the turn's own frames. It uses no model.

| Check | Blocking when |
|---|---|
| Addresses the intent (key terms of the objective, with synonyms) | always |
| Keeps the stated undertaking (no substituted intent) | the originator named a means |
| Approach fits the situation (pilot or test for complex; immediate stabilizing action first for chaotic; options compared for complicated) | chaotic; advisory otherwise |
| Respects stated exclusions | the inquiry stated exclusions |
| Surfaces the conditions before acting (the readiness blockers) | complex or chaotic; advisory otherwise |
| Person-first, strengths-based language (no stigmatizing labels) | vulnerable people are involved |
| Carries the open questions, no unsourced figures, calibrated certainty, bottom line up front | advisory |

A blocking failure on an undertaking SeedFlow built a strategy for gets one revision call. The correction lists exactly what failed. The revision is validated again and kept only if it is no worse, and the person's draft is replaced in place. Direct tasks ("summarize this", "trace X", "draft…") and questions are checked but never revised. `"seedflow_revise": false` turns revision off. The `done` event carries `seedflow.answer_validation` (status, every check, whether it was revised, the pre-revision result) and a link hash from the frames' trace to the delivered answer.

```bash
python -m scia_runtime.seedflow executive "inquiry" [--json]
```

API: `POST /api/v2/seedflow/executive`. Chat: the default (`"seedflow": "executive"`). The person sees one step per phase. The model gets the bottom line and all three frames in its system message, with the user's message unchanged. `"examined"` seeds the model's three-layer examination with these frames.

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

## The methodologies as code (`scia_runtime/seedflow/native/`)

All 43 methodologies run as their own Python classes, with no model. Each one declares its procedural operations and reflexive examinations by their names in the spec, and the class refuses any name the spec doesn't define. Operations run in spec order and build one shared **substance**. Every finding in it has:

- a kind,
- a status (**confirmed**: the inquiry's own words, with character offsets; **inferred**: derived from the inquiry or from encoded domain patterns, never presented as fact; **unresolved**: required but not established),
- the methodology that produced it,
- its basis (offsets into the inquiry, earlier elements, or a named domain profile).

| File | Contents |
|---|---|
| `understand.py` | SF-01 to SF-13: intent decomposition (means and ends, beneficiaries, requirements, exclusions, preferences, assets, ambiguities), context, stakeholders, needs, information requirements, boundaries, constraints, assumptions, goal hierarchy, precedence, ethics, normalization, motivation |
| `reason.py` | SF-14 to SF-30: critical uncertainties and a scenario matrix; cause hypotheses; risks linked to the goals they threaten; SWOT; stocks and flows; a causal graph with loop enumeration and reinforcing/balancing polarity; option generation by mechanism × structure × scale; criteria; an evaluation matrix; Pareto dominance; synthesis with coverage; innovation transfers; topological sequencing into parallel stages; a playbook with decision gates; a pre-mortem with common-cause detection |
| `prepare.py` | SF-31 to SF-43: ethical impact and its distribution; feasibility against the resource map, with bottlenecks; cross-methodology redundancy; bias scan (framing, anchoring, base rate, confirmation, projection, selection); protocol rules (must / must not / may / guard); full provenance trace; noncompensatory readiness scoring; conflict detection and resolution rules; stakeholder coverage review; audit; expertise fit; predictability; FMEA ranked by severity, detection and downstream impact |
| `knowledge.py` | Encoded domain profiles (enterprise, employment, reentry, housing, health, education, technology, finance, community). Anything drawn from them is always marked inferred. |
| `engine.py` | Runs the 43 in order and returns the substance plus the same hash-chained `FilteredInquiry` as the other modes |

What the code holds to:
- **No invented numbers.** Likelihood and failure occurrence stay "unestablished" unless the inquiry gives figures.
- **No skipping.** An unmet mandatory condition blocks readiness whatever the average. A methodology that establishes nothing records that as a limitation. One that raises an error is kept in the trace as a limitation.
- **Plans only when action is contemplated.** An informational question gets no plan, options or activities.

```bash
python -m scia_runtime.seedflow native "inquiry" [--only SF-01,SF-37] [--json]
```

API: `POST /api/v2/seedflow/native`. Chat: `"seedflow": "native"`. It's the default; no model call, about 0.1 s. `"examined"` now starts the model from the native substance.

**Limits:** the text analysis is rule-based and English-only. Domain knowledge covers the nine profiles above plus a generic undertaking. Inferred elements are pattern knowledge about undertakings of this kind, not facts about this case, and the projection bias check reports how much of the result rests on them.

## In front of workspace chat

Every `/api/v2/work/stream` turn, and every Deep Work job built from one, goes through SeedFlow by default. The user's own prompt is the locked intent. Attachments stay untrusted context outside the intent. By default the native methodologies run first and their findings are appended to the system message. In lean and standard mode, the three-layer protocol is appended instead. None of these makes an extra model call. The turn shows a `seedflow` step, and the final `done` event carries `seedflow: {depth, layers, methodologies, complete, verified, intent_digest, trace_head}`. You choose the filter per turn with `"seedflow": "executive"` (the default: three frames, no model call), `"native"` (all 43 methodologies' findings), `"lean"`, `"standard"`, `"examined"` or `"off"`. The composer switch remembers a mode only when someone picks one, so everyone else gets the default.

`"examined"` makes three extra model calls on the same model as the turn, one per layer, before the answer. Each layer's findings are recorded in the hash-chained trace and carried into the next layer. The recorded substance then goes into the answering call's system message, so the user message stays unchanged. Each layer streams as a `seedflow-layer-N` step. Examination spend counts toward the turn's usage and is capped at half the per-turn cost guardrail. Past that cap, or when a layer returns nothing, its methodologies are kept as limitations, which the answering model is told about. The `done` event adds `limitations` and `examination_usage`.

Visual: `seedflow-filter.html` is an interactive three-layer map built from the registry.

API (authenticated): `GET /api/v2/seedflow/layers`, `GET /api/v2/seedflow/methodologies/{SF-NN}`, `POST /api/v2/seedflow/compile`.

## What the code enforces

- **Locked intent.** The package is immutable. Every stage record carries its intent digest, and the run fails if the intent ever changes.
- **Deterministic participation.** All 43 methodologies run in sequence. A stage that returns nothing, or whose examiner fails, is kept as a limitation, never skipped. The limitation is passed to the downstream model.
- **Traceability.** Each record is hash-chained to the previous one and cites its spec lines. If a record is tampered with, `verify()` fails.
- **Epistemic separation.** Stage output is requested as CONFIRMED / INFERRED / UNRESOLVED / REFLEXIVE FINDINGS. The downstream model is told to keep that separation.

The filter does not check meaning. It can't tell whether an examiner's prose quietly reinterprets the intent. The reflexive examinations in each stage prompt ask the examiner to report that, and the trace keeps what was said for audit.
