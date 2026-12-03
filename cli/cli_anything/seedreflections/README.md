# cli-anything-seedreflections

Agent-native, `CLI-Anything`-compliant command-line interface and stateful REPL for **SeedReflections**.

Talks directly to your real local (`http://127.0.0.1:8476`) or hosted (`https://seedreflections.com`) SeedReflections Control Plane with universal `--json` output for AI agents (Claude Code, Codex, OpenCode, Goose, Cursor, Antigravity) and clean tables for humans.

## Install Locally

```powershell
pip install -e ./cli --no-build-isolation --no-deps
```

This installs both `seedreflections` and `cli-anything-seedreflections` on your PATH.

## Quickstart

```powershell
# 1. Start the unified SeedReflections server from ANY folder
seedreflections server start

# 2. Check health, capabilities, and honest model options
seedreflections status
seedreflections models

# 3. Discover local AI history folders with SeedBridge
seedreflections seedbridge discover --json

# 4. Search your archive and read a conversation
seedreflections archive search "pricing" --json
seedreflections archive show <conversation_id> --json

# 5. Stream a Workspace turn attaching a source and/or local file
seedreflections --json work ask "Draft an execution plan" --attach <conv_id> --file notes.md

# 6. Create, edit, export, or sign durable work artifacts
seedreflections artifact list
seedreflections artifact export <artifact_id> --out plan.md

# 7. Enter interactive stateful REPL (default when called with no arguments)
seedreflections
```

## Global Flags

| Flag | Purpose |
|---|---|
| `--json` | Emit deterministic machine-readable JSON (stdout) and structured errors (`exit 1` general, `exit 2` for `409 Conflict`) |
| `--server URL` | Override server URL (or persist with `seedreflections session use-server <url>`) |
| `--token TOKEN` | Bearer token for hosted SeedReflections deployments (or `SEED_REFLECTIONS_TOKEN`) |
| `--session-file PATH` | Use an isolated CLI session state JSON file |
