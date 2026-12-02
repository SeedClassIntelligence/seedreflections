# OpenMausBot agent runtime proof

The current optional local companion built from this proof is documented in [LOCAL_COMPANION.md](../../docs/LOCAL_COMPANION.md). The text below describes the earlier isolated fixture experiment and is retained for reproduction; it predates the feature-gated Workspace integration.

This is an **isolated integration experiment**, not a SeedReflections product route or a deployable hosted agent service. It changes no production data, server, account, or schema. It uses a synthetic SeedReflections conversation and a deterministic fake model; there is no real model inference.

## Reproduce on Windows

Use Python and Node 24 or newer. In this directory:

```powershell
npm.cmd ci --ignore-scripts --no-audit --no-fund
./run-proof.ps1 -NodePath 'C:\path\to\node.exe'
```

The PowerShell wrapper creates one temporary directory and removes it **after** the Node process exits; OpenMausBot's SQLite files can remain briefly locked on Windows while its processes leave. It retries cleanup and fails if the directory remains. On Linux or macOS, `node run-proof.mjs` can run directly.

To run the separate Ask-mode permission check, set `SEED_PROOF_GATE=1` for one invocation of the same wrapper. It confirms a source tool request waits for a person, Deny is recorded without that tool running, and a fresh request resumes through both source tools after Allow.

`local_companion.mjs` is the reusable **local runner boundary** extracted from the proof. It pins the dedicated bot to Ask mode, turns computer access off, permits only the four named SeedReflections read tools and two narrow helper tools, accepts only a `127.0.0.1` runner origin, reads the exact pending request card, rejects stale requests, and sends Allow/Deny back to the runner. Run its four boundary checks with `node --test local_companion.test.mjs`. This module is not yet wired into the SeedReflections Workspace or exposed as a product API.

At the repository root, `companion_jobs.py` and `companion_pairing.py` hold the next backend slice: durable workspace-scoped job/event records and one-time, revocable device pairing identities. Run `python -m unittest tests.test_companion_jobs tests.test_companion_pairing`. These modules are not HTTP endpoints, an outbound relay, or an installed companion. The pairing device token cannot call MCP. The existing signed-in agent-token route now accepts `expires_in_minutes` from 1 to 60 while retaining the old 90-day default; the selected-source fixture requests 15 minutes and revokes its grant after the run.

For the stricter **selected-source** path, set `SEED_PROOF_SCOPED=1` for one wrapper invocation. `scoped_mcp_proxy.py` holds the workspace-wide SeedReflections grant in a separate loopback process. OpenMausBot gets only a proxy bearer and sees one `read_conversation` tool. The proxy permits only the conversation ID selected before the task. The proof checks that another ID is refused, that the runner pauses before the read, and that Allow resumes it to cite the selected source and save a linked draft. A second run checks that Deny prevents the selected read. Finally, it revokes the upstream grant and checks that even the selected read fails. Run the proxy's three boundary tests with `python -m unittest -v test_scoped_mcp_proxy`.

The selected-source path now combines the exact tool list, computer access off, Ask mode, and the proxy. Its Allow, Deny, grant revocation, source citation, and saved-draft checks passed on Windows with the deterministic fixture.

`mcp-probe.mjs` is a smaller transport check that downloads only OpenMausBot's remote MCP client at pinned revision `aaa0d18948e2122adb4b25403d77328f2e20620c` and verifies its SHA-256 before importing it. Run it with `node --experimental-strip-types mcp-probe.mjs`.

## What the full proof does

1. Starts SeedReflections with a temporary archive containing one synthetic conversation, then creates a 15-minute workspace-scoped read-only agent grant.
2. Starts a deterministic OpenAI-compatible fixture model and OpenMausBot 0.1.175 with only that model and SeedReflections MCP configured. No real provider account or key is used.
   The child processes get a minimal environment and a temporary home directory; they do not inherit this computer's model keys or agent logins.
3. Uses OpenMausBot's published headless CLI to pick the model and run one new task. The fixture model waits for the SeedReflections tools to become available, calls `search_archive`, then `read_conversation`, and returns a cited draft.
4. Checks the runner's **actual activity record** for both successful source calls. Independently reads the original source, checks that the returned text contains its passage and exact title/message citation, then saves the reply through SeedReflections' artifact API as a draft with the source conversation ID.
5. Reads the artifact back and checks its status, content, and source ID. Temporary processes and data are removed.
6. Runs a second scripted task that asks the person a question. It checks that OpenMausBot returns `needs-input` with a generic approval notice instead of silently proceeding. The headless CLI's job view does not include the exact question text; the proof fetches the conversation's request card and checks its subtitle contains the exact question. The CLI also emits start and completion progress while the first task runs.

