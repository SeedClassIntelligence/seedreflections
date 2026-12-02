/** Isolated SeedReflections -> OpenMausBot -> source-linked draft proof.
 * Run with Node 24+ after `npm install --ignore-scripts` in this folder.
 * The model is a deterministic fixture, never a real inference claim.
 */
import { execFileSync, spawn } from "node:child_process";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { createServer } from "node:net";
import { randomBytes } from "node:crypto";
import { LocalCompanion, sourceReaderProfile } from "./local_companion.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const scratch = process.env.SEED_PROOF_SCRATCH ?? await mkdtemp(join(tmpdir(), "seed-openmaus-journey-"));
if (process.env.SEED_PROOF_SCRATCH) await mkdir(scratch, { recursive: true });
const children = [];
let summary;
const safeEnv = {};
for (const name of ["PATH", "Path", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TMP", "TEMP", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"]) {
  if (process.env[name]) safeEnv[name] = process.env[name];
}
for (const [name, folder] of Object.entries({
  HOME: "home", USERPROFILE: "home", APPDATA: "appdata/roaming", LOCALAPPDATA: "appdata/local",
  XDG_CONFIG_HOME: "config", XDG_DATA_HOME: "data", XDG_CACHE_HOME: "cache", XDG_STATE_HOME: "state",
})) {
  const target = join(scratch, folder);
  await mkdir(target, { recursive: true });
  safeEnv[name] = target;
}
// SeedReflections' Python dependencies may live in the caller's user site.
// Pass that package path to our own Python fixtures, while keeping the actual
// agent runtime's environment and home isolated from user logins and keys.
const pythonUserSite = execFileSync("python", ["-c", "import site; print(site.getusersitepackages())"],
  { encoding: "utf8" }).trim();
const pythonEnv = { ...safeEnv, PYTHONPATH: pythonUserSite };

async function freePort() {
  const server = createServer();
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const port = server.address().port;
  await new Promise((done) => server.close(done));
  return port;
}

