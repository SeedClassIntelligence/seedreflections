/** Local, opt-in SeedReflections agent worker. No hosted runner or production secrets. */
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { LocalCompanion, sourceReaderProfile } from "./local_companion.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const cliPath = resolve(here, "node_modules/openmausbot/cli.js");
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const shortWait = (ms) => new Promise((done) => setTimeout(done, ms).unref());

export function checkedServerUrl(value) {
  const url = new URL(value);
  if (url.username || url.password || url.search || url.hash || url.pathname !== "/" ||
      !((url.protocol === "https:") || (url.protocol === "http:" && url.hostname === "127.0.0.1"))) {
    throw new Error("SeedReflections must be an HTTPS origin or 127.0.0.1 HTTP origin");
  }
  return url.origin;
}

export function checkedModelUrl(value) {
  const url = new URL(value);
  if (url.protocol !== "http:" || url.hostname !== "127.0.0.1" || url.username || url.password ||
      url.search || url.hash || url.pathname !== "/v1") {
    throw new Error("This companion accepts a local 127.0.0.1 OpenAI-compatible model at /v1");
  }
  return url.origin + url.pathname;
}

export function parseGroundedAnswer(answer) {
  if (typeof answer !== "string" || answer.length > 50000) throw new Error("Runner returned no bounded draft");
  const quote = answer.match(/^Quote:\s*(.+)$/mi)?.[1]?.trim();
  const source = answer.match(/^Source:\s*(.+),\s*message\s+(\d+)\.?\s*$/mi);
  if (!quote || !source || !source[1].trim() || !answer.includes(quote)) {
    throw new Error("Draft needs an exact Quote and Source line for the selected conversation");
  }
  return { output: answer, source_quote: quote, source_message: Number(source[2]),
    source_title: source[1].trim() };
}

