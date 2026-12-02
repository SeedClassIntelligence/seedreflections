import test from "node:test";
import assert from "node:assert/strict";
import { checkedServerUrl, checkedModelUrl, parseGroundedAnswer, companionClient } from "./companion-worker.mjs";

test("companion limits server and local model origins", () => {
  assert.equal(checkedServerUrl("https://seedreflections.com/"), "https://seedreflections.com");
  assert.equal(checkedServerUrl("http://127.0.0.1:8476/"), "http://127.0.0.1:8476");
  for (const url of ["http://seedreflections.com/", "http://localhost:8476/", "https://u:p@seedreflections.com/"])
    assert.throws(() => checkedServerUrl(url));
  assert.equal(checkedModelUrl("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434/v1");
  for (const url of ["http://localhost:11434/v1", "https://example.com/v1", "http://127.0.0.1:11434/admin"])
    assert.throws(() => checkedModelUrl(url));
});

test("grounded answer requires a quote and source line", () => {
  const draft = parseGroundedAnswer("Plan.\nQuote: Rehearse the restore before launch.\nSource: Hosting, message 2.");
  assert.equal(draft.source_message, 2);
  assert.equal(draft.source_title, "Hosting");
  assert.throws(() => parseGroundedAnswer("A plan without evidence"));
  assert.throws(() => parseGroundedAnswer("Quote: Example\nSource: Hosting, message nope"));
});

test("device client keeps token in header, not URL", async () => {
  let seen;
  const client = companionClient("https://seedreflections.com/", "secret-device", async (url, init) => {
    seen = { url, init }; return { ok: true, json: async () => ({ job: null }) };
  });
  await client("/api/v2/companion/device/next");
  assert.equal(seen.url, "https://seedreflections.com/api/v2/companion/device/next");
  assert.equal(seen.init.headers.Authorization, "Bearer secret-device");
});
