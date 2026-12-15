# SeedReflections — Canonical Platform

> Find every lost idea in your AI conversations.

**SeedReflections** imports complete AI conversation exports and documents, preserves their source evidence, maps reviewable ideas and decisions, and provides a workspace for continuing the work.

## One canonical home

See the [SeedReflections archive and workspace build plan](docs/SEEDREFLECTIONS_BUILD_PLAN.md) for proposed changes, release tests and migration safeguards.

This repository's `main` branch is the single source tree for the public site, consumer Workspace, administration, local and hosted server, deployment, tests, and integration experiments. The root `consumer-dashboard.html` is the actual consumer interface; `index.html` is the public site; `admin-dashboard.html` is the admin interface. `python -m scia_api` serves all three with the embedded Workspace and the legacy compatibility layer. `deploy/` contains the persistent-server deployment and recovery scripts. `tests/` holds product and regression checks.

`docs/LOCAL_COMPANION.md` explains the optional agent companion and its current limits. Its implementation is in `companion_*.py` and `experiments/openmausbot-spike/`. `experiments/runtime-spike/` preserves the earlier OpenCode transport proof. `experiments/design/workroom-prototype.html` is a historical design reference, **not** another product entry point or an alternative dashboard. Keep new product work in the root app and supporting modules; keep disposable proofs in `experiments/`. Do not treat experimental code as a deployed capability.

The authoritative product definition, consumer journey, capability inventory, tier truth, and public-claims rules are maintained in [PRODUCT_CAPABILITIES_AND_TIERS.md](PRODUCT_CAPABILITIES_AND_TIERS.md).

This repository is independent of the Seed Reflections Code Indexer repository.

---

## Folder Structure

```
seedreflections/
├── consumer-dashboard.html ← Main dashboard UI (seeds, garden, chats)
├── admin-dashboard.html    ← Admin panel
├── index.html              ← Landing and setup page
├── about.html              ← Platform info & philosophy
├── js/
│   └── platform.js         ← Frontend platform client
├── server.py               ← Unified local/hosted/enterprise runtime
├── archive_store.py        ← Local archive persistence and evidence analysis
├── tenant_archive_store.py ← Tenant-isolated hosted archive persistence
├── workspace_store.py      ← Normalized workspace persistence
├── auth_store.py           ← Hosted authentication and sessions
├── start.bat               ← Quick start script for Windows
├── data/archive.db         ← Authoritative SQLite database (created at runtime)
├── Dockerfile              ← Non-root production container
└── .env.example            ← Deployment configuration contract
```

---

## Setup & Running Locally

