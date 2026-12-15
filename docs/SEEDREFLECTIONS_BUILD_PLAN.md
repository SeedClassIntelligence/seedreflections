# SeedReflections build plan

**Proposed engineering sequence • Local baseline 327a380 • December 15, 2026**

Someone should be able to hand us an export as received, open the conversation they remember with its files in place, find where the work continued elsewhere, and resume from the last decision they actually made. They should be able to do the first three with AI turned off. An agent can then investigate, explain and produce work from that evidence.

This plan covers SeedReflections. It leaves the separate SCIA and OpenCode architecture project alone. The milestones below describe future acceptance criteria. A passing unit test, a model response or a checked box in a mockup cannot establish production readiness.

## What needs to change first

| Observed in the baseline | Consequence | First change |
|---|---|---|
| `web/src/embed/AgentWorkspace.tsx` takes six files in the composer selection handler | A person selecting fourteen parts can lose sight of eight before processing | Show a receipt for every selection and route archive sets into a single import job |
| `archive_store.py::_messages` skips empty text and orders ChatGPT mapping entries by time | File-only messages disappear from this view and alternative replies can read as one exchange | Preserve nodes and rebuild each path before rendering |
| `archive_store.py` accumulates work package inputs in `pending_wp` and `work_package_store.py` has separate package handling | Large imports retain more state and transcript success can obscure incomplete file handling | Checkpoint each package, then reconcile files across parts |
| `scia_api/archive_bridge.py` has bounded scans including 25,000 and 5,000 rows in different paths | A search sample cannot establish the earliest occurrence or an archive-wide total | Use indexed counts, coverage metadata and chronological queries |
| `scia_api/routers/work.py` slices serialized tool output at 8,000 characters | The assistant can lose evidence, identifiers and continuation information | Return valid pages within budget and separate exact extraction from synthesis |

These observations identify possible causes of bad answers. Reproducing a specific historical answer requires its actual search trace and source records.

## Release 0 — Establish the truth set

### First reproducible baseline

From the repository root run `python scripts/archive_baseline.py`. It uses generated data, a temporary database and the tenant ZIP import and search functions. Add `--strict` to return exit code 1 if any target fails. The JSON report includes expected and observed values, elapsed import and lookup times, final temporary directory size and peak traced Python allocations. Those allocations exclude native memory. This measures a small backend case only.

The first run against 1504129 met seven of nine targets. Two shards, two distinct same-title conversations, an isolated second workspace count, a missing reference, recovered file bytes, a unique passage and the repeat thread count passed. The default fork returned root, old and chosen instead of root and chosen. The upload returned just the reply even though the file was recovered. Keep the old branch accessible separately. Check parent references even if child arrays are absent. Run `python -m pytest tests/test_archive_baseline.py` for regression checks. These permit the two known gaps until fixed. Require strict mode to pass before closing reconstruction.

For a local read-only inventory use `python scripts/archive_inventory.py --expected 14 part1.zip part2.zip` with the actual selected paths. The expected count applies to a single selection. The shortfall measures distinct file digests only. It cannot identify which part is absent. ZIP directory reads do not verify member integrity. DAT signatures are hints. Add `--detail` only for a private report with paths. Add `--records` with optional `ijson` installed for ChatGPT and Claude conversation arrays. Counts include repeated records. A fork means multiple child pointers or multiple nodes referencing one parent and does not establish why the fork occurred. Treat all output as private.

### Phase 0 reproduction record

Run `python scripts/archive_audit.py --manifest export.zip --codex sessions --texts export.zip conversations.json` with authorized local paths. Each option is independent. Text counts use whitespace tokens from plain string parts or Claude text. Exact repeated messages are counted separately. Markdown quote estimates overlap those totals. Excludes document extraction, tools, other providers and the production database. Manifest comparisons check path and size, not content identity. Codex events are counted separately using streaming Zstandard on Python 3.14 or zstandard.

