"""SeedFlow as an MCP server (stdio), for any agent that speaks MCP: Codex, OpenCode, Antigravity, Claude Code.

    python -m scia_runtime.seedflow.mcp_server

Tools
  seedflow_frames           Run an inquiry through the Executive Engine before the agent answers. Returns the
                            bottom line and the three frames (Cognitive, Strategic, Validated) as text, plus JSON.
  seedflow_validate_answer  Phase 3 on the way out: check the agent's answer against those frames. Returns the
                            status, every check, and, if anything blocking failed, the exact revision instruction.

Your agent's own model does the answering; SeedFlow calls no model. Standard library only.
"""
from __future__ import annotations

import json
import os
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, _ROOT)
if "scia_runtime" not in sys.modules:
    # Load only SeedFlow: skip scia_runtime/__init__.py, which pulls in the whole app runtime (httpx and more).
    import types
    _pkg = types.ModuleType("scia_runtime")
    _pkg.__path__ = [os.path.join(_ROOT, "scia_runtime")]
    sys.modules["scia_runtime"] = _pkg

from scia_runtime.seedflow.executive import ExecutiveEngine  # noqa: E402
from scia_runtime.seedflow.executive.answer import validate_answer  # noqa: E402

PROTOCOL = "2025-06-18"
_engine: ExecutiveEngine | None = None
_cache: dict[str, object] = {}

TOOLS = [
    {
        "name": "seedflow_frames",
        "description": ("Run SeedFlow on the user's inquiry BEFORE answering it. Returns the bottom line and three frames: "
                        "Cognitive (intent, domains, complexity, knowns, unknowns, people, strengths, constraints), "
                        "Strategic (the approach the complexity calls for, recommendation, options, sequence, risks) and "
                        "Validated (verdict, validations, quality, conditions before acting). Answer within these frames: keep "
                        "the locked intent, treat ~ items as inferred not fact, and carry ? items as open questions."),
        "inputSchema": {"type": "object", "properties": {
            "inquiry": {"type": "string", "description": "The user's request, verbatim."},
            "format": {"type": "string", "enum": ["text", "json"], "description": "text (default) for the frames as written; json for the full structure."}},
            "required": ["inquiry"]},
    },
    {
        "name": "seedflow_validate_answer",
        "description": ("Phase 3: check your answer against the SeedFlow frames for the same inquiry, AFTER drafting it and "
                        "before sending it. If the status is 'misaligned' and 'revise' is true, rewrite the answer following "
                        "'revision_instruction' and validate again."),
        "inputSchema": {"type": "object", "properties": {
            "inquiry": {"type": "string", "description": "The same inquiry given to seedflow_frames."},
            "answer": {"type": "string", "description": "Your drafted answer."}},
            "required": ["inquiry", "answer"]},
    },
]


def _run(inquiry: str):
    global _engine
    if inquiry not in _cache:
        _engine = _engine or ExecutiveEngine()
        if len(_cache) > 64:
            _cache.clear()
        _cache[inquiry] = _engine.run(inquiry)
    return _cache[inquiry]


def call_tool(name: str, args: dict) -> str:
    inquiry = str(args.get("inquiry") or "").strip()
    if not inquiry:
        raise ValueError("inquiry is required")
    result = _run(inquiry)
    if name == "seedflow_frames":
        if args.get("format") == "json":
            return json.dumps(result.to_dict(), ensure_ascii=False, default=str)
        return result.handoff() + f"\n\n(trace {result.trace.head[:16]}…, verified: {result.verify()})"
    if name == "seedflow_validate_answer":
        v = validate_answer(result, str(args.get("answer") or ""))
        return json.dumps({"status": v.status, "score": v.score, "revise": v.revisable,
                           "revision_instruction": v.correction_prompt() if v.revisable else "",
                           "checks": [{"check": c.check, "passed": c.passed, "severity": c.severity, "detail": c.detail} for c in v.checks],
                           "link": v.link}, ensure_ascii=False)
    raise ValueError(f"unknown tool: {name}")


def handle(msg: dict) -> dict | None:
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        ver = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL
        return {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": ver, "capabilities": {"tools": {}},
                                                       "serverInfo": {"name": "seedflow", "version": "1.0.0"}}}
    if mid is None:  # notifications (initialized, cancelled, …) need no reply
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params") or {}
        try:
            text = call_tool(p.get("name", ""), p.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": False}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"SeedFlow error: {exc}"}], "isError": True}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            out = handle(msg)
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
