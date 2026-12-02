/** Full selected-source companion journey against temporary SeedReflections and fixture model. */
import { spawn, execFileSync } from "node:child_process";
import { createInterface } from "node:readline";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { runOneJob, companionClient } from "./companion-worker.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const children = [];
const userSite = execFileSync("python", ["-c", "import site; print(site.getusersitepackages())"],
  { encoding: "utf8" }).trim();
async function start(file, extra = {}) {
  const child = spawn("python", [resolve(here, file)], {
    cwd: here, env: { ...process.env, PYTHONPATH: userSite, ...extra }, windowsHide: true,
    stdio: ["pipe", "pipe", "pipe"],
  });
  children.push(child);
  let errors = "";
  child.stderr.on("data", (part) => { errors = (errors + part).slice(-2000); });
  const lines = createInterface({ input: child.stdout });
  let timer;
  const port = await Promise.race([
    new Promise((done, fail) => {
      lines.on("line", (line) => { if (/^\d+$/.test(line)) done(Number(line)); });
      child.once("exit", (code) => fail(new Error(`${file} exited ${code}: ${errors}`)));
    }),
    new Promise((_, fail) => { timer = setTimeout(() => fail(new Error(`${file} startup timeout: ${errors}`)), 30000); }),
  ]).finally(() => clearTimeout(timer));
  return port;
}
async function json(base, path, method = "GET", data) {
  const response = await fetch(base + path, { method, headers: { "Content-Type": "application/json" },
    ...(data === undefined ? {} : { body: JSON.stringify(data) }) });
  const value = await response.json();
  if (!response.ok) throw new Error(`${path}: ${response.status} ${JSON.stringify(value)}`);
  return value;
}
async function cleanup() {
  for (const child of children.reverse()) {
    if (child.exitCode !== null) continue;
    child.kill("SIGTERM");
  }
}

try {
  const seedPort = await start("../runtime-spike/fixture_server.py", { SEED_REFLECTIONS_COMPANION_ENABLED: "1" });
  process.stderr.write("fixture-ready\n");
  const base = `http://127.0.0.1:${seedPort}`;
  const source = (await json(base, "/api/v2/conversations")).conversations[0];
  if (!source?.id) throw new Error("Fixture source unavailable");
  const modelPort = await start("mock_model.py", { SEED_SELECTED_CONVERSATION_ID: source.id });
  process.stderr.write("model-ready\n");
  const pair = await json(base, "/api/v2/companion/pair/request", "POST", {});
  const device = await json(base, "/api/v2/companion/pair/claim", "POST", {
    code: pair.code, name: "Temporary fixture worker",
  });
  const queued = (await json(base, "/api/v2/companion/jobs", "POST", {
    device_id: device.device_id, conversation_id: source.id, prompt: "Draft a restore rehearsal plan",
  })).job;
  process.stderr.write("job-queued\n");
  const api = companionClient(base, device.token);
  const deny = process.env.SEED_COMPANION_PROOF_DENY === "1";
  let decisions = 0;
  const approvals = (async () => {
    for (let i = 0; i < 100; i += 1) {
      await new Promise((done) => setTimeout(done, 1000));
      const detail = await json(base, `/api/v2/companion/jobs/${queued.id}`);
      if (["completed", "failed", "cancelled", "expired"].includes(detail.job.state)) return;
      if (detail.job.state !== "needs_input") continue;
      const event = detail.events.findLast((item) => item.kind === "permission_requested");
      if (!event || event.sequence <= decisions) continue;
      const request = event.payload.card;
      await json(base, `/api/v2/companion/jobs/${queued.id}/respond`, "POST", {
        request_id: request.requestId, generation: detail.job.generation, behavior: deny ? "deny" : "allow",
      });
      decisions = event.sequence;
      process.stderr.write(deny ? "denied-source-read\n" : "approved-source-read\n");
    }
    throw new Error("Approval loop timed out");
  })();
  let completed, rejected;
  try {
    completed = await runOneJob(queued, api, { server: base,
      modelUrl: `http://127.0.0.1:${modelPort}/v1`, modelId: "fixture-model",
      onStage: (name) => process.stderr.write(name + "\n") });
  } catch (error) { rejected = error; }
  await approvals;
  if (deny) {
    const outcome = await json(base, `/api/v2/companion/jobs/${queued.id}`);
    if (!rejected || outcome.job.state !== "failed" || outcome.job.artifact_id ||
        outcome.events.some((event) => event.kind === "source_read"))
      throw new Error("Deny did not block the source read and draft");
    process.stdout.write(JSON.stringify({state:outcome.job.state, denied:true, sourceRead:false}) + "\n");
    process.exitCode = 0;
  } else {
  if (rejected) throw rejected;
  if (completed.state !== "completed" || !completed.draft_text.includes("rehearse a restore"))
    throw new Error("Companion produced no grounded draft");
  const saved = await json(base, `/api/v2/companion/jobs/${queued.id}/save-draft`, "POST", { type: "plan" });
  if (saved.artifact.conversation_ids[0] !== source.id || saved.artifact.origin !== "companion_draft")
    throw new Error("Saved draft lost its selected-source link");
  process.stdout.write(JSON.stringify({ state: completed.state, approvals: decisions,
    source: source.title, artifact: saved.artifact.artifact_id, evidence: saved.artifact.evidence_status }) + "\n");
  }
} finally { await cleanup(); }