On Windows at fd2c8c8, `python scripts/archive_replay.py --per-shard 600 --repeats 20000` interrupted a disposable worker between shards. 600 threads persisted and manual replay produced 1,200. A Claude continuation and the first ChatGPT message matched amberquartz, with zero results for the negative control. Input 239,970,455 bytes, working files after replay excluding ZIP 482,918,400 bytes, sampled combined peak resident memory 309,882,880 bytes, elapsed 32.817 s, one search 857.84 ms. No model calls. This measures replay, not automatic resume. The smaller 3,000-thread case took 11.796 seconds. Compare against the same parameters and run the strict benchmark after parser changes.

Unverified gates include all expected Google parts together, production hardware, full archive word totals, real-user click counts, mixed-project relevance and existing account migration. Keep private reports outside Git.

**Owner — QA with the import and search teams.** Start before changing the parser. Keep a small synthetic corpus in the repository and a separate, owner-authorized local benchmark outside version control. Never send private exports to a model for baseline tests.

1. Independently inventory each selected part by size, digest, member paths, type signatures and manifest entries. Record supplied, expected, duplicate, absent and unknown parts. Distinguish multiple standalone ZIPs from a split archive requiring reassembly. Do not infer a complete set from filenames alone.
2. Separately benchmark the reported 16.5 GB Google set in 14 parts, a sharded ChatGPT export with binary assets, Claude conversations and projects, Codex logs, and one mixed-platform project. Inventory Google products first so users can exclude Photos or unrelated Drive content. Verify all parts are available before claiming a full run.
3. Build a human-checked answer key for known conversations, branch selections, message IDs, exact passages, files, speakers, earliest dates and intentionally unanswerable questions. Count source bytes, unique files, original messages, repeats, quoted material and extracted text separately. Measure the reported word count before using it for capacity planning.
4. Record current results, import time, peak memory, temporary and permanent storage, indexing lag, search latency, clicks and AI spend. Include the same test after every change. Publish only synthetic examples and aggregate metrics cleared for sharing.

**Exit** — A second engineer can reproduce each failure on synthetic data and compare old and new outcomes using a saved report. Mark any missing real-data test as unverified.

## Release 1 — Recover one complete thread

**Owner — Import, storage and Workspace.** Start with a ChatGPT ZIP, two JSON shards, a fork, an empty-text upload, two files with the same name and a missing file. Deliver a readable thread in Library in the first slice.

### First slice implemented on main

The local and tenant JSON importers now keep the original node tree index alongside the messages for new imports. Library can select alternate paths for inspection. Continue and range export use the default path. When no parent structure exists the complete list remains accessible. File-only uploads remain visible and ambiguous provider file IDs stay unresolved. The strict synthetic probe now passes all nine checks. A local Chromium test against the container entry point exercises the fork, partial coverage and fourteen selections with the seventh rejected. Reproduce after building the frontend with `python -m pytest tests/test_phase1_library_browser.py tests/test_thread_paths.py`.

The selection list is session-only. Each accepted archive has a separate server job. Staged uploads can replay after a restart. Retained ZIPs can supply missing bytes through unique provider IDs and size checks within a workspace. A browser transfer interrupted before staging still needs reselection. Chunk resume, filename-only ambiguity, unified connector coverage and production migration remain open.

### Audit existing imports before any cutover

Run `python scripts/archive_coverage.py COPY.db --phrase "example phrase"` on a consistent, private SQLite copy. The aggregate report compares flat exports against normalized message IDs, roles, order and text. It counts exact case-insensitive substrings inside individual stored messages separately from words occurring anywhere across a conversation. Neither count proves authorship, origin or intent. The audit excludes titles, attachment text stored outside messages and supplemental turns. Replaying the same parser cannot detect omissions shared by both runs.

Run `python scripts/rebuild_threads.py COPY.db` for trees. The command checks the active path through the paged reader, verifies SQLite integrity and fingerprints existing tables outside the derived index. The default rehearsal discards its temporary copy. Keep originals, review unresolved records and verify attachment bytes independently. A database locator or inline excerpt alone cannot establish that the original file is retrievable. Neither command switches the live database.

### Evidence and reconciliation checks

