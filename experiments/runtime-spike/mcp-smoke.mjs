import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { tmpdir } from "node:os";
import { once } from "node:events";

const directory = process.cwd();
const runtime = await mkdtemp(join(tmpdir(), "seed-runtime-"));
for (const [key, folder] of [
  ["XDG_STATE_HOME", "state"],
  ["XDG_DATA_HOME", "data"],
  ["XDG_CONFIG_HOME", "config"],
  ["XDG_CACHE_HOME", "cache"],
]) {
  const target = join(runtime, folder);
  await mkdir(target, { recursive: true });
  process.env[key] = target;
}

const fixture = spawn("python", [join(directory, "fixture_server.py")], { cwd: runtime, stdio: ["pipe", "pipe", "pipe"] });
let host;
let agentIncomplete = false;
try {
  const lines = createInterface({ input: fixture.stdout });
  const port = await Promise.race([
    new Promise((resolve, reject) => {
      lines.once("line", (line) => resolve(Number(line)));
      fixture.once("exit", (code) => reject(new Error(`fixture exited: ${code}`)));
    }),
    new Promise((_, reject) => setTimeout(() => reject(new Error("fixture start timeout")), 15000)),
  ]);
  const origin = `http://127.0.0.1:${port}`;
  const grantResponse = await fetch(`${origin}/api/v2/agent-tokens`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: "Isolated runtime proof" }),
  });
  if (!grantResponse.ok) throw new Error(`SeedReflections grant failed: ${grantResponse.status}`);
  const grant = await grantResponse.json();
  const token = grant.token;
  if (!token) throw new Error("No MCP token returned");
  const rpc = async (id, method, params) => {
    const response = await fetch(`${origin}/mcp`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
    });
    if (!response.ok) throw new Error(`MCP ${method} failed: ${response.status}`);
    const body = await response.json();
    if (body.error) throw new Error(`MCP ${method}: ${body.error.message}`);
    return body.result;
  };
  const catalog = await rpc(1, "tools/list");
  const found = await rpc(2, "tools/call", {
    name: "search_archive", arguments: { query: "restore" },
  });
  const hits = JSON.parse(found.content[0].text);
  if (hits.length !== 1 || !hits[0].conversation_id) throw new Error("Expected one source hit");
  const read = await rpc(3, "tools/call", {
    name: "read_conversation", arguments: { conversation_id: hits[0].conversation_id },
  });
  const source = JSON.parse(read.content[0].text);
  if (!source.messages.some((message) => message.text.includes("rehearse a restore"))) {
    throw new Error("Original source passage was not returned");
  }
  const created = await fetch(`${origin}/api/v2/artifacts`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      type: "plan", title: "Restore rehearsal", status: "draft",
      content: "1. Rehearse archive recovery.\n2. Record who confirms the result.",
      conversation_ids: [hits[0].conversation_id],
    }),
  });
  if (created.status !== 201) throw new Error(`Artifact save failed: ${created.status}`);
  const saved = (await created.json()).artifact;
  const artifactsResponse = await fetch(`${origin}/api/v2/artifacts`);
  if (!artifactsResponse.ok) throw new Error(`Artifact read failed: ${artifactsResponse.status}`);
  const artifacts = (await artifactsResponse.json()).artifacts;
  const persisted = artifacts.some((item) => item.artifact_id === saved.artifact_id &&
    item.conversation_ids.includes(hits[0].conversation_id));
  if (!persisted) throw new Error("Artifact did not retain its source link");

  const { OpenCode } = await import("@opencode/sdk");
  host = await OpenCode.create();
  const session = await host.sessions.create({
    location: { directory },
    permissions: [
      { action: "edit", resource: "*", effect: "deny" },
      { action: "shell", resource: "*", effect: "deny" },
      { action: "webfetch", resource: "*", effect: "deny" },
      { action: "websearch", resource: "*", effect: "deny" },
      { action: "seedreflections_search_archive", resource: "*", effect: "allow" },
      { action: "seedreflections_read_conversation", resource: "*", effect: "allow" },
    ],
  });
  await host.experimental.mcp.add({
    server: "seedreflections",
    location: { directory },
    config: {
      type: "remote", url: `${origin}/mcp`,
      headers: { Authorization: `Bearer ${token}` },
      oauth: false, codemode: false, protocol: "legacy",
    },
  });
  await host.experimental.mcp.connect({ server: "seedreflections", location: { directory } });
  const servers = await host.mcp.list({ location: { directory } });
  const model = await host.model.default({ location: { directory } });
  let agentResult = null;
  if (process.argv.includes("--agent")) {
    const controller = new AbortController();
    const events = [];
    const stream = (async () => {
      for await (const event of host.events.subscribe({ types: [
        "session.tool.success", "session.text.delta",
        "session.execution.succeeded", "session.execution.failed",
        "session.step.failed", "session.retry.scheduled", "permission.asked",
      ] }, { signal: controller.signal })) {
        if (event.data?.sessionID !== session.id) continue;
        events.push(event.type);
        if (event.type === "session.tool.success") events.push("tool");
        if (event.type === "session.text.delta") events.push(event.data.delta);
        if (event.type === "session.execution.failed") return { status: "failed", events };
        if (event.type === "session.execution.succeeded") return { status: "succeeded", events };
      }
      return { status: "stream-ended", events };
    })();
    await host.sessions.prompt({
      sessionID: session.id,
      text: "Use the SeedReflections archive tools to find the hosting and backups " +
        "conversation. Read its original message and tell me what was decided, " +
        "citing the conversation title and message number. Do not change any files.",
    });
    agentResult = await Promise.race([
      stream,
      new Promise((resolve) => setTimeout(() => resolve({ status: "timeout", events }), 15000)),
    ]);
    const active = await host.sessions.active();
    const messages = await host.message.list({ sessionID: session.id, limit: 10 });
    if (agentResult.status === "timeout") await host.sessions.interrupt({ sessionID: session.id });
    controller.abort();
    agentResult = {
      status: agentResult.status,
      usedTool: agentResult.events.includes("tool"),
      mentionedRestore: agentResult.events.join("").toLowerCase().includes("restore"),
      eventTypes: [...new Set(agentResult.events.filter((event) => event.startsWith("session.") || event === "permission.asked"))],
      stillActive: Boolean(active[session.id]),
      messageTypes: messages.data.map((message) => message.type),
    };
    agentIncomplete = agentResult.status !== "succeeded";
  }
  process.stdout.write(JSON.stringify({
    embeddedHost: true, sessionCreated: Boolean(session.id),
    mcp: servers.data?.find((server) => server.name === "seedreflections")?.status?.status,
    tools: catalog.tools.map((tool) => tool.name),
    sourceRetrieved: true,
    sourceMessage: source.messages[0].message,
    artifactPersistedWithSourceLink: persisted,
    defaultModelConfigured: Boolean(model.data),
    defaultModel: model.data ? `${model.data.providerID}/${model.data.id}` : null,
    agentResult,
  }) + "\n");
} finally {
  if (host) await Promise.race([
    host.close(), new Promise((resolve) => setTimeout(resolve, 5000)),
  ]);
  fixture.stdin.end();
  await Promise.race([once(fixture, "exit"), new Promise((resolve) => setTimeout(resolve, 5000))]);
  if (fixture.exitCode === null) fixture.kill();
  await rm(runtime, { recursive: true, force: true });
  if (agentIncomplete) process.exit(2);
}