function childEnvironment(scratch) {
  const env = {};
  for (const name of ["PATH", "Path", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TMP", "TEMP"]) {
    if (process.env[name]) env[name] = process.env[name];
  }
  for (const [name, folder] of Object.entries({
    HOME: "home", USERPROFILE: "home", APPDATA: "appdata", LOCALAPPDATA: "localappdata",
    XDG_CONFIG_HOME: "config", XDG_DATA_HOME: "data", XDG_CACHE_HOME: "cache", XDG_STATE_HOME: "state",
  })) env[name] = join(scratch, folder);
  return env;
}

async function freePort() {
  const listener = createServer();
  await new Promise((done) => listener.listen(0, "127.0.0.1", done));
  const port = listener.address().port;
  await new Promise((done) => listener.close(done));
  return port;
}

async function start(program, args, env, ready) {
  const child = spawn(program, args, { cwd: here, env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  let error = "";
  child.stderr.on("data", (part) => { error = (error + part).slice(-2000); });
  const lines = createInterface({ input: child.stdout });
  let timer;
  try {
    const result = await Promise.race([
      new Promise((done, fail) => {
        lines.on("line", (line) => { const value = ready(line); if (value !== undefined) done(value); });
        child.once("exit", (code) => fail(new Error(`Child exited ${code}: ${error}`)));
      }),
      new Promise((_, fail) => { timer = setTimeout(() => fail(new Error(`Child startup timed out: ${error}`)), 30000); }),
    ]);
    return { child, result };
  } catch (cause) {
    child.kill();
    throw cause;
  } finally {
    clearTimeout(timer);
  }
}

async function stop(child) {
  if (!child?.pid || child.exitCode !== null) return;
  child.kill("SIGTERM");
  await Promise.race([new Promise((done) => child.once("exit", done)), shortWait(2500)]);
  if (child.exitCode === null && child.signalCode === null && process.platform === "win32") {
    const killer = spawn("taskkill", ["/PID", String(child.pid), "/T", "/F"],
      { windowsHide: true, stdio: "ignore" });
    await Promise.race([new Promise((done) => { killer.once("exit", done); killer.once("error", done); }), shortWait(3000)]);
    if (killer.exitCode === null) killer.kill();
  }
  if (child.exitCode === null && child.signalCode === null)
    await Promise.race([new Promise((done) => child.once("exit", done)), shortWait(2500)]);
}

async function cli(args, port, env, accepted = [0]) {
  const child = spawn(process.execPath, [cliPath, ...args, "--port", String(port), "--json"],
    { cwd: here, env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "", stderr = "", oversized = false;
  child.stdout.on("data", (part) => {
    if (stdout.length + part.length > 1024 * 1024) { oversized = true; child.kill(); }
    else stdout += part;
  });
  child.stderr.on("data", (part) => { stderr = (stderr + part).slice(-2000); });
  let timer;
  const code = await Promise.race([
    new Promise((done) => child.once("exit", done)),
    new Promise((_, fail) => { timer = setTimeout(() => { child.kill(); fail(new Error("Runner CLI timed out")); }, 150000); }),
  ]).finally(() => clearTimeout(timer));
  if (oversized) throw new Error("Runner response exceeded the local companion limit");
  if (!accepted.includes(code)) throw new Error(`Runner CLI exited ${code}: ${stderr}`);
  return JSON.parse(stdout);
}

export function companionClient(server, token, fetcher = fetch) {
  const base = checkedServerUrl(server);
  if (!token || typeof token !== "string") throw new Error("Paired device token required");
  return async (path, method = "GET", data) => {
    const response = await fetcher(base + path, { method, headers: {
      Authorization: `Bearer ${token}`, ...(data === undefined ? {} : { "Content-Type": "application/json" }),
    }, ...(data === undefined ? {} : { body: JSON.stringify(data) }) });
    const body = await response.json();
    if (!response.ok) throw new Error(`SeedReflections ${path}: ${response.status} ${body.error || "request failed"}`);
    return body;
  };
}

export async function runOneJob(job, api, options = {}) {
  const stage = options.onStage || (() => {});
  const server = checkedServerUrl(options.server);
  const modelUrl = checkedModelUrl(options.modelUrl);
  const modelId = options.modelId;
  if (!/^[A-Za-z0-9._:-]{1,100}$/.test(modelId || "")) throw new Error("Choose a local model ID");
  if (!job || job.state !== "queued" || !/^[a-f0-9]{32}$/.test(job.id) || !job.conversation_id) {
    throw new Error("Expected a queued selected-source job");
  }
  const claimed = await api(`/api/v2/companion/device/jobs/${job.id}/claim`, "POST", {});
  stage("claimed");
  const grant = claimed.source_grant_token;
  let scratch, env;
  const children = [];
  let current = claimed.job;
  try {
    scratch = await mkdtemp(join(tmpdir(), "seed-companion-"));
    env = childEnvironment(scratch);
    for (const folder of ["home", "appdata", "localappdata", "config", "data", "cache", "state"]) {
      await mkdir(join(scratch, folder), { recursive: true });
    }
    const proxyToken = randomBytes(32).toString("hex");
    const proxy = await start(options.python || "python", [resolve(here, "scoped_mcp_proxy.py")], {
      ...env, SEED_MCP_UPSTREAM: server + "/mcp", SEED_MCP_BEARER: grant,
      SEED_PROXY_BEARER: proxyToken, SEED_ALLOWED_CONVERSATION_IDS: JSON.stringify([job.conversation_id]),
      ...(server.startsWith("https:") ? { SEED_ALLOWED_HTTPS_ORIGIN: server } : {}),
    }, (line) => /^\d+$/.test(line) ? Number(line) : undefined);
    children.push(proxy.child);
    stage("proxy-ready");
    const port = await freePort();
    const dataDir = join(scratch, "runner");
    await mkdir(dataDir);
    await writeFile(join(dataDir, "config.json"), JSON.stringify({
      instances: { local: { driver: "openai-compat", displayName: "Local model",
        environment: { SEED_LOCAL_DUMMY_KEY: "local-only" },
        config: { url: modelUrl, apiKeyEnv: "SEED_LOCAL_DUMMY_KEY", model: modelId } } },
      mcpServers: { seedreflections: { type: "http", url: `http://127.0.0.1:${proxy.result}/mcp`,
        headers: { Authorization: `Bearer ${proxyToken}` } } },
    }));
    const runner = await start(process.execPath,
      [cliPath, "serve", "--no-pair", "--no-open", "--local", "--port", String(port), "--data-dir", dataDir], env,
      (line) => line.includes(`server on http://127.0.0.1:${port}`) ? true : undefined);
    children.push(runner.child);
    stage("runner-ready");
    const bot = new LocalCompanion(`http://127.0.0.1:${port}/`);
    await cli(["set-model", "MausBot", "--model", `local/${modelId}`], port, env);
    const profileFile = join(scratch, "profile.json");
    await writeFile(profileFile, JSON.stringify(sourceReaderProfile(`local/${modelId}`, "MausBot", true)));
    await cli(["team", "apply", profileFile], port, env);
    stage("profile-ready");
    const task = `${job.prompt}\n\nRead only the selected SeedReflections conversation ${job.conversation_id}. ` +
      "Use its read_conversation tool. Return a draft with one exact source sentence on a separate Quote: line " +
      "and a final Source: <exact conversation title>, message <number> line. Do not claim that unverified assertions are sourced.";
    let run = await cli(["run", "MausBot", task, "--timeout", "2m", "--on-input", "exit"], port, env, [0, 3]);
    stage("run-" + run.state);
    const threadId = run.threadId;
    if (!threadId) throw new Error("Runner returned no thread ID");
    for (let turn = 0; run.state === "needs-input" && turn < 10; turn += 1) {
      const card = await bot.pendingRequest(threadId);
      let argumentsObject;
      try { argumentsObject = JSON.parse(card?.subtitle); } catch { /* reject below */ }
      if (card?.requestType !== "permission" || !card.options?.includes("Allow") ||
          !card.options?.includes("Deny") || argumentsObject?.conversation_id !== job.conversation_id) {
        throw new Error("Runner asked for an action outside the selected source");
      }
      const request = await api(`/api/v2/companion/device/jobs/${job.id}/permission`, "POST", {
        card: { ...card, tool_name: "seedreflections_read_conversation" },
      });
      current = request.job;
      stage("permission-requested");
      let decision;
      for (let wait = 0; wait < 180; wait += 1) {
        await sleep(1000);
        const state = await api(`/api/v2/companion/device/jobs/${job.id}`);
        current = state.job;
        if (["cancelled", "expired", "failed"].includes(current.state)) throw new Error(`Job ${current.state}`);
        decision = state.events.findLast((event) => event.kind === "permission_decision" &&
          event.payload.request_id === card.requestId)?.payload.behavior;
        if (decision) break;
      }
      if (!decision) throw new Error("Permission request timed out");
      await bot.respond(threadId, card.requestId, decision);
      stage("permission-" + decision);
      run = await cli(["wait", "--thread", threadId, "--timeout", "2m", "--on-input", "exit"], port, env, [0, 3]);
      stage("wait-" + run.state);
    }
    if (!["completed", "idle"].includes(run.state)) throw new Error(`Runner ended ${run.state}`);
    const sourceActivity = await bot.sourceActivity(threadId);
    if (!sourceActivity.some((item) => item.tool.name === "seedreflections_read_conversation")) {
      throw new Error("Runner never read the selected source");
    }
    const messages = await bot.messages(threadId);
    const answer = run.reply?.text ?? messages.findLast((message) => message.role === "bot" &&
      message.kind === "text" && typeof message.text === "string")?.text;
    const draft = parseGroundedAnswer(answer);
    const completed = await api(`/api/v2/companion/device/jobs/${job.id}/complete`, "POST", draft);
    stage("completed");
    return completed.job;
  } catch (error) {
    if (!["cancelled", "expired", "failed"].includes(current?.state)) {
      await api(`/api/v2/companion/device/jobs/${job.id}/failed`, "POST", {
        reason: String(error?.message || error).slice(0, 200),
      }).catch(() => {});
    }
    throw error;
  } finally {
    for (const child of children.reverse()) { stage("stopping-child"); await stop(child); stage("stopped-child"); }
    if (scratch) {
      stage("removing-scratch");
      await rm(scratch, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
      stage("scratch-removed");
    }
  }
}

async function main() {
  const server = checkedServerUrl(process.env.SEED_COMPANION_SERVER || "http://127.0.0.1:8476/");
  const modelUrl = checkedModelUrl(process.env.SEED_COMPANION_MODEL_URL || "http://127.0.0.1:11434/v1");
  const modelId = process.env.SEED_COMPANION_MODEL_ID;
  if (!modelId) throw new Error("Set SEED_COMPANION_MODEL_ID to an installed local model");
  let token = process.env.SEED_COMPANION_DEVICE_TOKEN;
  if (!token) {
    const input = createInterface({ input: process.stdin, output: process.stdout });
    const code = await new Promise((done) => input.question("SeedReflections pairing code: ", done));
    input.close();
    const response = await fetch(server + "/api/v2/companion/pair/claim", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: code.trim(), name: "Local OpenMausBot companion" }) });
    if (!response.ok) throw new Error(`Pairing failed: HTTP ${response.status}`);
    token = (await response.json()).token;
  }
  const api = companionClient(server, token);
  process.stdout.write("Local companion paired. Waiting for selected-source jobs.\n");
  while (true) {
    const next = await api("/api/v2/companion/device/next");
    if (next.job) {
      try {
        const result = await runOneJob(next.job, api, { server, modelUrl, modelId });
        process.stdout.write(`Draft ready for review: ${result.id}\n`);
      } catch (error) { process.stderr.write(`Companion job failed: ${error.message}\n`); }
    } else await sleep(2000);
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((error) => { process.stderr.write(`${error.message}\n`); process.exitCode = 1; });
}