- In Library, use double quotes around a phrase to require one literal case-insensitive substring in a single message. Unquoted queries are discovery searches. Correlation uses literal passages from stored conversation branches, including retained variants. Suggested topics are drawn from titles and previews. Dates describe the sampled messages. They cannot establish the first invention of an idea.
- On a private SQLite snapshot run `python scripts/check_archive_evidence.py COPY.db "example phrase"`. This checks the legacy store with an empty primary. It compares Library and assistant retrieval counts and verifies one citation per matching conversation. It makes no model calls. Repeat on the rebuilt copy to check supplemental turns.
- Claude records with explicit parents retain empty intermediate nodes. When the source supplies multiple paths with no selected leaf, Library shows all recorded messages and offers path selection. Missing ancestors remain unknown.
- In rehearsal, when one stored turn and one export turn share an ID and role but differ in content, Library keeps the stored message selected and exposes the retained import separately. Never treat the length of a version as evidence that it supersedes another. Earlier clipped, printed and Markdown captures stay separate on new imports.
- Attachment coverage counts references. Multiple turns may refer to the same provider file, and distinct provider files can share a digest. Count verified blobs separately. Keep unmatched members and failed references in the coverage report. Validate a second import against the entire attachment ID, source message ID, provider ID and digest set, plus message IDs and reviewed work.
- Copy validation does not roll out a live rebuild. Keep consent, a current restorable backup, a maintenance window, and post-cutover verification separate from rehearsal. No live-data change is required to run these checks.

### One import path

Route the dashboard, legacy JSON upload, SeedBridge, Seed Clipper and later connectors through one import service. Start at `scia_api/routers/archive.py`, `server.py`, `tenant_archive_store.py`, `archive_store.py` and `work_package_store.py`. Preserve existing public endpoints during conversion.

- Create one workspace-scoped import with a durable record per selected file. Return a receipt immediately. Upload in resumable chunks, validate offsets and digests, and allow pause, retry, cancel and recovery after reboot. Keep a bounded queue with worker leases and checkpoint completed members or batches. Replaying a batch must be safe.
- Check proxy, application, storage and expanded-size limits before transfer where possible. Verify deployed limits independently of compose defaults. Reserve disk for staging, retained originals, extracted blobs, index growth and rollback. Enforce limits during expansion too. Reject unsafe paths, oversized expansion and corrupt members with a specific reason. Keep unsupported material available under the user's retention policy.
- Stream JSON arrays, JSONL and Zstandard streams. Inspect DAT by signature, manifest and context. Keep unidentified bytes with a digest and a visible status. Process large files outside the web request. Bound memory by batch size and maximum record size, with a disk-backed path for oversized records.
- Persist stages from receiving through inventory, reconstruction, reconciliation, indexing and completion. Display imported, pending, excluded, unsupported, missing, ambiguous and failed items. Separate “readable” from “fully indexed”. Account for every input even when only part succeeds.

### Minimum records to preserve

Extend existing stores behind one repository interface. Reuse existing equivalent records. Avoid a second competing archive.

| Record | Required information and rule |
|---|---|
| Import and member | Workspace, source account, adapter version, part, path, digest, raw locator, checkpoint, outcome and reason |
| Thread and revision | Native conversation ID scoped to account and platform, original title, timestamps, active branch, import lineage and revision digest |
| Node and message | Separate node and message IDs, parent and child order, raw timestamp and normalized time, role, platform, known model, original content blocks, raw pointer |
| File and occurrence | Original bytes when supplied, digest, name, type, source asset ID, upload or generated origin when known, message link, match evidence and extraction status |
| Passage and relationship | Versioned source range, page or timestamp, searchable text, typed links, supporting evidence, proposed or confirmed state and user corrections |
| Work and decision | Selected evidence IDs, user-approved scope, output versions, decision author and links back to the exact sources |

Use source IDs for identity and digests for byte equality. When IDs are absent, keep provisional identities and surface conflicts. Identical text in two conversations retains two occurrences. Never combine users' files or expose another workspace's matches. Preserve branches, alternate replies, edits, tool messages, pasted blocks and file-only nodes. Follow the recorded active path when available. Flag cycles, missing parents and uncertain order.

Match attachments by explicit references and export mappings first. Verify bytes when a digest is supplied. Name similarity alone can only propose a link. A transcript mentioning a filename does not prove the file was exported. Display linked, referenced but missing, ambiguous, unassigned and unreadable separately. Let later parts repair unresolved references. Keep the original file available even if text extraction fails.

