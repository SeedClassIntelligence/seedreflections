# SeedReflections — Canonical Platform

> **Your AI work is scattered. Bring it back together.**

**SeedReflections** (Seed-Class Intelligence Architecture) is a unified local-first and hosted workspace for recovering, correlating, reviewing, and continuing AI work across **ChatGPT, Claude, Gemini, Codex, Cursor**, documents, and screenshots—with strict evidence provenance, human review boundaries, an agent-native CLI, and pluggable local companions.

Live site: **[https://seedreflections.com](https://seedreflections.com)**

---

## Key Capabilities

- **Streaming AI Playground (`/consumer` & `/app`):** Full-screen Dark & 1-click Crisp Light Workspace with `@`-mentionable archive & SeedBridge sources, inline Paste Notes, persistent Work Sessions, and a slide-open **Deliverable Canvas** (`Preview`, `Edit`, `Diff` with HTTP `409` stale-edit protection, `Source`, and `Continuity`).
- **Cross-AI Idea Continuity (`⇄ Idea Continuity`):** Scans the full workspace archive across ChatGPT, Claude, Gemini, and Codex using IDF-weighted concept similarity and timeout-handoff detection, compares how each model understood the same evolving idea with verbatim `#ordinal` citations, flags agreements vs. divergences, and lets you explicitly confirm a cluster into a **Recovered Seed** artifact.
- **Multimodal Image Vision:** Drag-and-drop, `+` upload, **Ctrl+V screenshot paste**, or CLI `--image` support delivering validated base64 vision blocks to **Claude (Anthropic), Gemini, OpenAI, and local Ollama vision models** while keeping persistent session storage clean.
- **Model Freedom (`SeedReflections AI` vs. `Use my own model account`):** Start immediately with server-managed **SeedReflections AI** (with spending ledger, monthly budget cap, and emergency kill switch) or switch anytime to your own encrypted **Gemini, Claude, or OpenAI** key in Settings—or run privately on local **Ollama**. Platform keys and personal keys are strictly isolated.
- **SeedBridge Anywhere (CLI-to-Cloud Read-Only Sync):** Self-contained desktop sync inside the `seedreflections` CLI (`pair`, `discover --local`, `preview`, `connect --authorize`, `push`, `watch`) with Windows DPAPI / `0o600` token protection, HTTPS enforcement for remote servers, symlink escape blocking, SHA-256 deduplication, and live SSE Workspace notifications.
- **Agent-Native CLI (`cli-anything-seedreflections` / `seedreflections`):** Built to the `HKUDS/CLI-Anything` standard (Apache-2.0) with universal `--json`, stateful undo/redo sessions, interactive REPL, and packaged agent manual ([SKILL.md](skills/cli-anything-seedreflections/SKILL.md)).
- **Pluggable Local Companions & MCP:** Pair local **OpenCode (MIT)** and **Goose (Apache-2.0)** runtimes with explicit permission cards (`archive_read_draft` / `project_sandbox`), plus a standard **MCP** endpoint with **RFC 9728** OAuth protected-resource discovery and OAuth 2.1 PKCE connectors (Google Drive, GitHub).
- **Cryptographic Seed Signature:** Binds exact artifact SHA-256 digests and automatically flags `signed_then_edited` drift if content changes after signing.

> **Radical Honesty Boundary:** SeedReflections makes no universal cloud-history claim. History enters only via exports, documents, pasted chats, user-authorized read-only SeedBridge local folders, or explicitly permitted integrations. A model API key runs new tasks inside SeedReflections—it does not import past chats from that provider.

---

## Repository Architecture

This repository's `main` branch is the single canonical source tree for the public site, consumer AI Playground, admin console, unified FastAPI + legacy bridge backend, CLI, deployment kit, and tests:

```text
seedreflections/
├── scia_api/                     # Unified FastAPI Control Plane (`python -m scia_api`)
│   ├── app.py                    # App factory, S1 loopback/CORS guards, SSE & legacy bridge
│   ├── __main__.py               # Production Uvicorn entrypoint honoring TRUST_PROXY/HOST/PORT
│   ├── model_gateway_v2.py       # Streaming, native tools, Multimodal Vision & spend governance
│   ├── idea_continuity.py        # Cross-AI Seed correlation, handoff detection & comparison
│   ├── archive_bridge.py         # Unified archive & artifact sync across stores
│   ├── legacy_bridge.py          # In-process ASGI bridge for /, /consumer, /admin & SeedBridge
│   ├── event_bus.py              # Per-workspace SSE WorkspaceEventBus
│   ├── worker.py                 # Background async import & Pass-2 analysis worker
│   └── routers/                  # system, archive, review, artifacts, work, continuity, companion, connectors, mcp
├── scia_store/                   # Unified SQLite WAL+FTS5 & Postgres-parity schema + LocalBlobStore
├── scia_runtime/                 # Pluggable OpenCode (MIT) & Goose (Apache-2.0) companion adapters
├── scia_connectors/              # OAuth 2.1 PKCE framework (Google Drive, GitHub)
├── web/                          # Vite + React 19 + TypeScript frontend (/app SPA & embedded AI Playground)
├── cli/                          # Standalone `cli-anything-seedreflections` (`seedreflections`) package
├── skills/cli-anything-seedreflections/SKILL.md  # Agent skill manual
├── consumer-dashboard.html       # Full consumer platform shell hosting the embedded AI Playground
├── index.html                    # Public landing page (https://seedreflections.com)
├── comparison.html               # Product comparison page
├── admin-dashboard.html          # Admin console
├── server.py                     # Legacy HTTP/domain core (bridged in-process by scia_api)
├── archive_store.py              # Normalized archive & candidate review store
├── tenant_archive_store.py       # Tenant-isolated hosted archive store
├── auth_store.py                 # Hosted authentication, RBAC & team invitations
├── secret_store.py               # Encrypted credential storage (DPAPI / Fernet master key)
├── spend_ledger.py               # Fail-closed platform AI spend reservation & kill switch
├── deploy/                       # Persistent VPS setup, backup, restore & rollback-safe update.sh
├── Dockerfile                    # 2-stage Node 22 + Python 3.14 non-root production image
├── docker-compose.prod.yml       # Production Caddy TLS + private app network overlay
└── tests/                        # Unit, integration, security, CLI & browser test suites
```

The authoritative capability inventory and tier truth are maintained in [PRODUCT_CAPABILITIES_AND_TIERS.md](PRODUCT_CAPABILITIES_AND_TIERS.md).

---

## Quick Start (Local Unified Runtime + CLI)

1. **Install Python dependencies & the `seedreflections` CLI:**
   ```bash
   python -m pip install -r requirements.txt
   python -m pip install -e ./cli
   ```
2. **Build the frontend bundles (only needed when editing `web/`):**
   ```bash
   cd web && npm ci && npm run build && cd ..
   ```
3. **Start the unified server:**
   ```bash
   # Foreground
   python -m scia_api

   # Or via the CLI (background daemon with companion enabled)
   seedreflections server start -d
   ```
4. **Open the AI Playground:** [http://127.0.0.1:8476/consumer](http://127.0.0.1:8476/consumer) (or standalone SPA at [http://127.0.0.1:8476/app](http://127.0.0.1:8476/app)).

---

## Agent-Native CLI & SeedBridge Anywhere

Installable standalone from `./cli` on Windows, macOS, or Linux (zero server-repo dependencies required to sync to a hosted server):

```bash
# Inspect health, model availability, and workspace overview (add --json for agents)
seedreflections status
seedreflections models
seedreflections --json overview

# SeedBridge Anywhere — pair with local or hosted https://seedreflections.com
seedreflections seedbridge discover --local
seedreflections seedbridge create-token --name "My Laptop" --provider codex --pair
# Or pair to a hosted workspace using a one-time sr_live_ token:
seedreflections seedbridge pair --server https://seedreflections.com --token sr_live_...
seedreflections seedbridge connect codex "/path/to/.codex/sessions" --authorize
seedreflections seedbridge push --dry-run
seedreflections seedbridge push
seedreflections seedbridge watch --interval 15

# Cross-AI Idea Continuity (correlate ChatGPT, Claude, Gemini & Codex)
seedreflections continuity clusters --cross-platform
seedreflections continuity compare <conv_id_1> <conv_id_2> --synthesize
seedreflections continuity confirm --title "Recovered Seed" --conv <conv_id_1> --conv <conv_id_2>

# Streaming AI Workspace (with @-attachments, documents & Multimodal Image Vision)
seedreflections work ask "Summarize key architectural decisions" --image diagram.png
```

---

## Production Deployment (2-Stage Docker + Caddy TLS)

The [Dockerfile](Dockerfile) runs a 2-stage build:
- **Stage 1 (`node:22-alpine`):** Runs `npm ci && npm run build` inside `web/` to produce `web/dist` and `web/dist-embed`.
- **Stage 2 (`python:3.14-slim`):** Installs `requirements.txt` and `./cli`, configures non-root user `seed`, checks `runtime == 'fastapi_unified'` in `HEALTHCHECK`, and boots `python -m scia_api`.

For hosted production deployment (see [DEPLOYMENT.md](DEPLOYMENT.md) and [docs/DEPLOY_SMALL_SERVER.md](docs/DEPLOY_SMALL_SERVER.md)):
- Set `SEED_REFLECTIONS_DOMAIN`, `SEED_REFLECTIONS_PUBLIC_ORIGIN`, `ADMIN_PASSWORD` (12+ chars, fail-closed), `SEED_REFLECTIONS_CREDENTIAL_MASTER_KEY`, and SMTP settings in `/opt/seedreflections/.env` (never committed).
- Deploy updates with automatic pre-deploy backup, health verification, and rollback:
  ```bash
  sudo /opt/seedreflections/deploy/update.sh main
  ```
- Verify live release readiness externally:
  ```bash
  python release_check.py --origin https://seedreflections.com
  ```

---

## Security, Persistence & Governance

- **Persistence & Backups:** SQLite WAL + FTS5 is authoritative (with Postgres-parity migrations in `scia_store/sql/`). Backups capture consistent WAL snapshots and verify checksums before restore.
- **Scoped API Delivery (`POST /api/v2/integrations/import`):** Scoped `sr_live_` tokens are displayed once, stored as SHA-256 digests, protected via Windows DPAPI or `0o600` locally, revocable anytime, and publish live `archive.updated` SSE events on delivery.
- **Team Workspaces:** Optional hosted RBAC (`owner`, `editor`, `viewer`) via `SEED_REFLECTIONS_TEAM_ENABLED=1`, enforcing read-only boundaries for viewers server-side.
- **Seed Signature:** Cryptographically binds exact artifact SHA-256 digests and fails closed gracefully if the signing authority is unavailable.