async function start(name, program, args, cwd, ready, extraEnv = {}) {
  const child = spawn(program, args, { cwd, env: { ...(program === "python" ? pythonEnv : safeEnv), ...extraEnv },
    stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
  children.push(child);
  let errors = "";
  child.stderr.on("data", (part) => { errors = `${errors}${part}`.slice(-3000); });
  const lines = createInterface({ input: child.stdout });
  const result = await Promise.race([
    new Promise((done, fail) => {
      lines.on("line", (line) => {
        const value = ready(line);
        if (value !== undefined) done(value);
      });
      child.once("exit", (code) => fail(new Error(`${name} exited ${code}: ${errors}`)));
    }),
    new Promise((_, fail) => setTimeout(() => fail(new Error(`${name} startup timed out: ${errors}`)), 30000).unref()),
  ]);
  return { child, result };
}

async function cli(args, timeoutMs = 30000, allowedExitCodes = [0]) {
  const child = spawn(process.execPath, [resolve(here, "node_modules/openmausbot/cli.js"), ...args], {
    cwd: here, env: safeEnv, stdio: ["ignore", "pipe", "pipe"], windowsHide: true,
  });
  let stdout = "", stderr = "", pendingLine = "";
  const progress = [];
  child.stdout.on("data", (part) => { stdout += part; });
  child.stderr.on("data", (part) => {
    stderr = `${stderr}${part}`.slice(-2000);
    pendingLine += part;
    const lines = pendingLine.split(/\r?\n/);
    pendingLine = lines.pop() ?? "";
    for (const line of lines) {
      try {
        const event = JSON.parse(line);
        if (typeof event.event === "string" && progress.length < 100) progress.push(event);
      } catch { /* warnings are not progress events */ }
    }
  });
  const code = await Promise.race([
    new Promise((done) => child.once("exit", done)),
    new Promise((_, fail) => setTimeout(() => { child.kill(); fail(new Error(`CLI timed out: ${stderr}`)); }, timeoutMs).unref()),
  ]);
  if (!allowedExitCodes.includes(code)) throw new Error(`CLI failed ${code}: ${stderr} ${stdout.slice(-1000)}`);
  const result = JSON.parse(stdout);
  result.proofProgress = progress;
  return result;
}

async function stop(child) {
  if (!child?.pid || child.exitCode !== null) return;
  if (process.platform === "win32") {
    await new Promise((done) => {
      const killer = spawn("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore", windowsHide: true });
      killer.once("exit", done);
      killer.once("error", done);
    });
  } else child.kill("SIGTERM");
  await Promise.race([
    new Promise((done) => child.once("exit", done)),
    new Promise((done) => setTimeout(done, 5000).unref()),
  ]);
}

try {
  const realModel = process.env.SEED_PROOF_REAL_MODEL === "1";
  const scoped = process.env.SEED_PROOF_SCOPED === "1";
  const fixture = await start("SeedReflections fixture", "python", [resolve(here, "../runtime-spike/fixture_server.py")], here,
    (line) => /^\d+$/.test(line) ? Number(line) : undefined);
  const seedBase = `http://127.0.0.1:${fixture.result}`;
  const grantResponse = await fetch(`${seedBase}/api/v2/agent-tokens`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ name: "Isolated OpenMausBot journey", expires_in_minutes: 15 }),
  });
  if (!grantResponse.ok) throw new Error(`SeedReflections grant failed: ${grantResponse.status}`);
  const { token, id: tokenId } = await grantResponse.json();
  if (!token) throw new Error("SeedReflections grant missing token");
  let selectedId, runnerMcpUrl = `${seedBase}/mcp`, runnerMcpToken = token;
  if (scoped) {
    const searchResponse = await fetch(`${seedBase}/mcp`, { method: "POST",
      headers: { "content-type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call",
        params: { name: "search_archive", arguments: { query: "restore" } } }) });
    if (!searchResponse.ok) throw new Error("Selected source setup failed");
    const hits = JSON.parse((await searchResponse.json()).result.content[0].text);
    selectedId = hits[0]?.conversation_id;
    if (!selectedId) throw new Error("Fixture source was not found");
    runnerMcpToken = randomBytes(32).toString("hex");
    const proxy = await start("selected-source MCP proxy", "python", [resolve(here, "scoped_mcp_proxy.py")], here,
      (line) => /^\d+$/.test(line) ? Number(line) : undefined,
      { SEED_MCP_UPSTREAM: `${seedBase}/mcp`, SEED_MCP_BEARER: token,
        SEED_PROXY_BEARER: runnerMcpToken, SEED_ALLOWED_CONVERSATION_IDS: JSON.stringify([selectedId]) });
    runnerMcpUrl = `http://127.0.0.1:${proxy.result}/mcp`;
    const query = async (method, params = {}) => {
      const response = await fetch(runnerMcpUrl, { method: "POST",
        headers: { "content-type": "application/json", Authorization: `Bearer ${runnerMcpToken}` },
        body: JSON.stringify({ jsonrpc: "2.0", id: 2, method, params }) });
      return response.json();
    };
    const listed = await query("tools/list");
    const denied = await query("tools/call", { name: "read_conversation", arguments: { conversation_id: "other" } });
    if (listed.result?.tools?.length !== 1 || listed.result.tools[0].name !== "read_conversation" ||
        denied.error?.code !== -32602) throw new Error("Selected-source proxy exposed broader access");
  }
  if (realModel && !process.env.ANTHROPIC_API_KEY) throw new Error("Real proof requires ANTHROPIC_API_KEY");
  const model = await start(realModel ? "bounded Claude proxy" : "fixture model", "python",
    [resolve(here, realModel ? "real_model_proxy.py" : "mock_model.py")], here,
    (line) => /^\d+$/.test(line) ? Number(line) : undefined,
    realModel ? { ANTHROPIC_API_KEY: process.env.ANTHROPIC_API_KEY } :
      { ...(process.env.SEED_PROOF_GATE === "1" ? { SEED_PROOF_TOOL_NAMES: join(scratch, "tool-names.json") } : {}),
        ...(selectedId ? { SEED_SELECTED_CONVERSATION_ID: selectedId } : {}) });
  const config = {
    instances: { "fixture-model": { driver: "openai-compat", displayName: "Fixture model",
      environment: { FIXTURE_MODEL_KEY: "fixture-only" },
      config: { url: `http://127.0.0.1:${model.result}/v1`, apiKeyEnv: "FIXTURE_MODEL_KEY", model: realModel ? "real-proof" : "fixture-model" } } },
    mcpServers: { seedreflections: { type: "http", url: runnerMcpUrl,
      headers: { Authorization: `Bearer ${runnerMcpToken}` } } },
  };
  const dataDir = join(scratch, "omb-data");
  // OpenMausBot reads config.json from its data directory on server start.
  await mkdir(dataDir);
  await writeFile(join(dataDir, "config.json"), JSON.stringify(config));
  const port = await freePort();
  await start("OpenMausBot", process.execPath,
    [resolve(here, "node_modules/openmausbot/cli.js"), "serve", "--no-pair", "--no-open", "--local", "--port", String(port), "--data-dir", dataDir],
    here, (line) => line.includes(`server on http://127.0.0.1:${port}`) ? true : undefined);
  const companion = new LocalCompanion(`http://127.0.0.1:${port}/`);
  await cli(["set-model", "MausBot", "--model", `fixture-model/${realModel ? "real-proof" : "fixture-model"}`, "--port", String(port), "--json"]);
  if (scoped) {
    const profile = sourceReaderProfile("fixture-model/fixture-model", "MausBot");
    const profileFile = join(scratch, "selected-source-team.json");
    await writeFile(profileFile, JSON.stringify(profile));
    await cli(["team", "apply", profileFile, "--port", String(port), "--json"], 30000);
  }
  let run = await cli(["run", "MausBot",
    scoped ? `Read the selected SeedReflections conversation ${selectedId}. Quote exactly the sentence about rehearsing a restore. Draft a short plan grounded in that passage. End with Source: [exact conversation title], message [number].` :
      "Use SeedReflections tools to search for restore and read the original conversation. Quote exactly the sentence about rehearsing a restore. Draft a short plan grounded in that passage. End with Source: [exact conversation title], message [number].",
    "--port", String(port), "--timeout", "2m", "--on-input", "exit", "--json"], 150000, scoped ? [0, 3] : [0]);
  const startProgress = run.proofProgress;
  const runThreadId = run.threadId;
  let scopedPermissionApproved = false;
  if (scoped) {
    if (!runThreadId || run.state !== "needs-input") throw new Error("Selected-source task did not pause for approval");
    const card = await companion.pendingRequest(runThreadId);
    if (process.env.SEED_DEBUG_PERMISSION_CARD === "1") process.stderr.write(`Permission card: ${JSON.stringify(card)}\n`);
    if (card?.requestType !== "permission" || (await companion.sourceActivity(runThreadId)).length) {
      throw new Error("Selected-source read ran before a person approved it");
    }
    await companion.respond(runThreadId, card.requestId, "allow");
    scopedPermissionApproved = true;
    run = await cli(["wait", "--thread", runThreadId, "--port", String(port),
      "--timeout", "2m", "--on-input", "exit", "--json"], 150000, [0, 3]);
    for (let attempt = 0; attempt < 3 && run.state === "needs-input"; attempt += 1) {
      const next = await companion.pendingRequest(runThreadId);
      if (next?.requestType !== "permission") throw new Error("Selected-source task paused without a permission card");
      await companion.respond(runThreadId, next.requestId, "allow");
      run = await cli(["wait", "--thread", runThreadId, "--port", String(port),
        "--timeout", "2m", "--on-input", "exit", "--json"], 150000, [0, 3]);
    }
  }
  const allRunMessages = scoped ? await companion.messages(runThreadId) : (run.messages ?? []);
  const activity = allRunMessages.filter((message) => message.kind === "activity" && message.tool?.ok)
    .map((message) => message.tool.name);
  if (!(scoped ? ["completed", "idle"].includes(run.state) : run.state === "completed") ||
      (!scoped && !activity.includes("seedreflections_search_archive")) ||
      !activity.includes("seedreflections_read_conversation") ||
      (scoped && activity.includes("seedreflections_search_archive"))) {
    throw new Error(`Agent did not complete both source calls: ${run.state}, ${activity.join(", ")}`);
  }
  if (!(scoped ? startProgress : run.proofProgress).some((event) => event.event === "started") ||
      !run.proofProgress.some((event) => event.event === "job" &&
        (scoped ? ["completed", "idle"].includes(event.state) : event.state === "completed"))) {
    throw new Error(`Headless runner did not stream start and completion progress: ${JSON.stringify({ startProgress,
      endProgress: run.proofProgress })}`);
  }
  const rpc = async (id, method, params) => {
    const response = await fetch(`${seedBase}/mcp`, {
      method: "POST", headers: { "content-type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ jsonrpc: "2.0", id, method, params }),
    });
    if (!response.ok) throw new Error(`MCP ${method} failed: ${response.status}`);
    const body = await response.json();
    if (body.error) throw new Error(`MCP ${method} returned ${body.error.code}`);
    return body.result;
  };
  const hits = JSON.parse((await rpc(1, "tools/call", { name: "search_archive", arguments: { query: "restore" } })).content[0].text);
  if (hits.length !== 1) throw new Error("Expected one source hit");
  const source = JSON.parse((await rpc(2, "tools/call", {
    name: "read_conversation", arguments: { conversation_id: hits[0].conversation_id },
  })).content[0].text);
  const passage = source.messages.find((message) => message.text.includes("rehearse a restore"));
  const answer = run.reply?.text ?? allRunMessages.findLast((message) =>
    message.role === "bot" && message.kind === "text" && typeof message.text === "string")?.text ?? "";
  if (!passage || !answer.includes(passage.text) ||
      !answer.includes(`Source: ${source.title}, message ${passage.message}`)) {
    throw new Error(`Agent reply cannot be grounded in the retrieved original passage: ${JSON.stringify({
      state: run.state, reply: run.reply, answer: answer.slice(0, 300),
      tail: allRunMessages.slice(-3).map((message) => ({ kind: message.kind, role: message.role,
        text: message.text?.slice(0, 200) })),
    })}`);
  }
  const savedResponse = await fetch(`${seedBase}/api/v2/artifacts`, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ type: "plan", title: "Restore rehearsal", status: "draft",
      content: answer, conversation_ids: [hits[0].conversation_id] }),
  });
  if (savedResponse.status !== 201) throw new Error(`Artifact save failed: ${savedResponse.status}`);
  const saved = (await savedResponse.json()).artifact;
  const readback = await fetch(`${seedBase}/api/v2/artifacts`).then((response) => response.json());
  const persisted = readback.artifacts.some((artifact) => artifact.artifact_id === saved.artifact_id &&
    artifact.status === "draft" && artifact.content === answer &&
    artifact.conversation_ids.includes(hits[0].conversation_id));
  if (!persisted) throw new Error("Draft artifact did not retain its source link");
  const gateProof = process.env.SEED_PROOF_GATE === "1";
  if (!realModel && !gateProof && !scoped) {
    const handoff = await cli(["run", "MausBot", "approval handoff proof: ask whether the action is approved",
      "--port", String(port), "--timeout", "30s", "--on-input", "exit", "--json"], 45000, [3]);
    if (handoff.state !== "needs-input" || !handoff.job?.needsInput?.length ||
        !handoff.job.needsInput.some((item) => item.question === "An approval is waiting in its conversation")) {
      throw new Error(`Question handoff did not match: ${JSON.stringify({ state: handoff.state, needsInput: handoff.job?.needsInput })}`);
    }
    const questionPage = await fetch(`http://127.0.0.1:${port}/api/threads/${handoff.threadId}/messages?limit=30`)
      .then((response) => response.json());
    if (!questionPage.messages?.some((message) => message.card?.subtitle === "Approve this proposed action?")) {
      throw new Error("The full human question was not available in the conversation messages");
    }
  }
  if (!realModel && gateProof && !scoped) {
    const teamFile = join(scratch, "ask-mode-team.json");
    await writeFile(teamFile, JSON.stringify(sourceReaderProfile("fixture-model/fixture-model", "MausBot")));
    await cli(["team", "apply", teamFile, "--port", String(port), "--json"], 30000);
    const gated = await cli(["run", "MausBot",
      "Permission denial proof: use SeedReflections tools to search for restore and read its source.",
      "--port", String(port), "--timeout", "30s", "--on-input", "exit", "--json"], 45000, [0, 3]);
    const pending = await companion.pendingRequest(gated.threadId);
    if (gated.state !== "needs-input" || pending?.requestType !== "permission" ||
        (await companion.sourceActivity(gated.threadId)).length) {
      const offered = await readFile(join(scratch, "tool-names.json"), "utf8").catch(() => "[]");
      throw new Error(`Ask mode did not pause before the source tool ran: ${JSON.stringify({ state: gated.state, offered, pending }).slice(0, 1500)}`);
    }
    await companion.respond(gated.threadId, pending.requestId, "deny");
    await new Promise((done) => setTimeout(done, 500));
    const after = await fetch(`http://127.0.0.1:${port}/api/threads/${gated.threadId}/messages?limit=50`)
      .then((response) => response.json());
    if (!after.messages?.some((message) => message.card?.requestId === pending.requestId &&
        message.card.answered === "deny") || after.messages.some((message) =>
        message.kind === "activity" && message.tool?.ok && message.tool.name?.includes("seedreflections_"))) {
      throw new Error("Denied source access was not recorded or a source tool still ran");
    }
    let allowed = await cli(["run", "MausBot",
      "Permission approval proof: search the SeedReflections archive for restore, read the source, and cite it.",
      "--port", String(port), "--timeout", "30s", "--on-input", "exit", "--json"], 45000, [3]);
    const approvalThreadId = allowed.threadId;
    if (!approvalThreadId) throw new Error("Approval run returned no thread ID");
    const approvedTools = new Set();
    for (let attempt = 0; attempt < 4 && allowed.state === "needs-input"; attempt += 1) {
      const card = await companion.pendingRequest(approvalThreadId);
      if (card?.requestType !== "permission") throw new Error("Runner paused but no permission card was returned");
      await companion.respond(approvalThreadId, card.requestId, "allow");
      allowed = await cli(["wait", "--thread", approvalThreadId, "--port", String(port),
        "--timeout", "30s", "--on-input", "exit", "--json"], 45000, [0, 3]);
      for (const message of allowed.messages ?? []) {
        if (message.kind === "activity" && message.tool?.ok) approvedTools.add(message.tool.name);
      }
    }
    for (const message of await companion.sourceActivity(approvalThreadId)) approvedTools.add(message.tool.name);
    if (!["completed", "idle"].includes(allowed.state) ||
        !approvedTools.has("seedreflections_search_archive") ||
        !approvedTools.has("seedreflections_read_conversation")) {
      throw new Error(`Allowed source task did not finish both reads: ${allowed.state}, ${[...approvedTools].join(", ")}`);
    }
  }
  let scopedPermissionDenied = false, revokedGrantRejected = false;
  if (scoped && !realModel) {
    const deniedRun = await cli(["run", "MausBot",
      `Read the selected SeedReflections conversation ${selectedId} and cite it.`,
      "--port", String(port), "--timeout", "30s", "--on-input", "exit", "--json"], 45000, [3]);
    const card = await companion.pendingRequest(deniedRun.threadId);
    if (deniedRun.state !== "needs-input" || card?.requestType !== "permission" ||
        (await companion.sourceActivity(deniedRun.threadId)).length) {
      throw new Error("Selected-source Deny check did not pause before access");
    }
    await companion.respond(deniedRun.threadId, card.requestId, "deny");
    const deniedMessages = await companion.messages(deniedRun.threadId);
    scopedPermissionDenied = deniedMessages.some((message) =>
      message.card?.requestId === card.requestId && message.card.answered === "deny") &&
      !(await companion.sourceActivity(deniedRun.threadId)).length;
    if (!scopedPermissionDenied) throw new Error("Denied selected-source read was not recorded or still ran");
    const revoked = await fetch(`${seedBase}/api/v2/agent-tokens/revoke`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ id: tokenId }),
    });
    if (!revoked.ok) throw new Error("Fixture grant revocation failed");
    const afterRevoke = await fetch(runnerMcpUrl, { method: "POST",
      headers: { "content-type": "application/json", Authorization: `Bearer ${runnerMcpToken}` },
      body: JSON.stringify({ jsonrpc: "2.0", id: 3, method: "tools/call",
        params: { name: "read_conversation", arguments: { conversation_id: selectedId } } }),
    });
    revokedGrantRejected = (await afterRevoke.json()).error?.code === -32603;
    if (!revokedGrantRejected) throw new Error("Revoked upstream grant still allowed a selected-source read");
  }
  summary = { runtimeVersion: "0.1.175", state: run.state,
    searchCalled: !scoped, sourceRead: true, sourceCited: true, draftPersistedWithSourceLink: true,
    selectedSourceOnly: scoped, progressStreamed: true, scopedPermissionApproved,
    scopedPermissionDenied, revokedGrantRejected,
    questionHandoffPaused: !realModel && !gateProof && !scoped,
    permissionDenialAccepted: !realModel && gateProof && !scoped,
    permissionApprovalResumed: !realModel && gateProof && !scoped,
    model: realModel ? "Claude API via bounded local proxy" : "deterministic fixture; no model inference verified" };
} finally {
  for (const child of children.reverse()) await stop(child);
  if (!process.env.SEED_PROOF_SCRATCH) {
    let removed = false;
    for (let attempt = 0; attempt < 10; attempt += 1) {
      try {
        await rm(scratch, { recursive: true, force: true });
        removed = true;
        break;
      } catch (error) {
        if (!(["EBUSY", "EPERM", "ENOTEMPTY"].includes(error.code)) || attempt === 9) throw error;
        await new Promise((done) => setTimeout(done, 300));
      }
    }
    if (!removed) throw new Error("Fixture data cleanup was not confirmed");
  }
}
if (summary) process.stdout.write(`${JSON.stringify(summary)}\n`, () => process.exit(0));