**Exit** — Every selected part has a receipt. Interrupt transfer and restart the worker mid-import. Reimport in reverse order. The same original messages, paths, file digests and user decisions survive without duplicate visible work. Open a known file-rich thread and reconcile every expected attachment, including unavailable ones. No silent skips or incorrect automatic links.

## Release 2 — Extend the same contract across sources

**Owner — Adapter maintainers.** Each adapter supplies detection, a streaming iterator, native identifiers, structure and asset mappings, supported versions, explicit limitations and synthetic conformance fixtures.

| Source | Specific proof required |
|---|---|
| ChatGPT | Walk the mapping and current node across shards. Reconcile manifests, library files and DAT assets. Preserve alternate paths |
| Claude, Claude Code and Cowork | Preserve conversation and project membership, session ancestry, content blocks, artifacts and tool outputs where supplied. Compare counts to an independent export inventory |
| Codex | Stream JSONL and JSONL.ZST, preserve session and event IDs, separate user text, assistant messages and tool activity |
| Google Takeout, Gemini and AI Studio | Identify each product from actual member structure, preserve prompt and response ordering where supplied, resolve Drive references only within authorized material |
| Antigravity and Neon | Maintain distinct source labels. Record a model only with supporting metadata. Keep documents separate from authored messages |
| SeedBridge and Clipper | Offer one-time import or explicitly enabled ongoing sync. Mark page captures as partial. Reconcile later exports without erasing capture history |
| Other files, meetings and email | Add text, PDF, office, transcript and media adapters with page, speaker or time anchors. Preserve uncertain speakers. Add connectors only with scoped consent |

**Exit** — The same synthetic source arriving by upload and sync yields consistent history. Partial captures can be upgraded. An unsupported version produces an actionable report. Test all available parts together on target hardware before advertising capacity.

## Release 3 — Find work without asking an AI

**Owner — Search and Library.** Connect `scia_store/archive_repo.py`, legacy hosted reads, `scia_api/archive_bridge.py` and the Library to a common permission-checked query interface. Compare results across local and hosted stores.

1. Index titles, aliases, exact text, filenames, extracted file passages, code identifiers, speaker, source, verified model, dates, project, branch and file status. Keep source offsets. Prioritize exact filenames and phrases, then ranked full-text results. Return a stable cursor, total matches, coverage, index revision and partial reasons.
2. Start with SQLite FTS5 where already supported. Benchmark hosted PostgreSQL full-text search if needed. Add semantic candidates only after measuring missed paraphrases. Fuse rankings and rerank a small set. Preserve a literal search option. Re-index changed revisions only and remove deleted records from every derivative.
3. Show one result per thread by default with expandable passages. Offer search within a thread, jump to original message, files, date range, source filters, saved views and a return to the same position. Keep original titles beside editable display names and short descriptions.
4. Separate mentions, unique threads, source messages, quoted repeats and distinct authors. “Earliest” uses dated matching evidence, with undated material disclosed. A partial index must state the scope it can support.

**Exit** — A person can locate and open a known passage or attachment in three actions from search. A rare match beyond the previous scan limits is found. Test a duplicate title, a late message in an old thread, a deleted file and two workspaces containing identical words.

## Release 4 — Organize the work across platforms

**Implementation note**  See [Connected work](CONNECTED_WORK.md) for the topic map, evidence brief, local semantic suggestions, reversible member decisions and archive checks. These topic views do not establish project ownership, resolve conflicting intent or assign historical authorship.

**Owner — Knowledge organization and product.** Build on verified passages and existing ideas, decisions and work packages.

- Group related work using explicit links, unique identifiers, referenced files, distinctive phrases, participants and dates. Downweight repeated system prompts, copied instructions and boilerplate. Use semantic similarity for candidate discovery. Keep evidence for why each link was suggested.
- Distinguish continues, revises, contradicts, implements, quotes, uses the same file and shares a topic. Allow one conversation to contribute to several projects. Keep separate products separate even when they share vocabulary. Persist user corrections and rejected matches through reindexing.
- For every project show purpose, earliest supported statement, how it changed, settled decisions, open questions, files, outputs and last active work. Link each item to its original exchange. Offer list, timeline and a focused map with expandable neighbors and a reason for each connection.
- Organize routine material automatically in reversible views. Review groups uncertain or consequential decisions by issue. Give a preview, undo and “leave separate”. No requirement to classify thousands of threads before using the archive.