Observed on Windows on Nov 21, 2026: `state=completed`, both source calls recorded, source citation matched, and the saved draft retained its conversation ID. Start and completion progress arrived, and the separate question task paused at `needs-input`. The PowerShell wrapper completed with exit code 0. The standalone MCP client negotiated version `2025-06-18` and listed all four SeedReflections read tools. This demonstrates that **the published OpenMausBot runtime can call SeedReflections' existing plain JSON MCP endpoint directly**; no transport bridge was needed for this local proof.

The separate Ask-mode check also passed on Windows: the runtime paused with an approval card before calling the scoped SeedReflections source tool. A Deny response was accepted and recorded, and the source tool did not run. A fresh task then paused for each source permission; Allow resumed it through search and conversation read. It uses the deterministic model and synthetic source. Approval of a consequential write or shell command was not tested.

The dedicated profile uses exact MCP tool selectors. In this OpenAI-compatible driver, narrowing the catalog removes the usual `find_tool` bridge, so the deterministic model calls an allowed, read-only `list_models` helper while SeedReflections' optional MCP server joins the turn. No broad `native:*`, `mcp:agents:*`, or `mcp:seedreflections:*` selector is used. The source-read proof passes with this profile; the server's read-only MCP grant remains the independent access boundary.

In the selected-source proof, the proxy enforces the source boundary before forwarding to SeedReflections. The broad token is active only in the temporary SeedReflections fixture, expires after 15 minutes, and is destroyed with it. The runner paused before the selected read, resumed after Allow, and stopped on Deny in a separate run. After upstream revocation, the proxy could no longer read the selected source. A real local companion still needs automatic grant creation and revocation on exit or crash recovery before it handles a person's archive.

An optional `SEED_PROOF_REAL_MODEL=1` run uses `real_model_proxy.py`: only that local proxy receives `ANTHROPIC_API_KEY`; the runner receives a loopback URL and dummy key. The proxy caps model calls and response tokens, and exposes only source retrieval tools. **This path has not passed.** On Nov 21, 2026, Anthropic returned HTTP 400 with `invalid_request_error` and stated that the account's credit balance was too low. No real model completed a source call. Do not infer real-model compatibility from the deterministic pass.

## Boundaries still unproved

- The model was scripted. No Claude, Codex, Hermes, Qwen, or other real model reasoned over the source. A real provider or local model is the next functional test.
- The result was saved by the harness after checking the runtime output. The SeedReflections workroom does not yet start or stream an OpenMausBot session, show its approval cards, or offer a user review action on the returned draft.
- The source was synthetic and small. Large imports, audio/video, source selection across projects, and return sessions were not tested.
- The selected-source proxy is a local experiment. It is not yet wired to a signed-in user's source picker or durable job. Existing connector grants still default to 90 days; the new companion request can choose 1–60 minutes, but each grant remains workspace-wide inside the proxy. Product code still needs to mint, track, and revoke it automatically.
- The fixture was one local workspace. Hosted tenant separation, per-user process/file isolation, credentials, runtime costs, and permission behavior were not tested. OpenMausBot's own self-hosting notes identify shared-server Full access and readable engine credentials as unresolved gaps. Do not place it beside live user archives or expose this setup to customers.
- SeedReflections' current MCP grant is read-only. Scoped write tools and OAuth consent remain future connector work; this proof uses the local artifact REST API for the write-back.
- A human question handoff and Ask-mode denial and approval of read-only source tools were exercised. No permission approval for a consequential action was exercised. A bounded action request, denial, and approval need a separate proof before write or computer tools are exposed.

SeedReflections remains the authority for accounts, archive data, source IDs, human review, and saved artifacts. Any future agent runner should receive only a selected workspace's context and return a draft with explicit source references. The runner's own claims of completion are insufficient; SeedReflections must verify the tool record, source references, and persisted result.

References: [OpenMausBot headless CLI](https://github.com/milind-soni/OpenMausBot/blob/main/docs/headless-cli.md), [custom MCP servers](https://github.com/milind-soni/OpenMausBot/blob/main/docs/custom-mcp-servers.md), [self-hosting security boundary](https://github.com/milind-soni/OpenMausBot/blob/main/docs/self-hosting.md), [licensing](https://github.com/milind-soni/OpenMausBot/blob/main/LICENSING.md), and SeedReflections' `PRODUCT.md` and `CONNECTOR_ARCHITECTURE.md`.