1. Install the Python dependencies with `python -m pip install -r requirements.txt`.
2. In `web/`, run `npm ci` and then `npm run build` to build the dashboard Workspace. Rebuild after frontend changes.
3. Back at the repository root, run `python -m scia_api` on Windows, macOS or Linux. This is the same entry point as the production container. Running `python server.py` alone omits the embedded Workspace assets.
4. Open [the local dashboard](http://127.0.0.1:8476/consumer).

## Container deployment

Run `docker compose up --build`. The application listens on port `8476`, stores all mutable state in the `seed-reflections-data` volume, runs as a non-root user, and exposes `/api/v2/health` for orchestration health checks.

For hosted or enterprise mode, copy `.env.example` into your deployment secret/configuration system. Set an explicit `SEED_REFLECTIONS_PUBLIC_ORIGIN`; startup rejects wildcard or missing origins outside local mode. Do not bake `.env`, databases, uploads, or source evidence into the image.

Hosted BYOK additionally requires `SEED_REFLECTIONS_CREDENTIAL_MASTER_KEY`, a URL-safe base64-encoded 32-byte key injected by the deployment secret manager. It must not be committed, stored in SQLite, included in backups, or exposed to the browser. Model credentials are encrypted with per-credential data keys before persistence; hosted credential writes fail closed when the master key is unavailable.

Public hosting uses `docker-compose.prod.yml` and the TLS reverse-proxy boundary documented in [DEPLOYMENT.md](DEPLOYMENT.md). The application port stays private in that configuration.

## Persistence and recovery

SQLite is authoritative. `seeds.json` is retained only as legacy migration evidence. Hosted tenant backups include normalized workspace state, archive records, review state, relationships, and preserved source files. Restore verifies the package checksum and every source digest before changing tenant state.
For large hosted archives, `GET /api/v2/backup/download` creates a disk-backed ZIP and streams it in bounded chunks instead of base64-expanding source files in application memory.
New containers set `SEED_REFLECTIONS_MIGRATE_LEGACY=0` and therefore start with an empty workspace. Set it to `1` only when intentionally performing the one-time migration of an existing `seeds.json` installation.

## Direct API connections

The **Bring In History → Direct API connections** panel creates a scoped connection token for an AI platform, agent, automation, or integration service. The token is shown once and stored only as a SHA-256 digest. Deliveries enter the same normalized Archive Map used by uploads and synchronized folders.

### SeedBridge

SeedBridge is the read-only desktop connection layer behind **Workspace → Add or connect**. It discovers supported local AI-work sources (currently Codex, Claude Code, Claude Cowork, Cursor, and explicit user-selected folders), previews eligible content before authorization, records the consumer's selected scope, and incrementally synchronizes changed files through the same normalized ingestion pipeline used by uploads. Content hashes prevent unchanged files from being re-imported. SeedBridge never modifies the source and does not claim access to cloud-only chat history.

Inspect the running bridge with `GET /api/v2/seedbridge`. Hosted workspaces return `desktop_bridge_required` until the local bridge is installed and paired.

The installable companion is `seedbridge_client.py` (`seedbridge.bat` on Windows). A consumer creates a scoped connection in **Workspace → Add or connect → Direct connection**, copies the one-time token, and then runs:

```powershell
seedbridge pair --server https://your-seed-reflections.example --token sr_live_...
seedbridge discover
seedbridge preview --provider codex --path "C:\path\to\sessions"
seedbridge connect --provider codex --path "C:\path\to\sessions" --authorize
seedbridge sync
seedbridge status
```

Remote pairing requires HTTPS. Pairing validates the scoped token before saving configuration. On Windows, the companion protects the token with the current user's DPAPI account boundary; if OS-backed protection is unavailable, it stores no token and requires `SEEDBRIDGE_TOKEN` in the process environment. Connecting a source is always a separate, explicit authorization step, and synchronization is limited to eligible JSON/JSONL conversation files under that selected root.

Send JSON to `POST /api/v2/integrations/import` with `Authorization: Bearer <connection-token>`. Accepted payloads are:

```json
{"conversations":[{"id":"thread-1","title":"Research","messages":[{"role":"user","content":"An idea"}]}]}
```

```json
{"conversation":{"id":"thread-1","title":"Research","messages":[{"role":"user","content":"An idea"}]}}
```

```json
{"id":"thread-1","title":"Research","messages":[{"role":"user","content":"An idea"}]}
```

Manage connections through `GET /api/v2/integrations`, `POST /api/v2/integrations`, and `POST /api/v2/integrations/{id}/revoke`. Revocation stops future deliveries but preserves already imported evidence.

## Team workspaces

Hosted workspaces support owner, editor, and viewer memberships when `SEED_REFLECTIONS_TEAM_ENABLED=1`. Owners create email-bound, one-time invitation links in **Settings → Workspace Team** and manage member roles. Editors can import, analyze, and change workspace material. Viewers can read the shared workspace but every v2 mutation is rejected at the server authorization boundary. A user may retain memberships in multiple workspaces and switch without losing their original workspace. The final owner cannot be removed or demoted.

---

## Cryptographic Seed Signature Integration

*   **SDK Loaded**: The frontend automatically loads the Seed Signature SDK statically.
*   **Sign Seed**: Click the **✍️ Sign Seed** button on any unsigned seed in your dashboard.
*   **Session Endpoint**: The backend `server.py` handles the server-to-server POST request to exchange platform API keys for widget session tokens.
*   **Verification persistence**: Once signed, the backend registers the verified signature status and certificate mapping in the authoritative SQLite workspace. `seeds.json` remains legacy migration evidence only.
*   **Graceful Fallback**: If the external authority is offline, the signing flow fails closed and notifies you gracefully.