**Exit** — A known idea spanning three sources is grouped with its evidence. A similarly named unrelated project stays separate. A rejected relationship stays rejected. The user can find the source, correction and current decision without a chat session.

## Release 5 — Make agents useful inside SeedReflections

**Owner — Workspace and model routing.** Give agents bounded internal tools for inventory, search, opening a branch, reading a passage, listing files, comparing revisions, proposing a connection, checking evidence and saving a draft. Expose these actions in Workspace. Use existing job and model routing before adding another runtime.

| User action | Required behavior |
|---|---|
| Find the original intent | Search exact terms and aliases, inspect earliest relevant messages in context, distinguish the owner's words from later AI summaries and show competing evidence |
| Compare what different assistants said | Filter by recorded author and model. Separate Gemini, AI Studio, Antigravity and unknown attribution. Never infer model authorship from application name alone |
| Recover 43 complete methodologies | Enumerate sections and revisions, select the requested version, copy exact spans programmatically in batches, verify each against the source and list gaps. Never fabricate missing sections |
| Find products worth building | Group customer problems from authorized transcripts, feedback and email. Count independent customers separately from repeated mentions. Show counterexamples, evidence and proposed opportunities |
| Continue this work | Present the agreed goal, examples, exclusions, latest decisions, relevant files and unresolved questions. Save a versioned brief. Require approval before an example becomes a requirement or an agent takes external action |

Replace raw JSON slicing with bounded, valid responses containing source IDs, next cursors and coverage. Run deep investigations as resumable jobs. Show scope, progress, evidence, budget, cancel and retry. Preserve claim-level links in saved outputs. Verify quotes against originals and counts through database queries. Mark interpretation, contradictions and unknowns. An agent may recommend a decision. Only authorized approval changes its status.

**Exit** — Replay the original-intent and Gemini questions with misleading early dates, unrelated instructions and unknown models. Fail the release if a model claims verified authorship without evidence, presents a sample as exhaustive, invents a quote or turns an example into the requested product. Run a separate authorized live-provider smoke test with synthetic data.

## Release 6 — Deliver one usable environment

**Owner — Product and frontend.** Ship the corresponding interface with each earlier milestone. Use this release to verify the complete journey.

- **Workspace** opens first. Add material, find work, resume an idea, inspect sources and build outputs in place. Keep the composer accessible, panels independently collapsible and one primary scroll area. Mobile opens the active work first.
- **Library** owns original threads, branches, files, projects, maps and timelines. **Review** owns exceptions and proposed decisions. **Overview** shows reconstruction, indexing, missing items, unresolved links and recent progress by actual source. Each number opens its filtered records.
- **Tools and Settings** show available agents, device pairing, sync scope, privacy, model mode, usage limits and automation history. Hide unavailable actions or explain how to enable them. Use one guided Prompt Engine inside and outside the dashboard. Preserve snippets, system prompts and thread actions.
- Start automation with import received, file resolved, recurring issue detected and brief approved. Prefer internal jobs for routine work. Preview external destinations and payloads before enabling optional workflows. Log delivery and prevent duplicate sends.
- Add coding, creative and external execution after the evidence-to-brief journey passes. Give each runtime scoped inputs and an isolated working location. Review diffs, test results and artifacts before publishing. Keep the original archive read-only to execution tools.

**Exit** — Desktop and phone journeys cover import, search, evidence, approval, saved work, reload and reopening the original. Verify keyboard navigation, long titles, no hidden dialogs, no conflicting scrollbars and no links lost when editing under another idea.

## Component decisions

