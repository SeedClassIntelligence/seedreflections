# Local agent companion: implementation status and operator guide

**Status (Nov 22, 2026): experimental, disabled by default.** This slice runs OpenMausBot 0.1.175 on the person's computer with an OpenAI-compatible model listening on `127.0.0.1`. It does not provide Claude Code, Codex, shell, browser automation, arbitrary coding, multimodal work, or a hosted agent service. A deterministic model and synthetic source passed the complete journey; no real model inference passed yet. The existing Workspace assistant remains available.

## Consumer journey

1. In the Workspace, choose **Local agent**. Pair one computer using a one-time code. The code expires after ten minutes and can be cancelled. SeedReflections stores only a digest of the resulting revocable device token.
2. Choose an imported conversation and write a task. The Workspace creates a durable job linked to that source, optional focused idea, owner, and paired device. The companion polls outbound from the computer; the browser does not call localhost.
3. The companion starts OpenMausBot in a disposable directory with an Ask-mode profile, computer tools off, and only the selected conversation read tool. Its local proxy holds a 15-minute job grant; the agent sees only a separate proxy bearer. SeedReflections independently checks the job, source ID, and latest human permission decision on every MCP read.
4. The exact permission card appears in the Workspace. **Allow once** permits one selected-source read; Deny prevents it. A stale card or cancelled job cannot be approved. Closing the panel does not approve anything.
5. On success, SeedReflections checks that the quoted message was returned by its own MCP read and that the quote matches the original text. The user reviews the returned draft and explicitly saves it as a Work artifact. The quote match does **not** verify all other claims in model prose.
6. The job, events, and draft survive a page reload. The source grant is revoked on completion, failure, cancellation, device revocation, or expiry. The device can be revoked from the Workspace.

## Local setup for a test installation

Use Node 24+, Python, and a local OpenAI-compatible model service. In `experiments/openmausbot-spike`, run `npm ci --ignore-scripts --no-audit --no-fund` to install the pinned OpenMausBot package. In the SeedReflections server environment set `SEED_REFLECTIONS_COMPANION_ENABLED=1` and restart the app. **Do not turn this flag on in the public deployment yet.** Install and start a local model yourself, then set `SEED_COMPANION_MODEL_ID` to its exact model ID. The default model endpoint is `http://127.0.0.1:11434/v1`; `SEED_COMPANION_MODEL_URL` can select another `127.0.0.1` port with `/v1`. Set `SEED_COMPANION_SERVER` to the SeedReflections HTTPS origin, or to `http://127.0.0.1:<port>/` for a local server. Start `node companion-worker.mjs` and enter the pairing code shown in the Workspace. The process must remain open for queued work. Its device token is held in process memory for that session; restarting requires pairing again unless a device token is supplied securely through `SEED_COMPANION_DEVICE_TOKEN`. Do not paste a token into a command line, repository, or chat.

The worker never receives a model provider account key. This version only accepts an already-running loopback model service. It does not install, manage, or assess the model's quality. OpenMausBot and the selected-source proxy receive temporary home and data directories. The worker's disposable files are removed after each job.

## Verification run

From the repository root:

```powershell
python -m unittest tests.test_companion_routes tests.test_companion_jobs tests.test_companion_pairing tests.test_companion_browser tests.test_mcp_endpoint tests.test_restore
node --test experiments/openmausbot-spike/local_companion.test.mjs experiments/openmausbot-spike/companion-worker.test.mjs
node experiments/openmausbot-spike/companion-journey.mjs
$env:SEED_COMPANION_PROOF_DENY='1'; node experiments/openmausbot-spike/companion-journey.mjs; Remove-Item Env:SEED_COMPANION_PROOF_DENY
```

The journey scripts use a temporary server, imported synthetic conversation, and scripted model. The Allow run checks pairing, job claim, actual OpenMausBot permission handoff, one source read, quote verification, and an artifact readback. The Deny run checks that no source read or artifact occurred. These are transport and lifecycle proofs, not evidence that a capable model performs the user's work well.

## Release boundaries

- A real local model must complete the same journey on a representative archive, with output quality and latency assessed by a person. No local model endpoint was responding during this build.
- The worker is a script, not yet a signed desktop installer or managed background service. Reconnect, updates, model selection in the UI, and interrupted-job recovery need product work.
- The Workspace currently shows job state, exact read approval, and a quote-matched draft. It does not stream individual model tokens, expose all source passages in the companion panel, or offer coding/computer actions.
- A public hosted runner needs tenant-isolated execution and a separate security and cost proof. The current web VM must not host general agent processes.
- Restore intentionally invalidates recovered sessions and integration/model/Drive credentials, including companion and MCP grants. Accounts and archive data remain; users sign in and reconnect providers after recovery. Review this recovery change before any production deploy.

This feature flag remains off in normal deployments. A passing test suite alone does not authorize enabling it publicly.
