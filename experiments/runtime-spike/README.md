# OpenCode runtime integration spike

This is an isolated proof using the existing SeedReflections code. It changes no product route, database schema, deployment, or live user archive. The fixture creates a temporary local SeedReflections instance with a synthetic conversation.

## Reproduce

On Windows with Python, Node, and npm:

```powershell
npm.cmd ci --ignore-scripts --no-audit --no-fund
node mcp-smoke.mjs
```

The script creates an embedded OpenCode session, creates a scoped SeedReflections MCP grant, connects the host to `/mcp`, searches and reads the synthetic conversation, and saves a draft plan through SeedReflections' artifact API with the conversation ID retained. It reports only booleans, tool names, and the public default model ID. Secrets and source text are not printed. Temporary data is deleted at the end.

An optional `node mcp-smoke.mjs --agent` attempts a model-assisted turn using OpenCode's selected default model. A timeout exits nonzero. This is a diagnostic, not an acceptance test for SeedReflections.

## Observed on November 21, 2026

- The embedded host created a session and connected to the authenticated SeedReflections MCP endpoint.
- The four existing read-only tools were listed: `search_archive`, `read_conversation`, `list_findings`, and `list_ideas`.
- A source passage was returned with its original message number.
- A draft plan persisted with the original conversation ID.
- The optional agent turn timed out three times. It had only a user message, no tool call, and no answer. A default free model being listed did **not** establish that inference was working in this environment.
- npm reported that `@opentui/core` requires Bun 1.3.14+ or Node 26.4+, while this computer has Node 25.1. The embedded smoke test passed despite that warning; the installed runtime is outside the dependency's stated Node requirement.

These results prove the transport and persistence boundaries, not a complete consumer journey. The plan was scripted by the harness; OpenCode did not write it. No real export, recording, model-assisted source analysis, multi-tenant access test, or browser UI has been exercised here.

## Product boundary for the next slice

SeedReflections remains authoritative for accounts, archive data, source IDs, review decisions, and durable artifacts. The runtime receives only workspace-scoped tools. Its output becomes a draft, with source IDs, until a person accepts it. A coding runtime must have a project-scoped execution area and explicit approval for file writes or external actions.

Before selecting a runtime, prove a model-assisted source-to-artifact journey with an actual configured provider or local model, verify cross-user isolation, and check deployment capacity. Compare that result with a LibreChat workroom prototype for general file and media work. OpenCode's current attachment interface accepts text, images, and PDFs but not audio/video directly; SeedReflections would need its own transcription/media path.
