# Workroom agent adapter: proposed implementation contract

**Status:** Original proposal and decision record. The later local implementation is described in [LOCAL_COMPANION.md](../../docs/LOCAL_COMPANION.md). The job, pairing, guarded MCP read, Workspace panel, and pinned worker now exist behind a default-off flag. A deterministic end-to-end journey passed; a real local model and public deployment remain unverified. The dated implementation notes below are retained as history, not current status.

## Product journey

1. The person opens an idea or conversation in the existing Workspace and chooses an available agent/model. SeedReflections shows the selected sources, intended tools, and where execution will run before the turn starts.
2. The person asks for work. SeedReflections creates a workspace-scoped job and hands the runner only the selected task and a narrow proxy grant. The SeedReflections grant stays in the local companion proxy and must expire quickly and be revoked. Progress streams into the same Work tab. SeedReflections keeps the current idea, project, and session IDs as its own records.
3. The runner searches and reads SeedReflections through its MCP endpoint. The Work tab shows the actual source calls and source passages used. Model prose is not treated as verified provenance.
4. If a tool needs a person, the Work tab shows the exact request card from the runner's conversation, its target and effects, and Allow/Deny. A generic `needs-input` job notice is insufficient. A declined request is recorded, and the action does not run.
5. When the runner returns an output, SeedReflections checks the recorded tool calls and source IDs, then creates a **draft** tied to the current project/idea. The user reviews and edits it through the existing artifact and decision flow. A runner cannot accept a finding, record a final decision, or publish a result by claiming it did so.
6. The saved job, draft, citations, and review outcome remain available when the person returns. Cancel, timeout, model failure, and grant revocation are visible states, not silent fallbacks.

## Verified in the local proof

- The published OpenMausBot 0.1.175 runner can use SeedReflections' existing read-only MCP tools to search and read a synthetic source. The test inspects the runner's tool activity and independently checks the quoted passage and citation.
- The runner emits job progress; a question pauses with `needs-input`. The exact question is on the conversation request card, not in the headless job summary.
- In Ask mode, Deny prevents a read-only source tool from running. A fresh task proceeds through search and read after the person allows each request.
- The extracted `local_companion.mjs` enforces a loopback runner URL, a dedicated Ask-mode profile with computer access off and exact tool selectors, and a fresh-card check before Allow/Deny. Its boundary checks pass locally. It is an experiment module, not a product API.
- `companion_jobs.py` stores a selected-conversation, paired-device job and append-only state events in a workspace-scoped SQLite database. Its compare-and-swap transitions survive reopen and prevent a second runner from claiming the same queued job. The signed-in create/list/detail routes now exist behind `SEED_REFLECTIONS_COMPANION_ENABLED=1`; they do not start a runner.
- `companion_pairing.py` stores one-time ten-minute pairing-code digests and revocable thirty-day device-token digests, scoped to a workspace owner. Concurrent claim, expiry, cancellation, and foreign-owner checks pass locally. Signed-in pairing request/cancel/device-revoke and one-time claim routes now exist behind the same default-off flag. A paired device token still has no archive access or outbound job channel.
- `scoped_mcp_proxy.py` holds the workspace-wide MCP grant outside the runner and exposes only `read_conversation` for an explicitly selected conversation ID. Wrong IDs and other tools are rejected before forwarding. A synthetic runner turn completed through the proxy and saved a source-linked draft. The signed-in token route can now mint a grant for 1–60 minutes, and the fixture used a 15-minute grant. Automatic per-job revocation still needs product integration.
- In the same synthetic turn, the exact-tool, computer-off profile paused for an Ask-mode permission card before reading the selected conversation; Allow resumed the read. A second scoped turn's Deny stopped the read. Revoking the upstream grant made the proxy's subsequent selected read fail.
- A test harness can save the returned text through the existing SeedReflections artifact API with a conversation ID and read that draft back. The runner itself does not write through MCP.
- These facts were verified with a deterministic model and synthetic source. The real Claude test reached Anthropic, which refused it because the account had insufficient API credit; real inference remains unverified.

## Proposed adapter boundary

| Owner | Responsibility |
| --- | --- |
| SeedReflections | Account and project authorization, selected source scope, grant mint/revoke, job record, source verification, draft persistence, human review, usage accounting, and UI. |
| Runner adapter | Start/stop one bounded task, translate its progress and request cards, and return text plus tool activity. It cannot choose a workspace or approve itself. |
| Model provider | Inference only. Its key does not grant history or tool access. Credentials stay with the appropriate trusted proxy or user-owned local runtime. |

Proposed internal job states: `queued`, `running`, `needs_input`, `completed`, `failed`, `cancelled`, `expired`. Each event needs a stable job ID, workspace ID, source context ID, sequence number, timestamp, event type, and a safe payload. A `needs_input` event references the exact request card and expires if the job or session is cancelled. Only the signed-in workspace member with the correct role can respond; the response is bound to that card's request ID and current job generation. The adapter must recheck authorization at response time.

The first product slice should use **read-only source tools and draft output**. It should not enable shell, browser automation, outbound app writes, or an MCP write tool by default. Those need separately scoped tools, an isolated execution environment, and an action-specific approval proof. Tool availability should match the selected runtime's actual capabilities; the interface should not imply that every model can code, browse, or edit files merely because it can chat.

## Deployment paths and decision

