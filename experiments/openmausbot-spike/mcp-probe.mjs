/** Exercise OpenMausBot's pinned remote MCP client against an isolated SeedReflections fixture. */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath, pathToFileURL } from "node:url";

const revision = "aaa0d18948e2122adb4b25403d77328f2e20620c";
const expectedHash = "cd5347e742aa527788ba1b3d78ec3c434e67479ace53ca8fa98907f39dda4a9e";
const upstreamURL = `https://raw.githubusercontent.com/milind-soni/OpenMausBot/${revision}/server/mcp-http.ts`;
const here = dirname(fileURLToPath(import.meta.url));
const fixturePath = resolve(here, "../runtime-spike/fixture_server.py");
const scratch = await mkdtemp(join(tmpdir(), "seed-openmaus-probe-"));
let fixture;
let client;
try {
  const upstreamResponse = await fetch(upstreamURL, { signal: AbortSignal.timeout(15000) });
  if (!upstreamResponse.ok) throw new Error(`Upstream client download failed: ${upstreamResponse.status}`);
  const upstreamCode = Buffer.from(await upstreamResponse.arrayBuffer());
  const actualHash = createHash("sha256").update(upstreamCode).digest("hex");
  if (actualHash !== expectedHash) throw new Error("Pinned upstream client hash differs");
  const modulePath = join(scratch, "mcp-http.ts");
  await writeFile(modulePath, upstreamCode);
  const { RemoteMcpClient } = await import(pathToFileURL(modulePath).href);

  fixture = spawn("python", [fixturePath], { cwd: scratch, stdio: ["pipe", "pipe", "pipe"] });
  let stderr = "";
  fixture.stderr.on("data", (chunk) => { stderr = `${stderr}${chunk}`.slice(-2000); });
  const lines = createInterface({ input: fixture.stdout });
  const port = await Promise.race([
    new Promise((done, fail) => {
      lines.once("line", (line) => done(Number(line)));
      fixture.once("exit", (code) => fail(new Error(`Fixture exited ${code}: ${stderr}`)));
    }),
    new Promise((_, fail) => setTimeout(() => fail(new Error("Fixture startup timed out")), 15000)),
  ]);
  if (!Number.isInteger(port) || port < 1) throw new Error("Fixture did not report a port");
  const base = `http://127.0.0.1:${port}`;
  const grantResponse = await fetch(`${base}/api/v2/agent-tokens`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ name: "OpenMausBot isolated protocol proof" }),
  });
  if (!grantResponse.ok) throw new Error(`Agent token creation failed: ${grantResponse.status}`);
  const { token } = await grantResponse.json();
  if (!token) throw new Error("Agent token missing");

  client = new RemoteMcpClient({ type: "http", url: `${base}/mcp`, headers: { Authorization: `Bearer ${token}` } });
  const signal = AbortSignal.timeout(15000);
  const initialized = await client.initialize("seedreflections-openmausbot-proof", signal);
  const listed = await client.request("tools/list", {}, signal);
  const search = await client.request("tools/call", { name: "search_archive", arguments: { query: "restore" } }, signal);
  const hits = JSON.parse(search.content[0].text);
  if (hits.length !== 1 || !hits[0].conversation_id) throw new Error("Source search did not return one conversation");
  const read = await client.request("tools/call", {
    name: "read_conversation", arguments: { conversation_id: hits[0].conversation_id },
  }, signal);
  const conversation = JSON.parse(read.content[0].text);
  if (!conversation.messages.some((message) => message.text.includes("rehearse a restore"))) {
    throw new Error("Source passage was not returned");
  }
  console.log(JSON.stringify({
    upstreamRevision: revision,
    protocolVersion: initialized.protocolVersion,
    tools: listed.tools.map((tool) => tool.name),
    sourceRetrieved: true,
    sourceMessageCount: conversation.messages.length,
    sourceIdPresent: Boolean(hits[0].conversation_id),
  }));
} finally {
  if (client) await client.close();
  if (fixture) {
    fixture.stdin.end();
    await Promise.race([
      new Promise((done) => fixture.once("exit", done)),
      new Promise((done) => setTimeout(done, 5000)),
    ]);
    if (fixture.exitCode === null) fixture.kill();
  }
  await rm(scratch, { recursive: true, force: true });
}
