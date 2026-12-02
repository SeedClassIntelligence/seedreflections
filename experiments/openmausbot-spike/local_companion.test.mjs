import assert from "node:assert/strict";
import test from "node:test";
import { LocalCompanion, sourceReaderProfile } from "./local_companion.mjs";

const requestId = "request_1234567890123456";
const threadId = "thread-123";
const card = (answered) => ({ kind: "options", id: "message-1", card: {
  requestId, requestType: "permission", title: "Approval needed",
  subtitle: "Search the selected archive", options: ["Allow", "Deny"],
  ...(answered ? { answered } : {}),
} });

test("reader profile exposes only source reads and no computer", () => {
  const profile = sourceReaderProfile("model/fixture").bots[0];
  assert.equal(profile.approval, "ask");
  assert.equal(profile.computer, "off");
  assert.deepEqual(profile.tools.allow.filter((item) => item.startsWith("mcp:seedreflections:")), [
    "mcp:seedreflections:search_archive", "mcp:seedreflections:read_conversation",
    "mcp:seedreflections:list_findings", "mcp:seedreflections:list_ideas",
  ]);
  assert.ok(!profile.tools.allow.includes("native:*"));
  assert.ok(!profile.tools.allow.includes("mcp:seedreflections:*"));
});

test("selected-source profile advertises only the selected read tool", () => {
  const allowed = sourceReaderProfile("model/fixture", "Reader", true).bots[0].tools.allow;
  assert.ok(allowed.includes("mcp:seedreflections:read_conversation"));
  assert.ok(!allowed.includes("mcp:seedreflections:search_archive"));
  assert.ok(!allowed.includes("mcp:seedreflections:list_ideas"));
});

test("companion refuses non-loopback addresses", () => {
  for (const url of ["https://example.com/", "http://localhost:8799/", "http://127.0.0.2:8799/",
    "http://127.0.0.1:8799/x", "http://user:pass@127.0.0.1:8799/"]) {
    assert.throws(() => new LocalCompanion(url), TypeError);
  }
});

test("a stale or answered card cannot be approved", async () => {
  const calls = [];
  const client = new LocalCompanion("http://127.0.0.1:8799/", async (url, options) => {
    calls.push({ url, options });
    return { ok: true, json: async () => ({ messages: [card("deny")] }) };
  });
  await assert.rejects(client.respond(threadId, requestId, "allow"), /no longer pending/);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].options, undefined);
});

test("only the current permission request can be answered", async () => {
  const calls = [];
  const client = new LocalCompanion("http://127.0.0.1:8799/", async (url, options) => {
    calls.push({ url, options });
    if (!options) return { ok: true, json: async () => ({ messages: [card()] }) };
    return { ok: true, json: async () => ({ ok: true, outcome: "denied" }) };
  });
  await assert.rejects(client.respond(threadId, "wrong_1234567890123456", "allow"), /no longer pending/);
  await assert.rejects(client.respond(threadId, requestId, "answer"), TypeError);
  assert.equal(calls.length, 1);
  await client.respond(threadId, requestId, "deny");
  assert.equal(calls.length, 3);
  assert.equal(JSON.parse(calls[2].options.body).behavior, "deny");
});