**Local companion:** run the agent under the person's OS account, bind the transport to loopback, use a short-lived selected-workspace grant, and let SeedReflections display the result in its Workspace. This avoids placing arbitrary user code beside other customers' archives, but it needs a trusted desktop companion, installation/update flow, and reconnect behavior.

**Hosted isolated runner:** run one tenant/job inside a separately constrained container or VM with its own filesystem, restricted network and credentials, CPU/memory/time quotas, and destruction after completion. SeedReflections retains the durable job and artifact records. This needs a provisioning, observability, and cost model. The existing shared 2 GB web VM is not an adequate isolation boundary for general agent execution.

The founder chose a local companion as the first execution location, with one SeedReflections Workspace experience and a common job/event contract for a later isolated hosted runner. The initial proven tool set is read-only archive access with reviewed drafts. This choice does not establish hosted safety or authorize general shell, browser, and external write access.

## Acceptance gates before a product claim

1. A real configured model completes source search/read, produces a cited answer, and a user returns later to the same saved job and draft.
2. The existing Workspace, not a separate generic page, shows progress, exact request cards, source passages, gaps, and the final draft on desktop and phone.
3. Denial, approval, stale-card replay, cancellation, expired grant, wrong workspace, and viewer-role attempts all have end-to-end tests. No action runs after denial or revocation.
4. A draft is linked to the sources actually read. A false citation, missing source, or model-claimed tool call cannot be promoted as verified evidence.
5. A coding or external-action tool has a separate sandbox, scope and approval test before it appears as available. The hosted path additionally proves tenant and file isolation, credential separation, resource caps, and cleanup under failure.
6. Product copy and capability status name only the runtimes and tools that pass these gates in the deployed environment.

## Implementation order in the existing product

1. **Grant lifecycle:** the signed-in agent-token route now supports a bounded 1–60-minute lifetime, while existing connector requests still default to 90 days. Record the grant ID on the future job and revoke it on completion, cancellation, and normal shutdown. Expiry must stop access after a crash. Cover foreign-workspace and replay attempts in the product journey tests; expiry and revocation are already covered at the token route. The proxy remains the source-level boundary because the MCP grant has workspace-wide read scope.
2. **Durable local job:** `companion_jobs.py` now records selected workspace, idea or conversation, owner, runner kind, state, event sequence, grant ID, and final artifact ID. The product still needs authenticated routes, runner-version reporting, source validation at creation, live process heartbeat, an interrupted state after restart, and a retention rule consistent with the person's transcript-storage setting. Follow `work_sessions.py` and the existing `/api/v2/work/turn` lifecycle; do not let the runtime write directly to `workspace` data.
3. **Companion service:** package the pinned runner, `local_companion.mjs`, and `scoped_mcp_proxy.py` behind a user-owned local service. SeedReflections creates the job and selected-source grant; the service holds that grant and never passes it to the runner. Launch with Ask mode, computer off, exact tools, process limits, and a disposable working directory. Pair the hosted page and companion before exposing a button; the isolated proof has not established that browser boundary.
4. **Existing Workspace UI:** add the agent option to the current Work area in `consumer-dashboard.html`, beside the existing work session. Show execution location, actual model, selected sources, progress, exact permission card, and the draft. Keep Library, Review, and artifact editing in their current jobs. A reconnect loads the saved job rather than starting a duplicate.
5. **Evidence and review:** verify source IDs against successful tool activity before saving a draft through the existing artifact API. Keep model-supplied quotes as unverified text until checked against the original passage. Let the person accept or revise the draft using the existing review flow. No runner output becomes a decision or canonical source by itself.
6. **Release proof:** run the same journey with a real configured model and a representative archive, then test denial, stale approval, cancellation, crash and expiry, wrong workspace, account-role boundaries, and return after restart on desktop and phone. Only then enable the user-facing entry point. A hosted runner later implements the same job contract in a separate tenant-isolated execution environment.

**Restore boundary discovered during this slice:** the old server snapshot included every SQLite database, and `archive.db` holds session, integration, and model credentials. Restoring a pre-revocation snapshot could therefore restore old access. The local patch now excludes the separate MCP and device-token databases from new snapshots and discards them from older archives at restore. It also removes restored sessions, reset links, invitations, model credentials, and Drive authorization, and revokes API delivery connections while keeping accounts and archive content. A copy-based restore test confirms the old session fails, the account can sign in anew, imported conversation survives, and old integration is revoked. This change affects recovery behavior and must be reviewed before a production restore or deploy. The alternate credential-epoch design was considered; it would require key rotation and rollback coordination across several stores. Pairing routes remain unexposed.

### Pairing choice for the hosted Workspace

Two independent paths are available. Direct HTTPS-page-to-loopback requests keep the bridge small, but browsers gate access to `127.0.0.1` behind local network permission and CORS, and the behavior varies by browser and user setting. The alternative is for the installed companion to open an authenticated outbound connection to SeedReflections. The Workspace then talks only to its own HTTPS origin and receives job events from the server. This second path is the recommended product design because it preserves one web Workspace across browsers and puts account authorization, job ownership, and audit in SeedReflections. It requires a one-time device pairing, a narrow session token, server-side event relay, heartbeat/reconnect, and explicit disconnect. The server must never relay a broad workspace grant or accept a permission response from a different user/session. Neither path has been implemented or browser-tested here.

Browser basis: [Chrome Local Network Access guidance](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access) and [MDN Local Network Access](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Local_network_access).

The reproducible local test and its limitations are in [README.md](README.md).