| Decision | Use and qualification |
|---|---|
| Keep and extend | Existing importers, work packages, SQLite full-text search, model gateway, spending ledger, Workspace, companion and adapter interfaces. Measure duplicated paths before retiring any |
| Prototype against a measured gap | Docling for difficult documents, Cytoscape.js for focused maps, pgvector or a local vector index for missed paraphrases. Require a measurable improvement over the baseline and account for storage and CPU |
| Compare after internal tools exist | Hermes or a DeepSeek harness against existing orchestration on the same evidence jobs. Evaluate OpenCode and Goose for scoped execution. Visibility, permissions, quality and cost decide adoption |
| Separate optional products | Handy for local dictation, Vane for opt-in external research, Open WebUI for an interface comparison, n8n or Activepieces for external automation, ComfyUI and HyperFrames for later creative work |
| Hold pending identification | Obtain exact repositories for Vein and HyperAgent. Do not assume Vane is the visual knowledge system |

Before bundling or hosting anything, record the exact upstream version, license, notices, branding, commercial and hosted-use terms, model weights, dependencies, telemetry, maintenance and removal path. Resolve n8n embedding and Open WebUI branding specifically. Keep third-party systems replaceable. No dependency or public release is approved by this table.

## Migration, privacy and operating cost

1. **Inventory existing accounts first.** Determine which imports retain raw originals, which have only flattened text and which have recoverable file references. Rebuild from retained sources when possible. Ask only for specific missing parts. Never invent lost branches or require a blanket reupload.
2. **Rehearse on an isolated copy.** Back up the database, originals, attachments and link mappings consistently. Verify restore. Build additive versioned tables and a shadow index. Map old IDs to new records, keeping URLs, approvals, rejections, signatures, projects, access rules and output versions intact.
3. **Compare before switching.** Reconcile counts by source, inspect changed records, verify file hashes and run the answer key. Replay changes since the snapshot. Switch reads per workspace behind a flag. Retain the previous read path and a change log for rollback. Revert on missing data, permission mismatch, broken links or resource exhaustion. Rehearse rollback with new writes present.
4. **Respect data boundaries.** Local-only mode must pass a network-disabled journey. Hosted archives and external model use require clear disclosure. Personal keys still send selected content to the chosen provider. Prevent silent fallback, enforce the emergency stop, budget and plan rules, and test team permissions through search, attachments, exports and agents. Treat imported instructions as source material.
5. **Control cost.** Parse, hash, reconcile and index without paid model calls. Cache derived work by content, parser and model version within the workspace. Measure bytes and time per stage, peak RAM, disk expansion, tokens and cost per completed task. Require an estimate and explicit opt-in for archive-wide paid enrichment. Benchmark the target VM before resizing or adding services.
6. **Prepare for open source separately.** Confirm ownership and choose a project license. Audit repository history for secrets and personal data, review dependencies, publish synthetic fixtures, adapter documentation, contribution rules and repeatable CI. Keep customer data and private evaluation corpora out of the public tree.

## Release scorecard

These are proposed acceptance targets. Record hardware, corpus, build, elapsed time, failures and exclusions beside each result.

| Measure | Gate |
|---|---|
| Import accounting | 100% of selected parts and inventoried members have an outcome. Zero silent omissions |
| Reconstruction | Exact branch paths and message order on the answer key. All available explicitly mapped files recover with matching hashes. Zero false automatic attachments |
| Recovery | Restart, out-of-order parts and repeat import produce identical logical results. No lost edits or approvals |
| Retrieval | All known exact-match cases found. At least 90% of 50 or more human-labeled natural-language queries find a relevant source in the first five results. Report misses by source |
| Correlation | At least 95% precision and 85% recall on a held-out labeled set of cross-platform continuations including hard negatives. Report sample size and errors. No destructive auto-merges |
| Evidence | Every quoted span matches. Every asserted verified claim opens supporting evidence. Unsupported cases remain explicitly unresolved |
| Usability and speed | Proposed p95 first search page under two seconds on the agreed target corpus and hardware. Record cold and warm runs, including during import. No mandatory per-thread triage |
| Privacy and resilience | Zero cross-workspace leakage, zero unexpected outbound calls in local-only mode, verified backup restore and rollback |

**First engineering handoff** — Submit the synthetic two-shard fixture, selection receipt for fourteen parts, before-and-after reconstruction report and working Library view together. Demonstrate a fork, a file-only message, an ambiguous attachment, a missing file repaired by a later part, and a restart. Follow with the authorized full-size benchmark. Do not expand agent capabilities until the relevant source and retrieval tests pass.
