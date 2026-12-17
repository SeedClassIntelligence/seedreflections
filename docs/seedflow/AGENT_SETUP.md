# SeedFlow in your own agent (Codex, OpenCode, Antigravity, Claude Code)

SeedFlow runs as an MCP server with four tools. The first two are the filter itself. Your agent's own model does the answering; SeedFlow calls no model. It needs only Python 3.10 or newer: no packages, no API key.

| Tool | When | What it gives back |
|---|---|---|
| `seedflow_packet` | Before doing the work, with the whole conversation | The clarified intent: each item's status (do today, do, discuss only, later, leave alone), constraints, open questions, unconfirmed suggestions and blocking conflicts, each with its turn and quote |
| `seedflow_check_work` | After the work, before sending | Whether the work honored the packet, with each violation and the correction to apply |
| `seedflow_frames` | Before answering | The bottom line and the three frames: Cognitive (intent, domains, complexity, knowns, unknowns, people, strengths, constraints), Strategic (approach, recommendation, options, sequence, risks) and Validated (verdict, validations, quality, conditions before acting) |
| `seedflow_validate_answer` | After drafting, before sending | Status (aligned, aligned with notes, misaligned), every check, and, if a blocking check failed, the exact revision instruction |

## 1. Get it

```bash
git clone https://github.com/SeedClassIntelligence/seedreflections.git
```

```bash
cd seedreflections && git checkout claude/ecstatic-cerf-awizhi
```

Check it works (it should print the two tool names):

```bash
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | python3 scia_runtime/seedflow/mcp_server.py
```

In everything below, replace `/ABSOLUTE/PATH/seedreflections` with where you cloned it. On Windows use `python` in place of `python3` and a path like `C:\\Users\\you\\seedreflections\\scia_runtime\\seedflow\\mcp_server.py`.

## 2. Connect your agent

### Codex: `~/.codex/config.toml`

```toml
[mcp_servers.seedflow]
command = "python3"
args = ["/ABSOLUTE/PATH/seedreflections/scia_runtime/seedflow/mcp_server.py"]
```

### OpenCode: `opencode.json` (project root, or `~/.config/opencode/opencode.json`)

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "seedflow": {
      "type": "local",
      "command": ["python3", "/ABSOLUTE/PATH/seedreflections/scia_runtime/seedflow/mcp_server.py"],
      "enabled": true
    }
  }
}
```

### Antigravity: agent panel → **…** → **MCP Servers** → **Manage MCP Servers** → **View raw config** (`mcp_config.json`)

```json
{
  "mcpServers": {
    "seedflow": {
      "command": "python3",
      "args": ["/ABSOLUTE/PATH/seedreflections/scia_runtime/seedflow/mcp_server.py"]
    }
  }
}
```

### Claude Code

```bash
claude mcp add seedflow -- python3 /ABSOLUTE/PATH/seedreflections/scia_runtime/seedflow/mcp_server.py
```

## 3. Make the agent use it every time

Put this in the instructions file your agent reads: `AGENTS.md` for Codex and OpenCode, a workspace rule for Antigravity, `CLAUDE.md` for Claude Code.

```markdown
## SeedFlow (required on every user request)

1. Before doing the work, call `seedflow_packet` with the whole conversation so far (request, your questions, their answers).
   Work from the clarified intent it returns. If anything is marked BLOCKING, ask that question first.
2. After the work, call `seedflow_check_work` with the same conversation and your response. If `status` is `violated`,
   redo it following `correction`, then check again.

Optional, for strategy work on a single request:

1. Before answering, call `seedflow_frames` with the user's request verbatim.
2. Answer within the frames: keep the locked intent; take the approach the Strategic Frame names for the
   complexity (probe with small pilots when complex, stabilize first when chaotic, compare options when
   complicated); items marked `~` are inferred, not facts about this case; items marked `?` are open
   questions to state, not to fill with assumptions; respect the Validated Frame's verdict and its conditions.
3. Before sending, call `seedflow_validate_answer` with the same request and your draft. If `revise` is true,
   rewrite following `revision_instruction` and validate once more. Then send.
```

## Notes

- **Same engine as the SeedReflections app.** The chat route there uses this engine too. Results are deterministic, and each frame set carries a verifiable trace hash.
- **What the checks can and can't judge.** Validation is rules on the wording. It catches a missing condition, a stigmatizing label, an invented figure or a crisis answer that doesn't act first. It can't judge whether the advice is sound.
- **Language and coverage.** Text analysis is English-only. Domain knowledge covers enterprise, employment, reentry, housing, health, education, technology, finance and community work, plus a generic undertaking.
