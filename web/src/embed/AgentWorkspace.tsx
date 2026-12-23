import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MarkdownView } from "../components/MarkdownView";

function OpIcon({ name, size = 14 }: { name?: string; size?: number }) {
  const key = (name || "").trim().toLowerCase();
  const base = {
    width: size,
    height: size,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.75,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    "aria-hidden": true as const,
    style: { flexShrink: 0, display: "inline-block", verticalAlign: "-2px" },
  };
  if (key === "mic" || key === "audio") {
    return (
      <svg {...base}>
        <rect x="9" y="2" width="6" height="11" rx="3" />
        <path d="M5 10a7 7 0 0 0 14 0" />
        <line x1="12" y1="17" x2="12" y2="22" />
      </svg>
    );
  }
  if (key === "paperclip" || key === "attach") {
    return (
      <svg {...base}>
        <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
      </svg>
    );
  }
  if (key === "layout" || key === "🎨") {
    return (
      <svg {...base}>
        <rect x="3" y="3" width="18" height="18" rx="2" />
        <line x1="3" y1="9" x2="21" y2="9" />
        <line x1="9" y1="21" x2="9" y2="9" />
      </svg>
    );
  }
  if (key === "code" || key === "⚙️" || key === "⚙") {
    return (
      <svg {...base}>
        <polyline points="16 18 22 12 16 6" />
        <polyline points="8 6 2 12 8 18" />
      </svg>
    );
  }
  if (key === "compass" || key === "🧭") {
    return (
      <svg {...base}>
        <circle cx="12" cy="12" r="9" />
        <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" />
      </svg>
    );
  }
  if (key === "file-text" || key === "file" || key === "📑" || key === "📄") {
    return (
      <svg {...base}>
        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
        <polyline points="14 2 14 8 20 8" />
        <line x1="8" y1="13" x2="16" y2="13" />
        <line x1="8" y1="17" x2="13" y2="17" />
      </svg>
    );
  }
  if (key === "pen" || key === "edit" || key === "✍️" || key === "✍") {
    return (
      <svg {...base}>
        <path d="M12 20h9" />
        <path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" />
      </svg>
    );
  }
  if (key === "layers" || key === "🌱") {
    return (
      <svg {...base}>
        <polygon points="12 2 2 7 12 12 22 7 12 2" />
        <polyline points="2 17 12 22 22 17" />
        <polyline points="2 12 12 17 22 12" />
      </svg>
    );
  }
  if (key === "menu") {
    return (
      <svg {...base}>
        <line x1="4" y1="6" x2="20" y2="6" />
        <line x1="4" y1="12" x2="20" y2="12" />
        <line x1="4" y1="18" x2="20" y2="18" />
      </svg>
    );
  }
  if (key === "scissors") {
    return (
      <svg {...base}>
        <circle cx="6" cy="6" r="3" />
        <circle cx="6" cy="18" r="3" />
        <line x1="20" y1="4" x2="8.12" y2="15.88" />
        <line x1="14.47" y1="14.48" x2="20" y2="20" />
        <line x1="8.12" y1="8.12" x2="12" y2="12" />
      </svg>
    );
  }
  if (key === "pin-on") {
    return (
      <svg {...base} fill="currentColor">
        <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" />
      </svg>
    );
  }
  if (key === "pin-off") {
    return (
      <svg {...base}>
        <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" />
      </svg>
    );
  }
  return (
    <svg {...base}>
      <rect x="4" y="4" width="16" height="16" rx="2" />
      <line x1="9" y1="9" x2="15" y2="9" />
      <line x1="9" y1="13" x2="15" y2="13" />
    </svg>
  );
}

export interface WorkspaceHostCallbacks {
  onOpenSources?: (tab?: string) => void;
  onOpenReview?: () => void;
  onSourcesImported?: () => void;
  onArtifactSaved?: () => void;
  onToggleMemory?: () => void;
  onOpenTools?: () => void;
  onOpenSettings?: () => void;
}

export interface ProjectSummary {
  project_id: string;
  id?: string;
  name: string;
  description?: string;
  instructions?: string;
  conversation_count?: number;
  thread_count?: number;
}

export interface WorkspaceBridgeHandle {
  setFocusSeed: (seed: { seed_id: string; title: string } | null) => void;
  attachConversation: (conv: { conversation_id: string; title: string; platform?: string }) => void;
  openArtifact: (artifactId: string) => void;
  clearSession: () => void;
  reloadSources: () => void;
  searchLibrary: (query: string) => void;
  setActiveProject: (project: { project_id: string; name: string; description?: string } | null) => void;
}

interface AttachedFile {
  filename: string;
  kind: string;
  mime_type?: string;
  data_b64?: string;
  bytes: number;
  preview: string;
  text: string;
  conversation_id?: string | null;
  total_chars?: number;
  total_chunks?: number;
  truncated?: boolean;
}

interface AttachedConversation {
  conversation_id: string;
  title: string;
  platform?: string;
  preview?: string;
  updated_at?: string;
}

interface StepItem {
  id: string;
  label: string;
  status: "in_progress" | "done";
}

interface ToolTraceItem {
  id?: string;
  tool: string;
  label?: string;
  args: Record<string, unknown>;
  ok?: boolean;
  summary?: string;
}

interface CitedSource {
  conversation_id: string;
  title: string;
  messages: number[];
  originals?: { total: number; seed: boolean; fingerprint: string };
}

type OriginalDocument = { name: string; position: number; ordinal: number; body: string };

function OriginalReader({ source, latest }: { source: CitedSource; latest: boolean }) {
  const manifest = source.originals!;
  const [open, setOpen] = useState(latest);
  const [docs, setDocs] = useState<OriginalDocument[]>([]);
  const [index, setIndex] = useState(0);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [copyLabel, setCopyLabel] = useState("Copy text");
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setError("");
    apiJson<{ documents: OriginalDocument[] }>("/api/v2/work/originals", {
      method: "POST", signal: controller.signal,
      body: JSON.stringify({ conversation_id: source.conversation_id, ...manifest }),
    }).then(({ documents }) => {
      if (controller.signal.aborted) return;
      if (documents.length !== manifest.total || documents.some((doc, i) =>
        doc.position !== i + 1 || doc.ordinal !== source.messages[i] || !doc.body)) {
        throw new Error("The returned collection is incomplete. Please run the lookup again.");
      }
      setDocs(documents);
    }).catch(err => {
      if (!controller.signal.aborted) setError(err.message || "Unable to retrieve the originals.");
    });
    return () => controller.abort();
  }, [open, attempt, source]);
  if (!open) return <button type="button" className="aw-turn-act-btn" onClick={() => setOpen(true)}>Read {manifest.total} originals</button>;
  if (error) return <div role="alert">{error} <button type="button" className="aw-turn-act-btn" onClick={() => setAttempt(attempt + 1)}>Retry</button></div>;
  const current = docs[index];
  if (!current) return <div role="status">Verifying {manifest.total} original messages…</div>;
  function download(all: boolean) {
    const text = all ? docs.map(d => d.body).join("\n\n") : current.body;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    a.download = (manifest.seed ? "SeedFlow" : "Originals") + "-" + (all ? "all-" + docs.length : current.position) + ".txt";
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }
  function select(i: number) {
    setIndex(i);
    setCopyLabel("Copy text");
  }
  return <section className="aw-originals" aria-label="Original documents">
    <select aria-label="Choose original document" value={index} onChange={e => select(Number(e.target.value))}>
      {docs.map((d,i) => <option key={d.position} value={i}>{d.name}</option>)}
    </select>
    <div className="aw-original-controls">
      <button type="button" className="aw-turn-act-btn" disabled={!index} onClick={() => select(index - 1)}>Previous</button>
      <span aria-live="polite">{index + 1} of {docs.length} · #{current.ordinal}</span>
      <button type="button" className="aw-turn-act-btn" disabled={index + 1 === docs.length} onClick={() => select(index + 1)}>Next</button>
    </div>
    <pre key={index} tabIndex={0}>{current.body}</pre>
    <div className="aw-original-controls">
      <button type="button" className="aw-turn-act-btn" onClick={async () => {
        try { await navigator.clipboard.writeText(current.body); setCopyLabel("Copied"); }
        catch { setCopyLabel("Copy failed · download instead"); }
      }}>{copyLabel}</button>
      <button type="button" className="aw-turn-act-btn" onClick={() => download(false)}>Download this text</button>
      <button type="button" className="aw-turn-act-btn" onClick={() => download(true)}>Download all {docs.length} (.txt)</button>
      <button type="button" className="aw-turn-act-btn" onClick={() => { setDocs([]); setOpen(false); }}>Collapse</button>
    </div>
  </section>;
}

interface ArtifactRecord {
  artifact_id: string;
  id?: string;
  kind?: string;
  type?: string;
  title: string;
  content_md: string;
  content?: string;
  status?: string;
  state?: string;
  project_id?: string | null;
  current_version?: number;
  signature_state?: string;
  certificate_url?: string | null;
  updated_at?: string;
}

interface ProposalRecord {
  id: string;
  kind: "artifact_revision" | "decision";
  status: string;
  artifact_id?: string | null;
  diff_text?: string | null;
  payload: Record<string, unknown>;
}

interface PlanStepItem {
  title: string;
  status: "pending" | "in_progress" | "done";
}

interface GeneratedFileRecord {
  file_id: string;
  filename: string;
  mime_type?: string;
  size_bytes: number;
  download_url: string;
}

interface MemoryNoteRecord {
  id: string;
  note_key: string;
  category?: string;
  content: string;
}

interface PendingPythonRunRecord {
  run_id: string;
  code: string;
  code_sha256: string;
  description: string;
  status: "pending_approval" | "executing" | "executed" | "rejected";
  result?: {
    ok?: boolean;
    stdout?: string;
    stderr?: string;
    error?: string;
    files_created?: GeneratedFileRecord[];
  };
}

interface ThreadTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  attachedConversations?: AttachedConversation[];
  attachedFiles?: AttachedFile[];
  steps?: StepItem[];
  plan?: PlanStepItem[];
  tools?: ToolTraceItem[];
  sources?: CitedSource[];
  drafts?: ArtifactRecord[];
  proposals?: ProposalRecord[];
  files?: GeneratedFileRecord[];
  pendingPythonRuns?: PendingPythonRunRecord[];
  memories?: MemoryNoteRecord[];
  usage?: {
    prompt_tokens: number;
    completion_tokens: number;
    cost_usd: number;
    provider?: string;
    model?: string;
    lane_label?: string;
    zdr?: boolean;
  };
  error?: string;
  streaming?: boolean;
  companionJobId?: string;
}

const KNOWN_MODEL_LABELS: Record<string, string> = {
  "google/gemini-4-neon": "Gemini 4 Neon",
  "google/gemini-4-hydrogen": "Gemini 4 Hydrogen",
  "anthropic/claude-sonnet-5.5": "Claude Sonnet 5.5",
  "openai/gpt-5.3-codex": "GPT-5.3 Codex",
  "openai/gpt-5.1-codex-mini": "GPT-5.1 Codex Mini",
  "openai/gpt-5.6-luna": "GPT-5.6 Luna",
  "z-ai/glm-5.4": "GLM-5.4",
  "z-ai/glm-5.3-flash": "GLM-5.3 Flash",
  "deepseek/deepseek-v4-pro": "DeepSeek V4 Pro",
  "deepseek/deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
  "qwen/qwen4-35b-a3b": "Qwen 4 35B A3B",
};

function formatAttributionModel(modelId?: string): string {
  const raw = (modelId || "").trim();
  if (!raw) return "";
  if (KNOWN_MODEL_LABELS[raw]) return KNOWN_MODEL_LABELS[raw];
  const base = raw.includes("/") ? raw.split("/").slice(1).join("/") : raw;
  return base;
}

interface SessionSummary {
  id: string;
  title?: string;
  pinned?: boolean;
  turn_count?: number;
  preview?: string;
  pending_proposals?: number;
  runtime_kind: string;
  model_id: string;
  updated_at: string;
}

function formatRelativeTime(iso?: string): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "just now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 14) return `${days}d ago`;
  return new Date(ts).toLocaleDateString();
}

interface RunnerSpec {
  id: string;
  name: string;
  license: string;
  description: string;
  scopes: string[];
}

interface CompanionDevice {
  id: string;
  name: string;
  platform?: string;
  status?: string;
}

interface CompanionJob {
  id: string;
  status: string;
  state?: string;
  prompt: string;
  runner?: string;
  runner_id?: string;
  capability_scope?: string;
  workspace_path?: string | null;
  generation?: number;
  draft_text?: string | null;
  diff_text?: string | null;
  changed_files?: string[];
  command_results?: Array<{ command: string; exit_code: number; stdout?: string; stderr?: string }>;
  error?: string | null;
  recent_steps?: Array<{ step: string; tool?: string; target?: string; status?: string; detail?: string }>;
  pending_permission?: {
    id: string;
    request_id?: string;
    tool: string;
    target?: string;
    summary?: string;
    scope?: string;
    generation?: number;
  } | null;
}

interface WorkPackageAttachment {
  id: string;
  filename: string;
  direction: string;
  kind: string;
  mime_type?: string;
  status: string;
  message_ordinal?: number;
  byte_size?: number;
  expected_byte_size?: number | null;
  version_label?: string | null;
  downloadable?: boolean;
}

interface WorkPackageCoverage {
  total: number;
  original_files_preserved?: number;
  recovered_bytes?: number;
  readable_text_only?: number;
  missing: number;
  complete: boolean;
  status: string;
  label: string;
}

interface SourceMessage {
  ordinal: number;
  role: string;
  content: string;
  created_at?: string;
  attachments?: WorkPackageAttachment[];
}

interface CanvasSourceView {
  conversation_id: string;
  title: string;
  citedOrdinals: number[];
  messages: SourceMessage[];
  attachments?: WorkPackageAttachment[];
  attachment_coverage?: WorkPackageCoverage | null;
  loading: boolean;
}

interface ModelOptionsCatalog {
  platform_ai: {
    label: string;
    available: boolean;
    cloud_configured: boolean;
    default_provider: string;
    default_model: string;
    zdr_enforced?: boolean;
    routing_lanes?: Array<{
      lane: string;
      label: string;
      description: string;
      model: string;
      fallback: string;
      supports_vision: boolean;
      zdr: boolean;
      input_per_m: number;
      output_per_m: number;
    }>;
    curated_models?: Array<{
      id: string;
      label: string;
      tier: string;
    }>;
    providers: Array<{
      provider: string;
      label: string;
      available: boolean;
      models: string[];
      installed_models?: string[];
      note?: string;
    }>;
  };
  own_key: {
    label: string;
    any_connected: boolean;
    providers: Array<{
      provider: string;
      label: string;
      connected: boolean;
      models: string[];
    }>;
  };
  any_ready?: boolean;
  connection_note: string;
}

type PopoverKind = null | "sessions" | "sources" | "runtime" | "model" | "scope" | "skills" | "projects";
type CanvasTab = "live" | "preview" | "edit" | "diff" | "source";
type RecentFilter = "all" | "seeds" | "sources" | "artifacts";

interface SkillSpec {
  id: string;
  name: string;
  category: string;
  icon?: string;
  description?: string;
  instructions?: string;
  builtin?: boolean;
}

function extractHtmlPreview(text: string | null | undefined): string | null {
  const raw = String(text || "").trim();
  if (!raw) return null;
  if (/^<!doctype\s+html/i.test(raw) || /^<html[\s>]/i.test(raw)) {
    return raw;
  }
  const fence = /```html\s*\r?\n([\s\S]*?)```/i.exec(raw);
  if (fence && fence[1] && fence[1].trim().length > 20) {
    const body = fence[1].trim();
    if (/^<!doctype\s+html/i.test(body) || /^<html[\s>]/i.test(body)) {
      return body;
    }
    return `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head><body>${body}</body></html>`;
  }
  return null;
}

interface DeepWorkJobRecord {
  id: string;
  session_id: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  prompt: string;
  steps?: StepItem[];
  tools?: Array<{ id?: string; tool: string; ok?: boolean | null; summary?: string }>;
  plan?: Array<{ title: string; status: string }>;
  files?: Array<{ file_id: string; filename: string; mime_type?: string; size_bytes?: number; download_url?: string }>;
  final_text?: string;
  error?: string;
  routing?: { provider?: string; model?: string; lane_label?: string; zdr?: boolean };
  usage?: { prompt_tokens?: number; completion_tokens?: number; cost_usd?: number };
  created_at?: string;
  completed_at?: string;
}

interface SuggestedSeedItem {
  id: string;
  title: string;
  interpretation: string;
  kind: string;
  conversation_id?: string;
  conversation_title?: string;
  platform?: string;
  created_at?: string;
}

const MODEL_PRESETS: Record<string, { label: string; defaultModel: string; models: string[] }> = {
  openrouter: {
    label: "Auto · Multi-Model (OpenRouter ZDR)",
    defaultModel: "auto",
    models: [
      "auto",
      "google/gemini-4-neon",
      "google/gemini-4-hydrogen",
      "anthropic/claude-sonnet-5.5",
      "openai/gpt-5.3-codex",
      "openai/gpt-5.1-codex-mini",
      "openai/gpt-5.6-luna",
      "z-ai/glm-5.4",
      "deepseek/deepseek-v4-pro",
      "qwen/qwen4-35b-a3b",
      "z-ai/glm-5.3-flash",
      "deepseek/deepseek-v4.1-flash",
    ],
  },
  ollama: {
    label: "Ollama",
    defaultModel: "qwen4:35b-a3b",
    models: ["qwen4:35b-a3b", "qwen2.5:7b", "llama3.1:8b", "deepseek-r1:8b", "mistral:7b"],
  },
  gemini: {
    label: "Gemini",
    defaultModel: "gemini-2.5-flash",
    models: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
  },
  anthropic: {
    label: "Claude",
    defaultModel: "claude-sonnet-4-20250514",
    models: ["claude-sonnet-4-20250514", "claude-3-5-haiku-20241022"],
  },
  openai: {
    label: "OpenAI",
    defaultModel: "gpt-4o-mini",
    models: ["gpt-4o-mini", "gpt-4o", "o3-mini"],
  },
};

function detectPrivateAiChatProvider(rawUrl: string): "ChatGPT" | "Claude" | "Gemini" | null {
  try {
    const u = new URL(rawUrl.trim());
    const host = u.hostname.toLowerCase();
    const path = u.pathname || "";
    if ((host === "chatgpt.com" || host === "chat.openai.com") && /^\/c\/[0-9a-zA-Z-]{6,}/.test(path)) {
      return "ChatGPT";
    }
    if (host === "claude.ai" && /^\/chat\/[0-9a-zA-Z-]{6,}/.test(path)) {
      return "Claude";
    }
    if (host === "gemini.google.com" && /^\/app\/[0-9a-zA-Z_-]{4,}/.test(path)) {
      return "Gemini";
    }
  } catch {
    // ignore partial / invalid URL while typing
  }
  return null;
}

function timeGreeting(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

function authHeaders(): Record<string, string> {
  const token =
    window.localStorage.getItem("seedreflections_access_token") ||
    window.localStorage.getItem("scia_session_token") ||
    window.localStorage.getItem("seedreflections_token") ||
    window.localStorage.getItem("sr_access_token") ||
    "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function apiJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...authHeaders(),
    ...(init.headers as Record<string, string> | undefined),
  };
  if (init.body && !(init.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, { ...init, headers, credentials: "same-origin" });
  const text = await resp.text();
  let data: unknown = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    const msg =
      (data as { detail?: string; error?: string })?.detail ||
      (data as { error?: string })?.error ||
      `HTTP ${resp.status}`;
    const err = new Error(msg) as Error & { status?: number };
    err.status = resp.status;
    throw err;
  }
  return data as T;
}

async function uploadArchive(file: File, progress: (label: string) => void) {
  const part = 4 * 1024 * 1024;
  if (!file.size) throw new Error("Uploaded file is empty");
  if (file.size <= part) {
    const form = new FormData();
    form.append("file", file);
    return apiJson<{ job_id?: string }>("/api/v2/imports/upload", { method: "POST", body: form });
  }
  const hash = async (input: ArrayBuffer) =>
    Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", input)), b => b.toString(16).padStart(2,"0")).join("");
  const chunks: string[] = [];
  for (let i = 0; i < file.size; i += part) {
    progress("Checking file " + Math.round(100*i/file.size) + "%");
    chunks.push(await hash(await file.slice(i, i+part).arrayBuffer()));
  }
  const manifest = await hash(new TextEncoder().encode(chunks.join("")).buffer);
  const path = "/api/v2/imports/parts";
  const start = await apiJson<{id:string; offset:number}>(path, {
    method: "POST", body: JSON.stringify({ filename:file.name, size:file.size, manifest }),
  });
  let offset = start.offset;
  while (offset < file.size) {
    progress((start.offset ? "Resuming " : "Uploading ") + Math.floor(100*offset/file.size) + "%");
    const url = path + "/" + start.id + "?offset=" + offset + "&digest=" + chunks[offset/part];
    for (let attempt=0; ; attempt++) {
      try {
        const res = await apiJson<{offset:number; job_id?:string}>(url, {
          method:"POST", body:file.slice(offset,offset+part), headers:{"Content-Type":"application/octet-stream"},
          signal: AbortSignal.timeout(120000),
        });
        if (res.job_id) return res;
        if (!(res.offset > offset && res.offset < file.size)) throw new Error("Invalid upload offset");
        offset = res.offset;
        break;
      } catch (err) {
        const status = (err as {status?:number}).status;
        if (status && status < 500) throw err;
        if (attempt >= 3) throw new Error("Transfer interrupted. Select the same file to resume from the last verified part.");
        progress("Reconnecting. Verified parts are saved.");
        await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** attempt));
      }
    }
  }
  throw new Error("No import receipt received");
}

export const AgentWorkspace: React.FC<{
  callbacks?: WorkspaceHostCallbacks;
  onRegisterBridge?: (handle: WorkspaceBridgeHandle) => void;
}> = ({ callbacks, onRegisterBridge }) => {
  // Core conversation state
  const [userName, setUserName] = useState("");
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sessionTitle, setSessionTitle] = useState<string>("");
  const [activeWorkTab, setActiveWorkTab] = useState<"threads" | "drafts">("threads");
  const [renamingSessionId, setRenamingSessionId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState<string>("");
  const [turns, setTurns] = useState<ThreadTurn[]>([]);
  const [prompt, setPrompt] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [sseConnected, setSseConnected] = useState(false);
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({});
  const [expandedActivity, setExpandedActivity] = useState<Record<string, boolean>>({});
  const [isScrolledUp, setIsScrolledUp] = useState(false);
  const [copiedTurnId, setCopiedTurnId] = useState<string | null>(null);
  const [savingArtifactTurnId, setSavingArtifactTurnId] = useState<string | null>(null);
  const [srt1Summary, setSrt1Summary] = useState<{
    stream_id?: string;
    state_version?: number;
    active_intent?: string | null;
    current_focus?: string | null;
    continuation_point?: string | null;
    decisions_count?: number;
    corrections_count?: number;
    constraints_count?: number;
    unresolved_count?: number;
    seeds_count?: number;
    reasoning_traces_count?: number;
    branches_count?: number;
    tokens_avoided?: number;
    full_history_reads_avoided?: number;
    avg_package_size?: number;
    state_only_pct?: number;
  } | null>(null);
  const [srt1ModalOpen, setSrt1ModalOpen] = useState(false);
  const [srt1Detail, setSrt1Detail] = useState<{
    stream_id: string;
    state: Record<string, unknown>;
    metrics: Record<string, unknown>;
    pending_clarifications: Array<{ clarification_id: string; reason?: string; delta?: Record<string, unknown> }>;
  } | null>(null);
  const [srt1Busy, setSrt1Busy] = useState(false);
  const [srt1Notice, setSrt1Notice] = useState<string | null>(null);
  const [chatsFilter, setChatsFilter] = useState("");
  const [chatsRailOpen, setChatsRailOpen] = useState<boolean>(() => {
    if (window.innerWidth <= 900) return false;
    try {
      const saved = window.localStorage.getItem("seed_ws_chats_rail");
      if (saved === "1") return true;
      if (saved === "0") return false;
    } catch {
      // ignore
    }
    return typeof window !== "undefined" ? window.innerWidth >= 1040 : true;
  });

  // Context attachments & focus
  const [focusSeed, setFocusSeed] = useState<{ seed_id: string; title: string } | null>(null);
  const [projectsList, setProjectsList] = useState<ProjectSummary[]>([]);
  const [activeProject, setActiveProjectState] = useState<ProjectSummary | null>(null);
  const [projectModal, setProjectModal] = useState<null | "create" | "instructions" | "bulk_assign">(null);
  const [newProjName, setNewProjName] = useState("");
  const [newProjDesc, setNewProjDesc] = useState("");
  const [newProjMatchQuery, setNewProjMatchQuery] = useState("");
  const [projInstructionsDraft, setProjInstructionsDraft] = useState("");
  const [bulkAssignQuery, setBulkAssignQuery] = useState("");
  const [projectBusy, setProjectBusy] = useState(false);
  const [assigningConv, setAssigningConv] = useState<AttachedConversation | null>(null);
  const [attachedConvs, setAttachedConvs] = useState<AttachedConversation[]>([]);
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const [attachedOnlyScope, setAttachedOnlyScope] = useState<boolean>(true);
  const [fileReceipts, setFileReceipts] = useState<{ name: string; status: string }[]>([]);
  const [uploadingFile, setUploadingFile] = useState(false);
  const [draggingOver, setDraggingOver] = useState(false);

  // Inline Paste Note / Idea Modal
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteTitle, setPasteTitle] = useState("");
  const [pasteText, setPasteText] = useState("");

  // Inline Web Page Importer Modal
  const [webModalOpen, setWebModalOpen] = useState(false);
  const [webUrl, setWebUrl] = useState("");
  const [webImporting, setWebImporting] = useState(false);
  const [webError, setWebError] = useState<string | null>(null);

  // Inline Browser Clipper Modal (1-click ZIP download + Clipper token generator)
  const [clipperModalOpen, setClipperModalOpen] = useState(false);
  const [clipperToken, setClipperToken] = useState<string | null>(null);
  const [clipperBusy, setClipperBusy] = useState(false);
  const [clipperError, setClipperError] = useState<string | null>(null);
  const [clipperCopied, setClipperCopied] = useState(false);

  // Inline Tools Quick Modal (live workspace tools & connectors)
  const [toolsModalOpen, setToolsModalOpen] = useState(false);
  const [toolsLoading, setToolsLoading] = useState(false);
  const [toolsError, setToolsError] = useState<string | null>(null);
  const [workspaceTools, setWorkspaceTools] = useState<
    Array<{ id: string; name: string; description?: string; status?: string; connected?: boolean; configured?: boolean }>
  >([]);
  const [liveConnectors, setLiveConnectors] = useState<
    Array<{
      provider_id: string;
      display_name: string;
      status: string;
      detail: string;
      auth_method?: string;
      connected_at?: string | null;
    }>
  >([]);
  const [githubPatInput, setGithubPatInput] = useState("");
  const [connectorBusyId, setConnectorBusyId] = useState<string | null>(null);
  const [connectorNotice, setConnectorNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  // Archive sources, suggested seeds, live Library search & inline import banner
  const [archiveSources, setArchiveSources] = useState<AttachedConversation[]>([]);
  const [totalConversations, setTotalConversations] = useState(0);
  const [suggestedSeeds, setSuggestedSeeds] = useState<SuggestedSeedItem[]>([]);
  const [pendingSeedCount, setPendingSeedCount] = useState(0);
  const [recentArtifacts, setRecentArtifacts] = useState<ArtifactRecord[]>([]);
  const [recentFilter, setRecentFilter] = useState<RecentFilter>("all");
  const [libraryQuery, setLibraryQuery] = useState("");
  const [librarySort, setLibrarySort] = useState<"newest" | "title_asc" | "title_desc" | "oldest" | "platform">("newest");
  const [cleaningTitles, setCleaningTitles] = useState(false);
  const [libraryPage, setLibraryPage] = useState(0);
  const [librarySearching, setLibrarySearching] = useState(false);
  const [importBanner, setImportBanner] = useState<{
    state: "working" | "done" | "error";
    title: string;
    detail: string;
  } | null>(null);
  const [sourceQuery, setSourceQuery] = useState("");

  // Compact composer controls (hidden inside sleek popovers)
  const [openPopover, setOpenPopover] = useState<PopoverKind>(null);
  const [modelOptions, setModelOptions] = useState<ModelOptionsCatalog | null>(null);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [billed, setBilled] = useState<"platform" | "own_key">("platform");
  const [scope, setScope] = useState<"read_only" | "draft_and_propose" | "project_sandbox">("draft_and_propose");
  const [runnerId, setRunnerId] = useState<"builtin" | "seed_coder" | "opencode" | "goose">("builtin");
  const [workspacePath, setWorkspacePath] = useState("");
  const [runners, setRunners] = useState<RunnerSpec[]>([]);
  const [companionEnabled, setCompanionEnabled] = useState(false);
  const [companionDevices, setCompanionDevices] = useState<CompanionDevice[]>([]);
  const [companionJobs, setCompanionJobs] = useState<CompanionJob[]>([]);
  const [pairCode, setPairCode] = useState<string | null>(null);
  const [pairNotice, setPairNotice] = useState<string | null>(null);
  const [downloadingCompanion, setDownloadingCompanion] = useState(false);
  const [deploymentMode, setDeploymentMode] = useState<"local" | "hosted" | "enterprise">("hosted");
  const [cloudDisclosureEnabled, setCloudDisclosureEnabled] = useState<boolean>(() => {
    try {
      const saved = localStorage.getItem("seed_cloud_disclosure_gate");
      if (saved === "1") return true;
      if (saved === "0") return false;
    } catch {
      // ignore
    }
    return false;
  });
  const [pendingCloudSend, setPendingCloudSend] = useState<{
    text: string;
    provider: string;
    model: string;
    billed: "platform" | "own_key";
    convCount: number;
    fileCount: number;
    promptChars: number;
    projectLabel: string;
  } | null>(null);

  // Specialist Skills (built-in + custom workspace skills)
  const [availableSkills, setAvailableSkills] = useState<SkillSpec[]>([]);
  const [activeSkillIds, setActiveSkillIds] = useState<string[]>([]);
  const [createSkillOpen, setCreateSkillOpen] = useState(false);
  const [newSkillName, setNewSkillName] = useState("");
  const [newSkillCategory, setNewSkillCategory] = useState("Custom");
  const [newSkillDesc, setNewSkillDesc] = useState("");
  const [newSkillInstructions, setNewSkillInstructions] = useState("");
  const [savingSkill, setSavingSkill] = useState(false);
  const [skillError, setSkillError] = useState<string | null>(null);

  // Background Autonomous Deep Work (persists across tab switches / refreshes)
  const [deepWorkMode, setDeepWorkMode] = useState(false);
  const [activeDeepJob, setActiveDeepJob] = useState<DeepWorkJobRecord | null>(null);

  // Slide-open Right Canvas (CLOSED by default)
  const [canvasOpen, setCanvasOpen] = useState(false);
  const [canvasTab, setCanvasTab] = useState<CanvasTab>("preview");
  const [canvasArtifact, setCanvasArtifact] = useState<ArtifactRecord | null>(null);
  const [canvasLiveHtml, setCanvasLiveHtml] = useState<string | null>(null);
  const [canvasLiveTitle, setCanvasLiveTitle] = useState<string>("Interactive preview");
  const [liveViewport, setLiveViewport] = useState<"desktop" | "mobile">("desktop");
  const [canvasEditDraft, setCanvasEditDraft] = useState("");
  const [canvasProposal, setCanvasProposal] = useState<ProposalRecord | null>(null);
  const [canvasSource, setCanvasSource] = useState<CanvasSourceView | null>(null);
  const [canvasNotice, setCanvasNotice] = useState<string | null>(null);
  const [canvasConflict, setCanvasConflict] = useState<string | null>(null);
  const [savingCanvas, setSavingCanvas] = useState(false);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const userScrolledUpRef = useRef(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Voice-to-Seed live mic recording & API transcription state
  const [recordingVoice, setRecordingVoice] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [transcribingVoice, setTranscribingVoice] = useState(false);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const mediaChunksRef = useRef<Blob[]>([]);
  const recordTimerRef = useRef<number | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await fetch("/api/v2/work/jobs?limit=3", { headers: authHeaders(), credentials: "same-origin" });
        if (!res.ok || !active) return;
        const data = await res.json();
        const jobs = (data.jobs || []) as DeepWorkJobRecord[];
        const running = jobs.find((j) => j.status === "queued" || j.status === "running");
        if (running && active) setActiveDeepJob(running);
      } catch {
        // non-blocking
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!activeDeepJob || (activeDeepJob.status !== "queued" && activeDeepJob.status !== "running")) return;
    const jobId = activeDeepJob.id;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const res = await fetch(`/api/v2/work/jobs/${encodeURIComponent(jobId)}`, {
          headers: authHeaders(),
          credentials: "same-origin",
        });
        if (!res.ok || cancelled) return;
        const data = await res.json();
        const job = data.job as DeepWorkJobRecord | undefined;
        if (!job || cancelled) return;
        setActiveDeepJob(job);
        if (job.status === "completed" || job.status === "failed" || job.status === "cancelled") {
          window.clearInterval(timer);
          if (job.session_id) {
            void loadSessionById(job.session_id);
          }
        }
      } catch {
        // retry next tick
      }
    }, 2200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [activeDeepJob?.id, activeDeepJob?.status]);

  useEffect(() => {
    return () => {
      if (recordTimerRef.current !== null) window.clearInterval(recordTimerRef.current);
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
        try {
          mediaRecorderRef.current.stop();
        } catch {
          // ignore
        }
      }
      mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const LIBRARY_PAGE_SIZE = 12;

  const loadProjects = useCallback(async () => {
    try {
      const data = await apiJson<{ projects?: ProjectSummary[] }>("/api/v2/projects/summary");
      const list = data.projects || [];
      setProjectsList(list);
      setActiveProjectState((prev) => {
        if (!prev) return null;
        const fresh = list.find((p) => p.project_id === prev.project_id);
        return fresh ? { ...prev, ...fresh } : prev;
      });
    } catch {
      // ignore if unauthenticated
    }
  }, []);

  const loadSourcesAndArtifacts = useCallback(
    async (searchQuery: string = "", page: number = 0, sortOrder: string = "newest", projId: string = "") => {
      const trimmed = searchQuery.trim();
      const safePage = Math.max(0, page);
      const offset = safePage * LIBRARY_PAGE_SIZE;
      if (trimmed || safePage > 0) setLibrarySearching(true);
      try {
        const sortParam = sortOrder && sortOrder !== "newest" ? `&sort=${encodeURIComponent(sortOrder)}` : "";
        const projParam = projId ? `&project_id=${encodeURIComponent(projId)}` : "";
        const convUrl = `/api/v2/conversations?limit=${LIBRARY_PAGE_SIZE}&offset=${offset}${sortParam}${projParam}${trimmed ? `&q=${encodeURIComponent(trimmed)}` : ""}`;
        const candUrl = `/api/v2/candidates?status=pending&limit=${LIBRARY_PAGE_SIZE}&offset=${offset}&sort=newest${trimmed ? `&q=${encodeURIComponent(trimmed)}` : ""}`;
      const [convRes, artRes, candRes] = await Promise.allSettled([
        apiJson<{
          conversations?: Array<{
            id?: string;
            conversation_id?: string;
            title?: string;
            platform?: string;
            source_provider?: string;
            preview?: string;
            snippet?: string;
            updated_at?: string;
            created_at?: string;
          }>;
          total?: number;
        }>(convUrl),
        apiJson<{ artifacts?: ArtifactRecord[] }>("/api/v2/artifacts"),
        apiJson<{
          candidates?: SuggestedSeedItem[];
          total?: number;
        }>(candUrl),
      ]);

      if (convRes.status === "fulfilled") {
        const convList = (convRes.value.conversations || [])
          .map((c) => ({
            conversation_id: c.conversation_id || c.id || "",
            title: c.title || "Untitled conversation",
            platform: c.platform || c.source_provider || "archive",
            preview: c.preview || c.snippet || "",
            updated_at: c.updated_at || c.created_at || "",
          }))
          .filter((c) => Boolean(c.conversation_id));
        setArchiveSources(convList);
        setTotalConversations(Number(convRes.value.total ?? convList.length));
      }

      if (artRes.status === "fulfilled") {
        const seenTitles = new Set<string>();
        const uniqueArts: ArtifactRecord[] = [];
        for (const a of artRes.value.artifacts || []) {
          const key = `${a.title || ""}::${a.kind || a.type || ""}`.toLowerCase();
          if (!seenTitles.has(key)) {
            seenTitles.add(key);
            uniqueArts.push(a);
          }
        }
        setRecentArtifacts(uniqueArts);
      }

      if (candRes.status === "fulfilled") {
        setSuggestedSeeds(candRes.value.candidates || []);
        setPendingSeedCount(Number(candRes.value.total ?? (candRes.value.candidates || []).length));
      }
    } catch {
      // ignore if unauthenticated
    } finally {
      setLibrarySearching(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadSourcesAndArtifacts(libraryQuery, libraryPage, librarySort, activeProject?.project_id || "");
    }, libraryQuery.trim() ? 240 : 0);
    return () => window.clearTimeout(timer);
  }, [libraryQuery, libraryPage, librarySort, activeProject?.project_id, loadSourcesAndArtifacts]);

  const enterProject = useCallback((proj: ProjectSummary | null) => {
    abortRef.current?.abort();
    setStreaming(false);
    setSessionId(null);
    setSessionTitle("");
    setTurns([]);
    setLibraryPage(0);
    setLibraryQuery("");
    setActiveProjectState(proj);
    setOpenPopover(null);
    if (proj) {
      setProjInstructionsDraft(proj.instructions || "");
      setBulkAssignQuery(proj.name || "");
    }
  }, []);

  const submitCreateIsolatedProject = async () => {
    if (!newProjName.trim() || projectBusy) return;
    setProjectBusy(true);
    try {
      const res = await apiJson<{ project: ProjectSummary; assigned: number }>("/api/v2/projects/isolated", {
        method: "POST",
        body: JSON.stringify({
          name: newProjName.trim(),
          description: newProjDesc.trim(),
          match_query: newProjMatchQuery.trim(),
        }),
      });
      await loadProjects();
      setProjectModal(null);
      setNewProjName("");
      setNewProjDesc("");
      setNewProjMatchQuery("");
      enterProject(res.project);
      setImportBanner({
        state: "done",
        title: `Entered isolated project "${res.project.name}"`,
        detail: res.assigned > 0 ? `Assigned ${res.assigned.toLocaleString()} matching source(s) to this project.` : "Assign conversations or docs from your archive anytime.",
      });
    } catch (err) {
      setImportBanner({
        state: "error",
        title: "Could not create project",
        detail: (err as Error).message || "Try again.",
      });
    } finally {
      setProjectBusy(false);
    }
  };

  const saveActiveProjectInstructions = async () => {
    if (!activeProject || projectBusy) return;
    setProjectBusy(true);
    try {
      await apiJson(`/api/v2/projects/${encodeURIComponent(activeProject.project_id)}/instructions`, {
        method: "PUT",
        body: JSON.stringify({ instructions: projInstructionsDraft }),
      });
      setActiveProjectState((prev) => (prev ? { ...prev, instructions: projInstructionsDraft } : prev));
      await loadProjects();
      setProjectModal(null);
      setImportBanner({
        state: "done",
        title: `Saved standing instructions for "${activeProject.name}"`,
        detail: "Every AI turn inside this project will follow these rules automatically.",
      });
    } catch (err) {
      setImportBanner({
        state: "error",
        title: "Could not save project instructions",
        detail: (err as Error).message || "Try again.",
      });
    } finally {
      setProjectBusy(false);
    }
  };

  const runBulkAssignToActiveProject = async (overrideQuery?: string) => {
    if (!activeProject || projectBusy) return;
    const q = (overrideQuery ?? bulkAssignQuery).trim();
    if (!q) return;
    setProjectBusy(true);
    try {
      const res = await apiJson<{ added: number; conversation_count: number }>(
        `/api/v2/projects/${encodeURIComponent(activeProject.project_id)}/conversations`,
        { method: "POST", body: JSON.stringify({ match_query: q }) }
      );
      setProjectModal(null);
      await loadProjects();
      await loadSourcesAndArtifacts(libraryQuery, 0, librarySort, activeProject.project_id);
      setImportBanner({
        state: "done",
        title: `Assigned ${res.added.toLocaleString()} source(s) matching "${q}"`,
        detail: `"${activeProject.name}" now has ${res.conversation_count.toLocaleString()} isolated source(s).`,
      });
    } catch (err) {
      setImportBanner({
        state: "error",
        title: "Could not assign sources",
        detail: (err as Error).message || "Try again.",
      });
    } finally {
      setProjectBusy(false);
    }
  };

  const assignSingleConvToProject = async (conv: AttachedConversation, targetProj: ProjectSummary) => {
    try {
      const res = await apiJson<{ added: number; conversation_count: number }>(
        `/api/v2/projects/${encodeURIComponent(targetProj.project_id)}/conversations`,
        { method: "POST", body: JSON.stringify({ conversation_ids: [conv.conversation_id] }) }
      );
      setAssigningConv(null);
      await loadProjects();
      setImportBanner({
        state: "done",
        title: `Added "${conv.title.slice(0, 60)}" to ${targetProj.name}`,
        detail: `${targetProj.name} now contains ${res.conversation_count.toLocaleString()} isolated source(s).`,
      });
    } catch (err) {
      setImportBanner({
        state: "error",
        title: "Could not add to project",
        detail: (err as Error).message || "Try again.",
      });
    }
  };

  const removeConvFromActiveProject = async (conv: AttachedConversation) => {
    if (!activeProject) return;
    try {
      await apiJson(
        `/api/v2/projects/${encodeURIComponent(activeProject.project_id)}/conversations/${encodeURIComponent(conv.conversation_id)}`,
        { method: "DELETE" }
      );
      await loadProjects();
      await loadSourcesAndArtifacts(libraryQuery, libraryPage, librarySort, activeProject.project_id);
    } catch {
      // ignore
    }
  };

  const cleanNoisyLibraryTitles = async () => {
    if (cleaningTitles) return;
    setCleaningTitles(true);
    try {
      const res = await apiJson<{ cleaned?: number; scanned?: number }>("/api/v2/conversations/clean-titles", {
        method: "POST",
      });
      const n = Number(res.cleaned || 0);
      setImportBanner({
        state: "done",
        title: n > 0 ? `Cleaned ${n.toLocaleString()} noisy conversation title${n === 1 ? "" : "s"}` : "All conversation titles already look clean",
        detail: "Library titles updated across your imported archive.",
      });
      await loadSourcesAndArtifacts(libraryQuery, libraryPage, librarySort);
      callbacks?.onSourcesImported?.();
    } catch (err) {
      setImportBanner({
        state: "error",
        title: "Could not clean titles",
        detail: (err as Error).message || "Try again in a moment.",
      });
    } finally {
      setCleaningTitles(false);
    }
  };

  const loadSessions = useCallback(async (projId?: string) => {
    try {
      const pid = projId !== undefined ? projId : (activeProject?.project_id || "");
      const qs = pid ? `&project_id=${encodeURIComponent(pid)}` : "";
      const data = await apiJson<{ sessions?: SessionSummary[] }>(`/api/v2/work/sessions?limit=50${qs}`);
      setSessions(data.sessions || []);
    } catch {
      // ignore
    }
  }, [activeProject?.project_id]);

  useEffect(() => {
    void loadSessions(activeProject?.project_id || "");
  }, [activeProject?.project_id, loadSessions]);

  const loadCompanionState = useCallback(async () => {
    try {
      const caps = await apiJson<{ companion?: boolean; local_companion?: boolean; mode?: string }>("/api/v2/capabilities");
      const modeVal = (caps.mode || "hosted").toLowerCase();
      const normMode: "local" | "hosted" | "enterprise" =
        modeVal === "local" ? "local" : modeVal === "enterprise" ? "enterprise" : "hosted";
      setDeploymentMode(normMode);
      try {
        if (normMode === "local" && localStorage.getItem("seed_cloud_disclosure_gate") === null) {
          setCloudDisclosureEnabled(true);
        }
      } catch {
        if (normMode === "local") setCloudDisclosureEnabled(true);
      }
      const enabled = Boolean(caps.companion || caps.local_companion);
      setCompanionEnabled(enabled);
      if (enabled) {
        const [devResp, jobsResp] = await Promise.all([
          apiJson<{ devices?: CompanionDevice[] }>("/api/v2/companion/devices"),
          apiJson<{ jobs?: CompanionJob[] }>("/api/v2/companion/jobs"),
        ]);
        setCompanionDevices(devResp.devices || []);
        setCompanionJobs(jobsResp.jobs || []);
      }
    } catch {
      // ignore
    }
  }, []);

  const loadSkills = useCallback(async () => {
    try {
      const data = await apiJson<{ skills?: SkillSpec[] }>("/api/v2/skills");
      setAvailableSkills(data.skills || []);
    } catch {
      // ignore if unauthenticated
    }
  }, []);

  const refreshModelOptions = useCallback(async (applyDefaults: boolean = false) => {
    try {
      const opts = await apiJson<ModelOptionsCatalog>("/api/v2/work/model-options");
      setModelOptions(opts);
      if (applyDefaults) {
        let savedModel = "";
        let savedProvider = "";
        let savedBilled = "";
        try {
          savedModel = (window.localStorage.getItem("seed_ws_selected_model") || "").trim();
          savedProvider = (window.localStorage.getItem("seed_ws_selected_provider") || "").trim();
          savedBilled = (window.localStorage.getItem("seed_ws_selected_billed") || "").trim();
        } catch {
          // ignore
        }
        const curatedIds = new Set((opts.platform_ai?.curated_models || []).map((m) => m.id));
        if (
          savedBilled === "platform" &&
          opts.platform_ai?.available &&
          savedProvider &&
          savedModel &&
          (savedModel === "auto" || curatedIds.size === 0 || curatedIds.has(savedModel) || savedProvider !== "openrouter")
        ) {
          setBilled("platform");
          setProvider(savedProvider);
          setModel(savedModel);
        } else if (savedBilled === "own_key" && opts.own_key?.any_connected && savedProvider && savedModel) {
          const matchOwn = opts.own_key.providers.find((p) => p.connected && p.provider === savedProvider);
          if (matchOwn) {
            setBilled("own_key");
            setProvider(savedProvider);
            setModel(savedModel);
          } else if (opts.platform_ai?.available && opts.platform_ai?.default_provider) {
            setBilled("platform");
            setProvider(opts.platform_ai.default_provider);
            setModel(opts.platform_ai.default_model || MODEL_PRESETS[opts.platform_ai.default_provider]?.defaultModel || "");
          }
        } else if (opts.platform_ai?.available && opts.platform_ai?.default_provider) {
          setBilled("platform");
          setProvider(opts.platform_ai.default_provider);
          setModel(opts.platform_ai.default_model || MODEL_PRESETS[opts.platform_ai.default_provider]?.defaultModel || "");
        } else if (opts.own_key?.any_connected) {
          const firstConnected = opts.own_key.providers.find((p) => p.connected);
          if (firstConnected) {
            setBilled("own_key");
            setProvider(firstConnected.provider);
            setModel(firstConnected.models[0] || MODEL_PRESETS[firstConnected.provider]?.defaultModel || "");
          }
        } else {
          setBilled("own_key");
          setProvider("");
          setModel("");
        }
      }
    } catch {
      // ignore transient fetch errors
    }
  }, []);

  useEffect(() => {
    void loadSourcesAndArtifacts();
    void loadProjects();
    void loadSkills();
    void loadSessions();
    void loadCompanionState();
    apiJson<{ runners?: RunnerSpec[] }>("/api/v2/runners")
      .then((d) => setRunners(d.runners || []))
      .catch(() => {});
    void refreshModelOptions(true);
    const genericNames = new Set(["seed user", "local owner", "owner", "admin", "user"]);
    const pickDisplayName = (raw?: string | null): string => {
      const cleaned = (raw || "").trim();
      if (!cleaned || genericNames.has(cleaned.toLowerCase())) return "";
      return cleaned.split(/\s+/)[0];
    };
    Promise.allSettled([
      apiJson<{ session?: { authenticated?: boolean; mode?: string; name?: string | null; email?: string | null } }>("/api/v2/session"),
      apiJson<{ user_name?: string }>("/api/v2/settings"),
    ]).then(([sessRes, settingsRes]) => {
      let resolved = "";
      if (sessRes.status === "fulfilled") {
        const s = sessRes.value?.session;
        resolved = pickDisplayName(s?.name);
        if (!resolved && s?.authenticated && s?.mode !== "local" && s?.email) {
          resolved = pickDisplayName(s.email.split("@")[0]);
        }
      }
      if (!resolved && settingsRes.status === "fulfilled") {
        resolved = pickDisplayName(settingsRes.value?.user_name);
      }
      if (resolved) setUserName(resolved);
    });
  }, [loadSourcesAndArtifacts, loadSessions, loadCompanionState]);

  // SSE live events subscription
  useEffect(() => {
    let es: EventSource | null = null;
    try {
      es = new EventSource("/api/v2/events");
      es.addEventListener("connected", () => setSseConnected(true));
      es.addEventListener("proposal.resolved", () => {
        setCanvasConflict(null);
        void loadSourcesAndArtifacts();
      });
      es.addEventListener("companion.job_running", () => {
        void loadCompanionState();
      });
      es.addEventListener("companion.job_progress", () => {
        void loadCompanionState();
      });
      es.addEventListener("companion.permission_requested", () => {
        void loadCompanionState();
      });
      es.addEventListener("companion.permission_decided", () => {
        void loadCompanionState();
      });
      es.addEventListener("companion.job_completed", () => {
        void loadCompanionState();
      });
      es.addEventListener("companion.job_failed", () => {
        void loadCompanionState();
      });
      es.addEventListener("companion.job_cancelled", () => {
        void loadCompanionState();
      });
      es.onerror = () => setSseConnected(false);
    } catch {
      setSseConnected(false);
    }
    return () => {
      es?.close();
    };
  }, [loadCompanionState, loadSourcesAndArtifacts]);

  // Close popovers on outside click
  useEffect(() => {
    const onDocClick = (evt: MouseEvent) => {
      if (!openPopover) return;
      const target = evt.target as HTMLElement | null;
      if (target && !target.closest(".aw-popover") && !target.closest("[data-aw-pop-trigger]")) {
        setOpenPopover(null);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [openPopover]);

  // Safety-net polling while a local companion job is active or pairing code is awaiting claim
  useEffect(() => {
    if (!companionEnabled) return;
    const hasActiveJob = companionJobs.some((j) => {
      const st = j.state || j.status;
      return st === "queued" || st === "running" || st === "needs_input";
    });
    if (!hasActiveJob && !pairCode) return;
    const timer = window.setInterval(() => {
      void loadCompanionState();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [companionEnabled, companionJobs, pairCode, loadCompanionState]);

  // Clear pending pairing code automatically once a device connects
  useEffect(() => {
    if (pairCode && companionDevices.length > 0) {
      setPairCode(null);
      setPairNotice(`Connected to ${companionDevices[0].name}.`);
    }
  }, [pairCode, companionDevices]);

  // Mirror completed/failed/running companion job state directly into its conversation turn
  useEffect(() => {
    if (!companionJobs.length) return;
    const byId = new Map(companionJobs.map((j) => [j.id, j]));
    setTurns((prev) => {
      let changed = false;
      const next = prev.map((t) => {
        if (!t.companionJobId) return t;
        const job = byId.get(t.companionJobId);
        if (!job) return t;
        const st = job.state || job.status;
        if (st === "completed" && job.draft_text) {
          const files = job.changed_files || [];
          const cmds = job.command_results || [];
          const sections: string[] = [job.draft_text.trim()];
          if (files.length > 0) {
            sections.push(`**Changed files (${files.length}):** ` + files.map((f) => `\`${f}\``).join(", "));
          }
          if (cmds.length > 0) {
            const cmdLines = cmds.map((c) => `- \`${c.command}\` → exit ${c.exit_code}`).join("\n");
            sections.push(`**Commands run:**\n${cmdLines}`);
          }
          if (job.diff_text && job.diff_text.trim()) {
            const clipped = job.diff_text.length > 8000 ? `${job.diff_text.slice(0, 8000)}\n... [diff truncated]` : job.diff_text;
            sections.push("```diff\n" + clipped + "\n```");
          }
          const rendered = sections.join("\n\n");
          if (t.content !== rendered || t.streaming) {
            changed = true;
            return {
              ...t,
              content: rendered,
              streaming: false,
              error: undefined,
              steps: (job.recent_steps || []).map((s, idx) => ({
                id: `cj-${job.id}-${idx}`,
                label: s.step || s.tool || "Step",
                status: "done" as const,
              })),
            };
          }
        } else if (st === "failed" || st === "cancelled" || st === "expired") {
          const msg = st === "cancelled"
            ? "Local companion job was cancelled."
            : job.error || `Local companion job ended (${st}).`;
          if (t.error !== msg || t.streaming) {
            changed = true;
            return { ...t, streaming: false, error: msg };
          }
        } else if (st === "running" || st === "needs_input") {
          const liveSteps = (job.recent_steps || []).map((s, idx) => ({
            id: `cj-${job.id}-${idx}`,
            label: s.step || s.tool || "Working",
            status: "done" as const,
          }));
          if (st === "needs_input" && job.pending_permission) {
            liveSteps.push({
              id: `cj-${job.id}-perm`,
              label: `Waiting for your approval: ${job.pending_permission.tool}`,
              status: "done" as const,
            });
          }
          if (liveSteps.length !== (t.steps?.length || 0)) {
            changed = true;
            return { ...t, steps: liveSteps };
          }
        }
        return t;
      });
      return changed ? next : prev;
    });
  }, [companionJobs]);

  // Smart auto-scroll: follow new output only when the user is already near the bottom; never fight manual scrolling
  const handleThreadScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const away = distFromBottom > 110;
    userScrolledUpRef.current = away;
    setIsScrolledUp((prev) => (prev === away ? prev : away));
  }, []);

  const jumpToBottom = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    userScrolledUpRef.current = false;
    setIsScrolledUp(false);
    el.scrollTop = el.scrollHeight;
  }, []);

  useEffect(() => {
    if (turns.length > 0 && scrollRef.current && !userScrolledUpRef.current) {
      const el = scrollRef.current;
      window.requestAnimationFrame(() => {
        if (!userScrolledUpRef.current && scrollRef.current === el) {
          el.scrollTop = el.scrollHeight;
        }
      });
    }
  }, [turns, companionJobs]);

  const openLivePreview = useCallback((htmlCode: string, title: string = "Interactive preview") => {
    setCanvasNotice(null);
    setCanvasConflict(null);
    setCanvasLiveHtml(htmlCode);
    setCanvasLiveTitle(title);
    setCanvasTab("live");
    setCanvasOpen(true);
  }, []);

  const downloadHtmlSnippet = (htmlCode: string, title: string) => {
    const slug = (title || "seedreflections-preview").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "preview";
    const blob = new Blob([htmlCode], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slug}.html`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 10000);
  };

  const toggleSkillId = (id: string) => {
    setActiveSkillIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id].slice(0, 6)));
  };

  const submitNewCustomSkill = async () => {
    if (!newSkillName.trim() || newSkillInstructions.trim().length < 10) {
      setSkillError("Provide a skill name and at least 10 characters of instructions.");
      return;
    }
    setSavingSkill(true);
    setSkillError(null);
    try {
      const resp = await apiJson<{ skill: SkillSpec }>("/api/v2/skills", {
        method: "POST",
        body: JSON.stringify({
          name: newSkillName.trim(),
          category: newSkillCategory.trim() || "Custom",
          description: newSkillDesc.trim(),
          instructions: newSkillInstructions.trim(),
        }),
      });
      await loadSkills();
      if (resp.skill?.id) {
        setActiveSkillIds((prev) => (prev.includes(resp.skill.id) ? prev : [...prev, resp.skill.id].slice(0, 6)));
      }
      setNewSkillName("");
      setNewSkillDesc("");
      setNewSkillInstructions("");
      setCreateSkillOpen(false);
    } catch (err) {
      setSkillError((err as Error).message || "Could not save skill.");
    } finally {
      setSavingSkill(false);
    }
  };

  const removeCustomSkill = async (skillId: string) => {
    try {
      await apiJson(`/api/v2/skills/${encodeURIComponent(skillId)}`, { method: "DELETE" });
      setActiveSkillIds((prev) => prev.filter((x) => x !== skillId));
      await loadSkills();
    } catch {
      // ignore
    }
  };

  const openArtifactInCanvas = useCallback(async (artOrId: ArtifactRecord | string, tab: CanvasTab = "preview") => {
    setCanvasNotice(null);
    setCanvasConflict(null);
    if (typeof artOrId === "string") {
      try {
        const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(artOrId)}`);
        const art = resp.artifact;
        const body = art.content_md || art.content || "";
        const detectedHtml = extractHtmlPreview(body);
        setCanvasArtifact(art);
        setCanvasEditDraft(body);
        setCanvasLiveHtml(detectedHtml);
        setCanvasLiveTitle(art.title || "Interactive preview");
        setCanvasTab(tab === "preview" && detectedHtml ? "live" : tab);
        setCanvasOpen(true);
      } catch (err) {
        setCanvasNotice((err as Error).message);
      }
      return;
    }
    const body = artOrId.content_md || artOrId.content || "";
    const detectedHtml = extractHtmlPreview(body);
    setCanvasArtifact(artOrId);
    setCanvasEditDraft(body);
    setCanvasLiveHtml(detectedHtml);
    setCanvasLiveTitle(artOrId.title || "Interactive preview");
    setCanvasTab(tab === "preview" && detectedHtml ? "live" : tab);
    setCanvasOpen(true);
  }, []);

  const openProposalInCanvas = useCallback(async (prop: ProposalRecord) => {
    setCanvasProposal(prop);
    setCanvasNotice(null);
    setCanvasConflict(null);
    setCanvasTab("diff");
    setCanvasOpen(true);
    if (prop.artifact_id) {
      try {
        const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(prop.artifact_id)}`);
        setCanvasArtifact(resp.artifact);
        setCanvasEditDraft(resp.artifact.content_md || resp.artifact.content || "");
      } catch {
        // ignore
      }
    }
  }, []);

  const sourceRequest = useRef(0);
  const [sourceTarget, setSourceTarget] = useState<number | null>(null);
  const targetMessage = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (canvasOpen && canvasTab === "source" && !canvasSource?.loading && sourceTarget !== null) {
      targetMessage.current?.scrollIntoView({block: "start", behavior: "instant"});
    }
  }, [canvasSource, canvasOpen, canvasTab, sourceTarget]);

  const openSourceInCanvas = useCallback(async (src: CitedSource) => {
    const request = ++sourceRequest.current;
    setSourceTarget(src.messages?.[0] ?? null);
    setCanvasNotice(null);
    setCanvasTab("source");
    setCanvasOpen(true);
    setCanvasSource({
      conversation_id: src.conversation_id,
      title: src.title,
      citedOrdinals: src.messages || [],
      messages: [],
      loading: true,
    });
    try {
      const data = await apiJson<{
        conversation?: { title?: string; attachment_coverage?: WorkPackageCoverage };
        title?: string;
        messages?: SourceMessage[];
        attachments?: WorkPackageAttachment[];
        attachment_coverage?: WorkPackageCoverage;
      }>(`/api/v2/conversations/${encodeURIComponent(src.conversation_id)}`);
      if (sourceRequest.current !== request) return;
      setCanvasSource({
        conversation_id: src.conversation_id,
        title: data.conversation?.title || data.title || src.title,
        citedOrdinals: src.messages || [],
        messages: data.messages || [],
        attachments: data.attachments || [],
        attachment_coverage: data.attachment_coverage || data.conversation?.attachment_coverage || null,
        loading: false,
      });
    } catch {
      if (sourceRequest.current !== request) return;
      setCanvasSource({
        conversation_id: src.conversation_id,
        title: src.title,
        citedOrdinals: src.messages || [],
        messages: [],
        attachments: [],
        attachment_coverage: null,
        loading: false,
      });
    }
  }, []);

  const downloadWorkspaceAttachment = useCallback(async (conversationId: string, att: WorkPackageAttachment) => {
    try {
      const token = localStorage.getItem("seedreflections_access_token") || "";
      const headers: Record<string, string> = {};
      if (token) headers["Authorization"] = `Bearer ${token}`;
      const resp = await fetch(
        `/api/v2/conversations/${encodeURIComponent(conversationId)}/attachments/${encodeURIComponent(att.id)}/download`,
        { credentials: "same-origin", headers },
      );
      if (!resp.ok) throw new Error("Attachment download unavailable");
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = att.filename || "attachment.bin";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) {
      setCanvasNotice((err as Error).message || "Could not download attachment.");
    }
  }, []);

  const loadSessionById = useCallback(async (sid: string) => {
    try {
      const data = await apiJson<{
        session: SessionSummary;
        turns: Array<{
          id: string;
          role: "user" | "assistant";
          content: string;
          tool_trace?: ToolTraceItem[];
          cited_sources?: CitedSource[];
          usage?: ThreadTurn["usage"];
        }>;
        proposals?: ProposalRecord[];
      }>(`/api/v2/work/sessions/${encodeURIComponent(sid)}`);
      setSessionId(sid);
      setSessionTitle(data.session?.title || "");
      const restored: ThreadTurn[] = (data.turns || []).map((t, idx) => ({
        id: t.id || `t-${idx}`,
        role: t.role,
        content: t.content,
        tools: t.tool_trace || [],
        sources: t.cited_sources || [],
        usage: t.usage,
      }));
      if (restored.length && (data.proposals || []).length) {
        restored[restored.length - 1].proposals = data.proposals;
      }
      setTurns(restored);
      setOpenPopover(null);
    } catch {
      // ignore
    }
  }, []);

  const togglePinSession = async (sess: SessionSummary) => {
    try {
      await apiJson(`/api/v2/work/sessions/${encodeURIComponent(sess.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ pinned: !sess.pinned }),
      });
      await loadSessions();
    } catch {
      // ignore
    }
  };

  const commitRenameSession = async (sid: string) => {
    const cleaned = renameDraft.trim();
    setRenamingSessionId(null);
    if (!cleaned) return;
    try {
      await apiJson(`/api/v2/work/sessions/${encodeURIComponent(sid)}`, {
        method: "PATCH",
        body: JSON.stringify({ title: cleaned }),
      });
      if (sid === sessionId) setSessionTitle(cleaned);
      await loadSessions();
    } catch {
      // ignore
    }
  };

  const deleteSessionById = async (sid: string) => {
    try {
      await apiJson(`/api/v2/work/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" });
      if (sid === sessionId) {
        setSessionId(null);
        setSessionTitle("");
        setTurns([]);
      }
      await loadSessions();
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    const mobile = window.matchMedia("(max-width: 900px)");
    const onChange = () => {
      if (mobile.matches) setChatsRailOpen(false);
      else {
        try { setChatsRailOpen(window.localStorage.getItem("seed_ws_chats_rail") === "1"); }
        catch { setChatsRailOpen(false); }
      }
    };
    mobile.addEventListener("change", onChange);
    return () => mobile.removeEventListener("change", onChange);
  }, []);
  useEffect(() => {
    if (window.innerWidth <= 900) return;
    try {
      window.localStorage.setItem("seed_ws_chats_rail", chatsRailOpen ? "1" : "0");
    } catch {
      // ignore
    }
  }, [chatsRailOpen]);

  useEffect(() => {
    if (!provider || !model) return;
    try {
      window.localStorage.setItem("seed_ws_selected_provider", provider);
      window.localStorage.setItem("seed_ws_selected_model", model);
      window.localStorage.setItem("seed_ws_selected_billed", billed);
    } catch {
      // ignore
    }
  }, [provider, model, billed]);

  const deriveResponseTitle = (content: string, fallback: string): string => {
    const headingMatch = content.match(/^\s*#{1,3}\s+(.+)$/m);
    if (headingMatch && headingMatch[1]) {
      const cleaned = headingMatch[1].replace(/[*_`#]/g, "").trim();
      if (cleaned.length >= 3) return cleaned.slice(0, 96);
    }
    const base = (fallback || "SeedReflections Response").trim();
    return base.slice(0, 96) || "SeedReflections Response";
  };

  const slugifyFilename = (raw: string): string =>
    raw
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 64) || "seedreflections-response";

  const copyTurnMarkdown = async (turnId: string, content: string) => {
    const text = content || "";
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(text);
      } else {
        throw new Error("Clipboard API unavailable");
      }
    } catch {
      try {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      } catch {
        return;
      }
    }
    setCopiedTurnId(turnId);
    window.setTimeout(() => {
      setCopiedTurnId((curr) => (curr === turnId ? null : curr));
    }, 1800);
  };

  const downloadMarkdownText = (content: string, titleHint: string) => {
    const blob = new Blob([content || ""], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${slugifyFilename(titleHint)}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const downloadFullThreadMarkdown = () => {
    if (!turns.length) return;
    const title = sessionTitle || "SeedReflections Workspace Thread";
    const lines: string[] = [
      `# ${title}`,
      "",
      `- **Exported:** ${new Date().toISOString()}`,
      `- **Turns:** ${turns.length}`,
      "",
      "---",
      "",
    ];
    for (const t of turns) {
      const speaker = t.role === "user" ? "You" : `SeedReflections${t.usage?.model ? ` (${formatAttributionModel(t.usage.model)})` : ""}`;
      lines.push(`## ${speaker}`, "", t.content || "", "", "---", "");
    }
    downloadMarkdownText(lines.join("\n"), title);
  };

  const saveTurnAsArtifact = async (turn: ThreadTurn) => {
    const content = (turn.content || "").trim();
    if (!content || savingArtifactTurnId) return;
    setSavingArtifactTurnId(turn.id);
    try {
      const title = deriveResponseTitle(content, sessionTitle || "Workspace Output");
      const resp = await apiJson<{ artifact?: ArtifactRecord }>("/api/v2/artifacts", {
        method: "POST",
        body: JSON.stringify({
          title,
          kind: "document",
          content_md: content,
          project_id: activeProject?.project_id || undefined,
          conversation_ids: (turn.sources || []).map((s) => s.conversation_id).filter(Boolean),
        }),
      });
      if (resp.artifact) {
        await loadSourcesAndArtifacts();
        callbacks?.onArtifactSaved?.();
        await openArtifactInCanvas(resp.artifact, "preview");
      }
    } catch (err) {
      setCanvasNotice((err as Error).message || "Could not save response as artifact.");
    } finally {
      setSavingArtifactTurnId(null);
    }
  };

  const loadSrt1State = useCallback(async (sid?: string | null, pid?: string | null) => {
    try {
      const params = new URLSearchParams();
      const effSid = sid !== undefined ? sid : sessionId;
      const effPid = pid !== undefined ? pid : (activeProject?.project_id || null);
      if (effPid) params.set("project_id", effPid);
      if (effSid) params.set("session_id", effSid);
      const data = await apiJson<{
        stream_id: string;
        state: Record<string, unknown>;
        metrics: Record<string, unknown>;
        pending_clarifications?: Array<{ clarification_id: string; reason?: string; delta?: Record<string, unknown> }>;
        summary?: typeof srt1Summary;
      }>(`/api/v2/srt1/state?${params.toString()}`);
      if (data.summary) setSrt1Summary(data.summary);
      setSrt1Detail({
        stream_id: data.stream_id,
        state: data.state || {},
        metrics: data.metrics || {},
        pending_clarifications: data.pending_clarifications || [],
      });
    } catch {
      // ignore if SRT1 endpoint unavailable
    }
  }, [sessionId, activeProject?.project_id]);

  useEffect(() => {
    void loadSrt1State();
  }, [loadSrt1State]);

  const handleSrt1Checkpoint = async () => {
    setSrt1Busy(true);
    setSrt1Notice(null);
    try {
      const res = await apiJson<{ snapshot_id: string; state_version: number }>("/api/v2/srt1/checkpoint", {
        method: "POST",
        body: JSON.stringify({
          reason: "manual_workspace_checkpoint",
          project_id: activeProject?.project_id || undefined,
          session_id: sessionId || undefined,
        }),
      });
      setSrt1Notice(`Saved recoverable SRT1 checkpoint (v${res.state_version}).`);
      await loadSrt1State();
    } catch (err) {
      setSrt1Notice((err as Error).message || "Checkpoint failed.");
    } finally {
      setSrt1Busy(false);
    }
  };

  const handleSrt1ReclaimSeed = async (itemId: string, label: string) => {
    setSrt1Busy(true);
    setSrt1Notice(null);
    try {
      await apiJson("/api/v2/srt1/reclaim", {
        method: "POST",
        body: JSON.stringify({
          target: itemId,
          project_id: activeProject?.project_id || undefined,
          session_id: sessionId || undefined,
        }),
      });
      setSrt1ModalOpen(false);
      setPrompt((prev) => (prev.trim() ? `${prev}\n\nReclaimed SRT1 seed: ${label}` : `Continue from reclaimed SRT1 seed: ${label}`));
      await loadSrt1State();
    } catch (err) {
      setSrt1Notice((err as Error).message || "Could not reclaim item.");
    } finally {
      setSrt1Busy(false);
    }
  };

  const handleSrt1Clarification = async (clarificationId: string, accept: boolean) => {
    setSrt1Busy(true);
    setSrt1Notice(null);
    try {
      await apiJson(`/api/v2/srt1/clarifications/${encodeURIComponent(clarificationId)}`, {
        method: "POST",
        body: JSON.stringify({ accept }),
      });
      setSrt1Notice(accept ? "Accepted and committed to Living Continuity State." : "Dismissed pending change.");
      await loadSrt1State();
    } catch (err) {
      setSrt1Notice((err as Error).message || "Could not resolve clarification.");
    } finally {
      setSrt1Busy(false);
    }
  };

  const startNewSession = useCallback(() => {
    abortRef.current?.abort();
    setStreaming(false);
    setSessionId(null);
    setSessionTitle("");
    setTurns([]);
    setCanvasOpen(false);
    setCanvasArtifact(null);
    setCanvasProposal(null);
    setCanvasSource(null);
    setOpenPopover(null);
  }, []);

  useEffect(() => {
    onRegisterBridge?.({
      setFocusSeed: (seed) => setFocusSeed(seed),
      attachConversation: (conv) => {
        setAttachedConvs((prev) =>
          prev.some((c) => c.conversation_id === conv.conversation_id) ? prev : [...prev, conv]
        );
      },
      openArtifact: (id) => {
        void openArtifactInCanvas(id, "preview");
      },
      clearSession: () => startNewSession(),
      reloadSources: () => {
        void loadProjects();
        void loadSourcesAndArtifacts(libraryQuery, libraryPage, librarySort, activeProject?.project_id || "");
      },
      searchLibrary: (q: string) => {
        startNewSession();
        setRecentFilter("all");
        setLibraryPage(0);
        setLibraryQuery(q);
      },
      setActiveProject: (proj) => {
        void loadProjects();
        enterProject(proj ? { ...proj } : null);
      },
    });
  }, [onRegisterBridge, openArtifactInCanvas, startNewSession, loadSourcesAndArtifacts, loadProjects, enterProject, libraryQuery, libraryPage, librarySort, activeProject?.project_id]);

  const handleFilesSelected = async (files: FileList | File[]) => {
    const arr = Array.from(files);
    if (!arr.length) return;
    if (uploadingFile) {
      setImportBanner({state:"error", title:"Upload already in progress", detail:"Wait for the current selection to finish, then add these files."});
      return;
    }
    setUploadingFile(true);
    setFileReceipts(arr.map(file => ({name: file.name, status: "Queued"})));
    try {
      for (const [index, file] of arr.entries()) {
        const receipt = (status: string) => setFileReceipts(previous =>
          previous.map((item, i) => i === index ? { ...item, status } : item));
        receipt("Uploading");
        try {
          const lowerName = file.name.toLowerCase();
          const isLargeDocument =
            /\.(pdf|docx|xlsx|xlsm|md|txt|html?|rtf)$/i.test(lowerName) && file.size > 5 * 1024 * 1024;
          const isArchiveExport =
            /^conversations(?:-\d+)?\.json$/i.test(lowerName) || lowerName.endsWith(".zip") ||
            lowerName === "chat.json" ||
            lowerName.endsWith(".jsonl") ||
            isLargeDocument ||
            ((lowerName.endsWith(".json") || lowerName.endsWith(".zip")) && file.size > 5 * 1024 * 1024);
          if (isArchiveExport) {
            const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
            setImportBanner({
              state: "working",
              title: `Uploading ${file.name} (${sizeMb} MB)…`,
              detail: "Streaming into your searchable Library without interrupting your Workspace.",
            });
            const accepted = await uploadArchive(file, label => setImportBanner({
              state: "working", title: label + " - " + file.name,
              detail: "If interrupted, select this same file again to resume.",
            }));
            if (!accepted.job_id) {
              throw new Error("Archive import job could not be created.");
            }
            setImportBanner({
              state: "working",
              title: `Indexing ${file.name} (${sizeMb} MB)…`,
              detail: "Extracting conversations and surfacing suggested seeds directly below.",
            });
            receipt("Processing");
            let finalJob: {
              status?: string;
              stage?: string;
              progress?: number;
              error?: string;
              result?: {
                conversations?: Array<{ id?: string; title?: string; platform?: string }> | number;
                items?: Array<{ id?: string; title?: string; platform?: string }>;
                messages?: number;
                message_count?: number;
                coverage?: { status?: string; summary?: string; files_missing?: number; unassigned_files_count?: number };
                duplicate?: boolean;
              };
            } | null = null;
            for (let attempt = 0; attempt < 600; attempt += 1) {
              const job = await apiJson<{
                status?: string;
                stage?: string;
                progress?: number;
                error?: string;
                result?: {
                  conversations?: Array<{ id?: string; title?: string; platform?: string }> | number;
                  items?: Array<{ id?: string; title?: string; platform?: string }>;
                  messages?: number;
                  message_count?: number;
                  duplicate?: boolean;
                };
              }>(`/api/v2/imports/jobs/${encodeURIComponent(accepted.job_id)}`);
              if (job.status === "complete") {
                finalJob = job;
                break;
              }
              if (job.status === "failed") {
                throw new Error(job.error || "Archive import failed.");
              }
              const pctLabel = typeof job.progress === "number" ? ` · ${job.progress}%` : "";
              const stageLabel = job.stage ? ` (${job.stage}${pctLabel})` : pctLabel;
              setImportBanner({
                state: "working",
                title: `Indexing ${file.name} (${sizeMb} MB)${stageLabel}…`,
                detail: "Extracting full text and indexing into your Library so the Workspace can search every page.",
              });
              await new Promise((r) => window.setTimeout(r, 800));
            }
            await loadSourcesAndArtifacts(libraryQuery);
            callbacks?.onSourcesImported?.();
            if (!finalJob) {
              receipt("Processing in background");
              setImportBanner({
                state: "done",
                title: `${file.name} is indexing in the background`,
                detail: "Check Library → Sources or refresh below in a moment.",
              });
              continue;
            }
            const res = finalJob.result;
            const coverage = res?.coverage;
            const partial = coverage?.status === "partial" || !!coverage?.files_missing || !!coverage?.unassigned_files_count;
            receipt(partial ? "Partial - " + (coverage?.summary || "Check Library")
              : res?.duplicate ? "Already imported" : "Processed");
            const convItems = Array.isArray(res?.items)
              ? res.items
              : Array.isArray(res?.conversations)
                ? res.conversations
                : [];
            if (isLargeDocument && convItems.length === 1 && convItems[0]?.id) {
              const c = convItems[0];
              setAttachedConvs((prev) =>
                prev.some((x) => x.conversation_id === c.id)
                  ? prev
                  : [...prev, { conversation_id: String(c.id), title: String(c.title || file.name), platform: String(c.platform || "document_upload") }]
              );
            }
            const convCount = Array.isArray(res?.conversations)
              ? res.conversations.length
              : Number(res?.conversations || convItems.length || 0);
            const msgCount = Number(res?.messages ?? res?.message_count ?? 0);
            const statsParts: string[] = [];
            if (convCount > 0) statsParts.push(`${convCount.toLocaleString()} conversation${convCount === 1 ? "" : "s"}`);
            if (msgCount > 0) statsParts.push(`${msgCount.toLocaleString()} sections/messages`);
            const statsText = statsParts.length ? statsParts.join(" · ") : "Indexed";
            const dupNote = res?.duplicate ? " (already in Library — no duplicate created)" : "";
            setImportBanner({
              state: "done",
              title: `${partial ? "Partial import" : "Processed"}: ${file.name} — ${statsText}${dupNote}`,
              detail: partial ? coverage?.summary || "Check missing files in Library." : isLargeDocument
                ? "Attached to this Workspace and indexed in your Library — ask anything across all pages."
                : "Search or pick any conversation or suggested seed below to open it or add it straight to your Workspace.",
            });
            continue;
          }
          const fd = new FormData();
          fd.append("file", file);
          fd.append("billed", billed);
          if (provider === "openai" || provider === "gemini") {
            fd.append("provider", provider);
          }
          const extracted = await apiJson<AttachedFile>("/api/v2/work/extract-attachment", {
            method: "POST",
            body: fd,
          });
          setAttachedFiles((prev) => [...prev, extracted]);
          if (extracted.conversation_id) {
            void loadSourcesAndArtifacts(libraryQuery, libraryPage);
            callbacks?.onSourcesImported?.();
          }
          receipt("Attached");
        } catch (err) {
          const reason = (err as Error).message || "Upload failed";
          receipt("Failed - " + reason);
          if (/authentication required|unauthorized|401/i.test(reason)) {
            setFileReceipts(prev => prev.map((item, i) => i > index ? {...item, status: "Paused - sign in and reselect"} : item));
            throw err;
          }
          setImportBanner({state:"error", title:"Could not process " + file.name, detail: reason});
        }
      }
      textareaRef.current?.focus();
    } catch (err) {
      const msg = (err as Error).message || "Unknown error";
      const isAuthErr = /authentication required|unauthorized|401/i.test(msg);
      if (isAuthErr) {
        try {
          localStorage.removeItem("seedreflections_access_token");
          localStorage.removeItem("seedreflections_refresh_token");
        } catch {}
      }
      const errorDetail = isAuthErr
        ? "Your session expired. Sign in again at /auth.html?mode=login&next=/consumer to upload files."
        : msg;
      if (turns.length === 0) {
        setImportBanner({
          state: "error",
          title: "Could not import or attach file",
          detail: errorDetail,
        });
      } else {
        setTurns((prev) => [
          ...prev,
          {
            id: `err-${Date.now()}`,
            role: "assistant",
            content: "",
            error: `Could not attach file: ${errorDetail}`,
          },
        ]);
      }
    } finally {
      setUploadingFile(false);
    }
  };

  const encodeAudioBlobToPcmWav = async (blob: Blob): Promise<Blob | null> => {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx || typeof OfflineAudioContext === "undefined") return null;
    const ctx = new AudioCtx();
    try {
      const arrayBuf = await blob.arrayBuffer();
      const decoded = await ctx.decodeAudioData(arrayBuf.slice(0));
      const targetRate = 16000;
      const frameCount = Math.max(1, Math.ceil(decoded.duration * targetRate));
      const offline = new OfflineAudioContext(1, frameCount, targetRate);
      const src = offline.createBufferSource();
      src.buffer = decoded;
      src.connect(offline.destination);
      src.start(0);
      const rendered = await offline.startRendering();
      const samples = rendered.getChannelData(0);
      const dataBytes = samples.length * 2;
      const out = new ArrayBuffer(44 + dataBytes);
      const view = new DataView(out);
      const writeStr = (off: number, s: string) => {
        for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
      };
      writeStr(0, "RIFF");
      view.setUint32(4, 36 + dataBytes, true);
      writeStr(8, "WAVE");
      writeStr(12, "fmt ");
      view.setUint32(16, 16, true);
      view.setUint16(20, 1, true); // PCM
      view.setUint16(22, 1, true); // mono
      view.setUint32(24, targetRate, true);
      view.setUint32(28, targetRate * 2, true);
      view.setUint16(32, 2, true);
      view.setUint16(34, 16, true);
      writeStr(36, "data");
      view.setUint32(40, dataBytes, true);
      for (let i = 0; i < samples.length; i++) {
        const clamped = Math.max(-1, Math.min(1, samples[i]));
        view.setInt16(44 + i * 2, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
      }
      return new Blob([out], { type: "audio/wav" });
    } catch {
      return null;
    } finally {
      void ctx.close().catch(() => {});
    }
  };

  const toggleVoiceRecording = async () => {
    setVoiceNotice(null);
    if (recordingVoice) {
      if (recordTimerRef.current !== null) {
        window.clearInterval(recordTimerRef.current);
        recordTimerRef.current = null;
      }
      setRecordingVoice(false);
      try {
        mediaRecorderRef.current?.stop();
      } catch {
        mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
      }
      return;
    }

    if (typeof window === "undefined" || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setVoiceNotice("Browser voice recording is unavailable here. You can still upload .mp3, .wav, .m4a, or .webm audio via +.");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      const mimeCandidate = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
        ? "audio/webm;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/webm")
          ? "audio/webm"
          : MediaRecorder.isTypeSupported("audio/mp4")
            ? "audio/mp4"
            : "";
      const recorder = mimeCandidate ? new MediaRecorder(stream, { mimeType: mimeCandidate }) : new MediaRecorder(stream);
      mediaChunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) mediaChunksRef.current.push(ev.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        mediaStreamRef.current = null;
        const mime = (recorder.mimeType || mimeCandidate || "audio/webm").split(";")[0];
        const ext = mime.includes("mp4") ? "m4a" : "webm";
        const blob = new Blob(mediaChunksRef.current, { type: mime });
        mediaChunksRef.current = [];
        if (!blob.size) return;

        setTranscribingVoice(true);
        try {
          let uploadBlob: Blob = blob;
          let uploadExt = ext;
          if (billed === "platform") {
            const wavBlob = await encodeAudioBlobToPcmWav(blob);
            if (wavBlob) {
              uploadBlob = wavBlob;
              uploadExt = "wav";
            }
          }
          const fd = new FormData();
          fd.append("file", uploadBlob, `voice-note-${Date.now()}.${uploadExt}`);
          fd.append("billed", billed);
          if (provider === "openai" || provider === "gemini") {
            fd.append("provider", provider);
          }
          const data = await apiJson<{ transcript: string; provider: string; model: string }>("/api/v2/work/transcribe", {
            method: "POST",
            body: fd,
          });
          if (data.transcript) {
            setPrompt((prev) => (prev.trim() ? `${prev.trim()} ${data.transcript}` : data.transcript));
            setVoiceNotice(`Transcribed via ${data.provider} (${data.model}) — review and press Enter.`);
            textareaRef.current?.focus();
          }
        } catch (err) {
          setVoiceNotice(`Transcription unavailable: ${(err as Error).message}`);
        } finally {
          setTranscribingVoice(false);
        }
      };

      mediaRecorderRef.current = recorder;
      setRecordingSeconds(0);
      setRecordingVoice(true);
      recorder.start();
      recordTimerRef.current = window.setInterval(() => {
        setRecordingSeconds((s) => s + 1);
      }, 1000);
    } catch (err) {
      setVoiceNotice(`Microphone access denied or unavailable: ${(err as Error).message}`);
    }
  };

  const attachPastedNote = () => {
    const cleaned = pasteText.trim();
    if (!cleaned) return;
    const fname = (pasteTitle.trim() || "Pasted notes") + ".md";
    setAttachedFiles((prev) => [
      ...prev,
      {
        filename: fname,
        kind: "note",
        bytes: cleaned.length,
        preview: cleaned.slice(0, 220),
        text: cleaned.slice(0, 16000),
      },
    ]);
    setPasteTitle("");
    setPasteText("");
    setPasteOpen(false);
    textareaRef.current?.focus();
  };

  const submitInlineWebImport = async () => {
    const targetUrl = webUrl.trim();
    if (!targetUrl) return;
    setWebImporting(true);
    setWebError(null);
    try {
      const accepted = await apiJson<{ job_id?: string; title?: string; address?: string }>("/api/v2/web/import", {
        method: "POST",
        body: JSON.stringify({ url: targetUrl }),
      });
      if (!accepted.job_id) {
        throw new Error("Could not queue web page import.");
      }
      for (let attempt = 0; attempt < 90; attempt += 1) {
        const job = await apiJson<{ status?: string; error?: string }>(
          `/api/v2/imports/jobs/${encodeURIComponent(accepted.job_id)}`,
        );
        if (job.status === "complete") break;
        if (job.status === "failed") throw new Error(job.error || "Web page import failed.");
        await new Promise((r) => window.setTimeout(r, 500));
      }
      await loadSourcesAndArtifacts(libraryQuery);
      callbacks?.onSourcesImported?.();
      setWebUrl("");
      setWebModalOpen(false);
      setImportBanner({
        state: "done",
        title: `Imported web page: ${accepted.title || accepted.address || targetUrl}`,
        detail: "It is now searchable below and ready to add to your Workspace.",
      });
      textareaRef.current?.focus();
    } catch (err) {
      setWebError((err as Error).message || "That web page could not be imported.");
    } finally {
      setWebImporting(false);
    }
  };

  const createInlineClipperToken = async () => {
    setClipperBusy(true);
    setClipperError(null);
    setClipperCopied(false);
    try {
      const res = await apiJson<{ token?: string; error?: string; detail?: string }>("/api/v2/integrations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: `Browser Clipper (${new Date().toLocaleDateString()})`,
          provider: "browser_extension",
        }),
      });
      if (!res.token) throw new Error(res.error || res.detail || "Could not create Clipper token.");
      setClipperToken(res.token);
    } catch (err) {
      setClipperError((err as Error).message || "Could not create Clipper token.");
    } finally {
      setClipperBusy(false);
    }
  };

  const loadInlineToolsData = async () => {
    setToolsLoading(true);
    setToolsError(null);
    try {
      const [connRes, mcpRes, toolsRes, intRes] = await Promise.allSettled([
        apiJson<{
          connectors?: Array<{
            provider_id: string;
            display_name: string;
            status: string;
            detail: string;
            auth_method?: string;
            connected_at?: string | null;
          }>;
        }>("/api/v2/connectors"),
        apiJson<{
          servers?: Array<{
            id: string;
            name: string;
            url: string;
            category?: string;
            enabled?: boolean;
            status?: string;
            tool_count?: number;
            last_error?: string;
          }>;
        }>("/api/v2/mcp/servers"),
        apiJson<{ tools?: Array<{ id?: string; tool_id?: string; name?: string; title?: string; description?: string; summary?: string; status?: string; connected?: boolean; configured?: boolean }> }>("/api/v2/tools"),
        apiJson<{ integrations?: Array<{ id?: string; name?: string; provider?: string; active?: boolean }> }>("/api/v2/integrations"),
      ]);
      if (connRes.status === "fulfilled" && Array.isArray(connRes.value.connectors)) {
        setLiveConnectors(connRes.value.connectors);
      } else {
        setLiveConnectors([]);
      }
      const items: Array<{ id: string; name: string; description?: string; status?: string; connected?: boolean; configured?: boolean }> = [];
      if (mcpRes.status === "fulfilled" && Array.isArray(mcpRes.value.servers)) {
        for (const srv of mcpRes.value.servers) {
          const isReady = Boolean(srv.enabled && srv.status === "connected");
          const toolCount = Number(srv.tool_count || 0);
          const statusText = !srv.enabled
            ? "Paused"
            : srv.status === "connected"
              ? `MCP · ${toolCount} ${toolCount === 1 ? "tool" : "tools"}`
              : srv.status === "needs_auth"
                ? "Needs token"
                : srv.status === "error"
                  ? "Error"
                  : "Configured";
          items.push({
            id: `mcp-${srv.id}`,
            name: srv.name,
            description: srv.last_error ? `${srv.url} — ${srv.last_error}` : `Remote MCP · ${srv.url}`,
            status: statusText,
            connected: isReady,
          });
        }
      }
      if (toolsRes.status === "fulfilled" && Array.isArray(toolsRes.value.tools)) {
        for (const t of toolsRes.value.tools) {
          items.push({
            id: String(t.id || t.tool_id || t.name || items.length),
            name: String(t.name || t.title || t.id || "Tool"),
            description: t.description || t.summary,
            status: t.status,
            connected: t.connected,
            configured: t.configured,
          });
        }
      }
      if (intRes.status === "fulfilled" && Array.isArray(intRes.value.integrations)) {
        for (const ig of intRes.value.integrations) {
          items.push({
            id: `api-${ig.id || items.length}`,
            name: String(ig.name || "API Connection"),
            description: ig.provider ? `API connector (${ig.provider})` : "API connector",
            status: ig.active === false ? "Revoked" : "Connected",
            connected: ig.active !== false,
          });
        }
      }
      setWorkspaceTools(items);
    } catch (err) {
      setToolsError((err as Error).message || "Tools could not be loaded.");
    } finally {
      setToolsLoading(false);
    }
  };

  const openInlineToolsModal = async () => {
    setToolsModalOpen(true);
    setConnectorNotice(null);
    await loadInlineToolsData();
  };

  const connectGitHubWithPat = async () => {
    const token = githubPatInput.trim();
    if (!token) return;
    setConnectorBusyId("github");
    setConnectorNotice(null);
    try {
      const res = await apiJson<{ connector?: { detail?: string } }>("/api/v2/connectors/github/token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token }),
      });
      setGithubPatInput("");
      setConnectorNotice({ kind: "ok", text: res.connector?.detail || "GitHub connected (read-only tools active)." });
      await loadInlineToolsData();
    } catch (err) {
      setConnectorNotice({ kind: "err", text: (err as Error).message || "Could not connect GitHub token." });
    } finally {
      setConnectorBusyId(null);
    }
  };

  const startOAuthConnector = async (providerId: string) => {
    setConnectorBusyId(providerId);
    setConnectorNotice(null);
    try {
      const redirectUri = `${window.location.origin}${window.location.pathname}?sr_oauth_provider=${encodeURIComponent(providerId)}`;
      const res = await apiJson<{ authorize_url?: string }>(`/api/v2/connectors/${encodeURIComponent(providerId)}/authorize`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ redirect_uri: redirectUri }),
      });
      if (!res.authorize_url) throw new Error("Authorization URL was not returned.");
      window.location.href = res.authorize_url;
    } catch (err) {
      setConnectorNotice({ kind: "err", text: (err as Error).message || "Could not start OAuth authorization." });
      setConnectorBusyId(null);
    }
  };

  const disconnectLiveConnector = async (providerId: string) => {
    setConnectorBusyId(providerId);
    setConnectorNotice(null);
    try {
      await apiJson(`/api/v2/connectors/${encodeURIComponent(providerId)}/disconnect`, { method: "POST" });
      setConnectorNotice({ kind: "ok", text: "Connector disconnected and credentials removed." });
      await loadInlineToolsData();
    } catch (err) {
      setConnectorNotice({ kind: "err", text: (err as Error).message || "Could not disconnect connector." });
    } finally {
      setConnectorBusyId(null);
    }
  };

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const providerId = params.get("sr_oauth_provider");
    const code = params.get("code");
    const state = params.get("state");
    if (!providerId || !code || !state) return;
    const cleanUrl = `${window.location.pathname}${window.location.hash || ""}`;
    window.history.replaceState({}, "", cleanUrl);
    void (async () => {
      try {
        const res = await apiJson<{ connector?: { display_name?: string; detail?: string } }>(
          `/api/v2/connectors/${encodeURIComponent(providerId)}/callback`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ state, code }),
          }
        );
        setToolsModalOpen(true);
        setConnectorNotice({
          kind: "ok",
          text: res.connector?.detail || `${res.connector?.display_name || providerId} connected.`,
        });
        await loadInlineToolsData();
      } catch (err) {
        setToolsModalOpen(true);
        setConnectorNotice({
          kind: "err",
          text: (err as Error).message || "OAuth sign-in could not be completed.",
        });
      }
    })();
  }, []);

  useEffect(() => {
    const applyInjectedPrompt = (incoming: string) => {
      const cleaned = incoming.trim();
      if (!cleaned) return;
      setPrompt(cleaned);
      setRunnerId("builtin");
      setScope("draft_and_propose");
      setTimeout(() => {
        textareaRef.current?.focus();
        textareaRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
      }, 60);
    };
    const pending = (window as unknown as { __SR_PENDING_PROMPT?: string }).__SR_PENDING_PROMPT;
    if (pending) {
      delete (window as unknown as { __SR_PENDING_PROMPT?: string }).__SR_PENDING_PROMPT;
      applyInjectedPrompt(pending);
    }
    const onRunPrompt = (ev: Event) => {
      const detail = (ev as CustomEvent<{ prompt?: string }>).detail;
      if (detail?.prompt) {
        delete (window as unknown as { __SR_PENDING_PROMPT?: string }).__SR_PENDING_PROMPT;
        applyInjectedPrompt(detail.prompt);
      }
    };
    window.addEventListener("sr:run-prompt", onRunPrompt);
    return () => window.removeEventListener("sr:run-prompt", onRunPrompt);
  }, []);

  const sendMessage = async (overridePrompt?: string, skipCloudDisclosure: boolean = false) => {
    const text = (overridePrompt ?? prompt).trim();
    if (!text || streaming) return;

    const effectiveProvider = (provider || (billed === "own_key" ? "gemini" : "ollama")).toLowerCase();
    const effectiveModel =
      model || MODEL_PRESETS[effectiveProvider]?.defaultModel || "auto";

    if (!skipCloudDisclosure && cloudDisclosureEnabled && runnerId === "builtin" && effectiveProvider !== "ollama") {
      setPendingCloudSend({
        text,
        provider: effectiveProvider,
        model: effectiveModel,
        billed,
        convCount: attachedConvs.length,
        fileCount: attachedFiles.length,
        promptChars: text.length,
        projectLabel: activeProject ? `Project: ${activeProject.name}` : "All Workspace",
      });
      return;
    }

    setPendingCloudSend(null);
    userScrolledUpRef.current = false;
    setIsScrolledUp(false);
    const currentConvs = [...attachedConvs];
    const currentFiles = [...attachedFiles];
    setPrompt("");
    setAttachedConvs([]);
    setAttachedFiles([]);
    setOpenPopover(null);
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }

    const userTurn: ThreadTurn = {
      id: `u-${Date.now()}`,
      role: "user",
      content: text,
      attachedConversations: currentConvs,
      attachedFiles: currentFiles,
    };

    if (runnerId !== "builtin") {
      const runnerTitle =
        runnerId === "seed_coder"
          ? "SeedReflections Local Folder Agent"
          : runnerId === "opencode"
            ? "External Engine · OpenCode (Archive-Draft Only)"
            : "External Engine · Goose (Archive-Draft Only)";
      if (!companionEnabled || !companionDevices.length) {
        setTurns((prev) => [
          ...prev,
          userTurn,
          {
            id: `a-${Date.now()}`,
            role: "assistant",
            content:
              `### ${runnerTitle} is not paired yet\n\n` +
              `Click **${runtimeLabel}** in the composer bar and press **Download Local Folder Agent (.zip)** to pair your computer in one click (no API key copy-paste), or switch back to **SeedReflections Agent** to stream immediately.`,
          },
        ]);
        return;
      }
      try {
        const effectiveScope =
          runnerId === "seed_coder" ? "project_sandbox" : "archive_read_draft";
        const targetSource = currentConvs[0]?.conversation_id || archiveSources[0]?.conversation_id || "";
        const created = await apiJson<{ job: CompanionJob }>("/api/v2/companion/jobs", {
          method: "POST",
          body: JSON.stringify({
            device_id: companionDevices[0].id,
            conversation_id: effectiveScope === "project_sandbox" ? (currentConvs[0]?.conversation_id || "") : targetSource,
            prompt: text,
            runner: runnerId,
            capability_scope: effectiveScope,
            project_id: activeProject?.project_id || null,
            workspace_path: effectiveScope === "project_sandbox" ? (workspacePath.trim() || null) : null,
          }),
        });
        setCompanionJobs((prev) => [created.job, ...prev]);
        setTurns((prev) => [
          ...prev,
          userTurn,
          {
            id: `a-${Date.now()}`,
            role: "assistant",
            companionJobId: created.job.id,
            streaming: true,
            content:
              effectiveScope === "project_sandbox"
                ? `Dispatched local folder task \`${created.job.id.slice(0, 8)}\` to **${companionDevices[0].name}** via **${runnerTitle}**` +
                  (workspacePath.trim() ? ` inside \`${workspacePath.trim()}\`` : "") +
                  `. Every file edit or shell command pauses below for your explicit **Allow / Deny** Permission Card.`
                : `Dispatched archive-grounded draft task \`${created.job.id.slice(0, 8)}\` to **${companionDevices[0].name}** via **${runnerTitle}**. Source reads require your explicit **Allow / Deny** approval below.`,
            usage: {
              prompt_tokens: 0,
              completion_tokens: 0,
              cost_usd: 0,
              provider: "local_companion",
              model: runnerId === "seed_coder" ? "Local Folder Agent · OpenRouter ZDR" : `External engine (${runnerId})`,
            },
          },
        ]);
      } catch (err) {
        setTurns((prev) => [
          ...prev,
          userTurn,
          { id: `a-${Date.now()}`, role: "assistant", content: "", error: (err as Error).message },
        ]);
      }
      return;
    }

    if (deepWorkMode && runnerId === "builtin") {
      try {
        const resp = await fetch("/api/v2/work/jobs", {
          method: "POST",
          headers: { "Content-Type": "application/json", ...authHeaders() },
          credentials: "same-origin",
          body: JSON.stringify({
            prompt: text,
            session_id: sessionId,
            provider: provider || (billed === "own_key" ? "gemini" : "openrouter"),
            model: model || MODEL_PRESETS[provider || (billed === "own_key" ? "gemini" : "openrouter")]?.defaultModel || "auto",
            billed,
            tool_mode: scope === "read_only" ? "read_only" : "draft_and_propose",
            runner_id: runnerId,
            workspace_path: workspacePath,
            project_id: activeProject?.project_id || null,
            seed_id: focusSeed?.seed_id || null,
            attached_conversation_ids: currentConvs.map((c) => c.conversation_id),
            search_scope:
              currentConvs.length > 0 || currentFiles.some((f) => Boolean(f.conversation_id))
                ? attachedOnlyScope
                  ? "attached_only"
                  : "whole_archive"
                : "auto",
            skill_ids: activeSkillIds,
            attached_files: currentFiles.map((f) => ({
              filename: f.filename,
              kind: f.kind,
              mime_type: f.mime_type,
              data_b64: f.data_b64,
              text: f.text,
              preview: f.preview,
              conversation_id: f.conversation_id,
              total_chars: f.total_chars,
              total_chunks: f.total_chunks,
              truncated: f.truncated,
            })),
          }),
        });
        if (!resp.ok) {
          const errText = await resp.text();
          throw new Error(errText || `HTTP ${resp.status}`);
        }
        const data = await resp.json();
        const job = data.job as DeepWorkJobRecord;
        setActiveDeepJob(job);
        if (job.session_id) setSessionId(job.session_id);
        setTurns((prev) => [...prev, userTurn]);
        void loadSessions();
      } catch (err) {
        setActiveDeepJob({
          id: "",
          session_id: sessionId || "",
          status: "failed",
          prompt: text,
          error: err instanceof Error ? err.message : "Failed to launch background Deep Work job.",
        });
      }
      return;
    }

    const assistantId = `a-${Date.now()}`;
    const assistantTurn: ThreadTurn = {
      id: assistantId,
      role: "assistant",
      content: "",
      steps: [],
      tools: [],
      sources: [],
      drafts: [],
      proposals: [],
      streaming: true,
    };

    setTurns((prev) => [...prev, userTurn, assistantTurn]);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    const patchAssistant = (updater: (t: ThreadTurn) => ThreadTurn) => {
      setTurns((prev) => prev.map((t) => (t.id === assistantId ? updater(t) : t)));
    };

    try {
      const resp = await fetch("/api/v2/work/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        credentials: "same-origin",
        signal: controller.signal,
        body: JSON.stringify({
          prompt: text,
          session_id: sessionId,
          provider: provider || (billed === "own_key" ? "gemini" : "ollama"),
          model: model || MODEL_PRESETS[provider || (billed === "own_key" ? "gemini" : "ollama")]?.defaultModel || "",
          billed,
          tool_mode: scope === "read_only" ? "read_only" : "draft_and_propose",
          runner_id: runnerId,
          workspace_path: workspacePath,
          project_id: activeProject?.project_id || null,
          seed_id: focusSeed?.seed_id || null,
          attached_conversation_ids: currentConvs.map((c) => c.conversation_id),
          search_scope:
            currentConvs.length > 0 || currentFiles.some((f) => Boolean(f.conversation_id))
              ? attachedOnlyScope
                ? "attached_only"
                : "whole_archive"
              : "auto",
          skill_ids: activeSkillIds,
          attached_files: currentFiles.map((f) => ({
            filename: f.filename,
            kind: f.kind,
            mime_type: f.mime_type,
            data_b64: f.data_b64,
            text: f.text,
            preview: f.preview,
            conversation_id: f.conversation_id,
            total_chars: f.total_chars,
            total_chunks: f.total_chunks,
            truncated: f.truncated,
          })),
        }),
      });

      if (!resp.ok || !resp.body) {
        const errText = await resp.text();
        throw new Error(errText || `HTTP ${resp.status}`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      const handleEvent = (eventName: string, rawData: string) => {
        let payload: Record<string, unknown> = {};
        try {
          payload = JSON.parse(rawData);
        } catch {
          return;
        }
        if (eventName === "session" && typeof payload.session_id === "string") {
          setSessionId(payload.session_id);
          if (typeof payload.title === "string" && payload.title.trim()) {
            setSessionTitle(payload.title.trim());
          }
        } else if (eventName === "srt1_state" && payload && typeof payload === "object") {
          setSrt1Summary(payload as NonNullable<typeof srt1Summary>);
        } else if (eventName === "step") {
          const step: StepItem = {
            id: String(payload.id || Date.now()),
            label: String(payload.label || "Working"),
            status: payload.status === "done" ? "done" : "in_progress",
          };
          patchAssistant((t) => {
            const existing = t.steps || [];
            const idx = existing.findIndex((s) => s.id === step.id);
            const next = idx >= 0 ? existing.map((s, i) => (i === idx ? step : s)) : [...existing, step];
            return { ...t, steps: next };
          });
        } else if (eventName === "delta" && typeof payload.text === "string") {
          patchAssistant((t) => ({ ...t, content: t.content + payload.text }));
        } else if (eventName === "reset_draft") {
          patchAssistant((t) => ({ ...t, content: "" }));
        } else if (eventName === "tool_call") {
          const item: ToolTraceItem = {
            id: String(payload.id || ""),
            tool: String(payload.tool || "tool"),
            label: typeof payload.label === "string" && payload.label ? payload.label : undefined,
            args: (payload.args as Record<string, unknown>) || {},
          };
          patchAssistant((t) => ({ ...t, tools: [...(t.tools || []), item] }));
        } else if (eventName === "tool_result") {
          patchAssistant((t) => ({
            ...t,
            tools: (t.tools || []).map((item) =>
              item.id === payload.id || (!item.id && item.tool === payload.tool)
                ? {
                    ...item,
                    ok: Boolean(payload.ok),
                    label: typeof payload.label === "string" && payload.label ? payload.label : item.label,
                    summary: String(payload.summary || ""),
                  }
                : item
            ),
          }));
        } else if (eventName === "plan" && Array.isArray(payload.steps)) {
          patchAssistant((t) => ({ ...t, plan: payload.steps as PlanStepItem[] }));
        } else if (eventName === "file_created" && payload.file) {
          const f = payload.file as GeneratedFileRecord;
          patchAssistant((t) => ({
            ...t,
            files: (t.files || []).some((x) => x.file_id === f.file_id) ? t.files : [...(t.files || []), f],
          }));
        } else if (eventName === "python_approval_required" && payload.run) {
          const r = payload.run as PendingPythonRunRecord;
          patchAssistant((t) => ({
            ...t,
            pendingPythonRuns: (t.pendingPythonRuns || []).some((x) => x.run_id === r.run_id)
              ? t.pendingPythonRuns
              : [...(t.pendingPythonRuns || []), r],
          }));
        } else if (eventName === "memory_saved" && payload.note) {
          const note = payload.note as MemoryNoteRecord;
          patchAssistant((t) => ({
            ...t,
            memories: (t.memories || []).some((x) => x.id === note.id) ? t.memories : [...(t.memories || []), note],
          }));
        } else if (eventName === "draft_created" && payload.artifact) {
          const art = payload.artifact as ArtifactRecord;
          patchAssistant((t) => ({ ...t, drafts: [...(t.drafts || []), art] }));
          void loadSourcesAndArtifacts();
          callbacks?.onArtifactSaved?.();
        } else if (eventName === "proposal_created" && payload.proposal) {
          const prop = payload.proposal as ProposalRecord;
          patchAssistant((t) => ({ ...t, proposals: [...(t.proposals || []), prop] }));
        } else if (eventName === "done") {
          if (payload.srt1 && typeof payload.srt1 === "object") {
            setSrt1Summary(payload.srt1 as NonNullable<typeof srt1Summary>);
          }
          if (typeof payload.title === "string" && payload.title.trim()) {
            setSessionTitle(payload.title.trim());
          }
          const rawUsage = (payload.usage as ThreadTurn["usage"]) || undefined;
          const routingMeta = (payload.routing as { provider?: string; model?: string; lane_label?: string; zdr?: boolean } | undefined) || undefined;
          const mergedUsage: ThreadTurn["usage"] = rawUsage
            ? {
                ...rawUsage,
                provider: rawUsage.provider || routingMeta?.provider,
                model: rawUsage.model || routingMeta?.model,
                lane_label: rawUsage.lane_label || routingMeta?.lane_label,
                zdr: rawUsage.zdr ?? routingMeta?.zdr,
              }
            : routingMeta?.model
              ? {
                  prompt_tokens: 0,
                  completion_tokens: 0,
                  cost_usd: 0,
                  provider: routingMeta.provider,
                  model: routingMeta.model,
                  lane_label: routingMeta.lane_label,
                  zdr: routingMeta.zdr,
                }
              : undefined;
          patchAssistant((t) => ({
            ...t,
            streaming: false,
            sources: (payload.sources as CitedSource[]) || t.sources || [],
            files: Array.isArray(payload.files) && (payload.files as GeneratedFileRecord[]).length > 0
              ? (payload.files as GeneratedFileRecord[])
              : t.files,
            plan: Array.isArray(payload.plan) && (payload.plan as PlanStepItem[]).length > 0
              ? (payload.plan as PlanStepItem[])
              : t.plan,
            memories: Array.isArray(payload.memories) && (payload.memories as MemoryNoteRecord[]).length > 0
              ? (payload.memories as MemoryNoteRecord[])
              : t.memories,
            usage: mergedUsage,
          }));
          void loadSessions();
        } else if (eventName === "error") {
          patchAssistant((t) => ({
            ...t,
            streaming: false,
            error: String(payload.detail || "Model call failed"),
          }));
        }
      };

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";
        for (const frame of frames) {
          let evtName = "message";
          const dataLines: string[] = [];
          for (const line of frame.split("\n")) {
            if (line.startsWith("event:")) evtName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (dataLines.length) {
            handleEvent(evtName, dataLines.join("\n"));
          }
        }
      }
      patchAssistant((t) => ({ ...t, streaming: false }));
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        patchAssistant((t) => ({ ...t, streaming: false }));
      } else {
        patchAssistant((t) => ({
          ...t,
          streaming: false,
          error: (err as Error).message || "Request failed",
        }));
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  const downloadGeneratedFile = async (file: GeneratedFileRecord) => {
    try {
      const resp = await fetch(file.download_url, {
        headers: authHeaders(),
        credentials: "same-origin",
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = file.filename || "download";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setCanvasNotice((err as Error).message || "Could not download file.");
    }
  };

  const resolvePythonRun = async (run: PendingPythonRunRecord, action: "approve" | "reject") => {
    setTurns((prev) =>
      prev.map((t) => ({
        ...t,
        pendingPythonRuns: (t.pendingPythonRuns || []).map((r) =>
          r.run_id === run.run_id ? { ...r, status: action === "approve" ? "executing" : "rejected" } : r
        ),
      }))
    );
    try {
      const endpoint =
        action === "approve"
          ? `/api/v2/work/python-runs/${encodeURIComponent(run.run_id)}/approve`
          : `/api/v2/work/python-runs/${encodeURIComponent(run.run_id)}/reject`;
      const resp = await apiJson<{ status: "executed" | "rejected"; result?: PendingPythonRunRecord["result"] }>(
        endpoint,
        {
          method: "POST",
          body: action === "approve" ? JSON.stringify({ code_sha256: run.code_sha256 }) : "{}",
        }
      );
      const newFiles = resp.result?.files_created || [];
      setTurns((prev) =>
        prev.map((t) => ({
          ...t,
          pendingPythonRuns: (t.pendingPythonRuns || []).map((r) =>
            r.run_id === run.run_id ? { ...r, status: resp.status, result: resp.result } : r
          ),
          files: newFiles.length
            ? [...(t.files || []), ...newFiles.filter((nf) => !(t.files || []).some((ef) => ef.file_id === nf.file_id))]
            : t.files,
        }))
      );
    } catch (err) {
      const msg = (err as Error).message || "Could not complete local Python action.";
      setTurns((prev) =>
        prev.map((t) => ({
          ...t,
          pendingPythonRuns: (t.pendingPythonRuns || []).map((r) =>
            r.run_id === run.run_id ? { ...r, status: "pending_approval", result: { ok: false, error: msg } } : r
          ),
        }))
      );
    }
  };

  const resolveProposal = async (proposalId: string, action: "accept" | "dismiss") => {
    setCanvasConflict(null);
    setCanvasNotice(null);
    try {
      const resp = await apiJson<{ proposal: ProposalRecord; artifact?: ArtifactRecord }>(
        `/api/v2/work/proposals/${encodeURIComponent(proposalId)}/resolve`,
        { method: "POST", body: JSON.stringify({ action }) }
      );
      setTurns((prev) =>
        prev.map((t) => ({
          ...t,
          proposals: (t.proposals || []).map((p) => (p.id === proposalId ? resp.proposal : p)),
        }))
      );
      if (canvasProposal?.id === proposalId) setCanvasProposal(resp.proposal);
      if (resp.artifact) {
        setCanvasArtifact(resp.artifact);
        setCanvasEditDraft(resp.artifact.content_md || resp.artifact.content || "");
        void loadSourcesAndArtifacts();
        callbacks?.onArtifactSaved?.();
      }
      setCanvasNotice(action === "accept" ? "Proposal applied." : "Proposal dismissed.");
    } catch (err) {
      const e = err as Error & { status?: number };
      if (e.status === 409) {
        setCanvasConflict(
          "Conflict (409): This artifact was edited after the proposal was created. Inspect the current version before applying."
        );
      } else {
        setCanvasNotice(e.message);
      }
    }
  };

  const saveCanvasArtifact = async () => {
    if (!canvasArtifact) return;
    const aid = canvasArtifact.artifact_id || canvasArtifact.id || "";
    if (!aid) return;
    setSavingCanvas(true);
    setCanvasNotice(null);
    try {
      const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(aid)}`, {
        method: "PUT",
        body: JSON.stringify({ title: canvasArtifact.title, content_md: canvasEditDraft }),
      });
      setCanvasArtifact(resp.artifact);
      setCanvasTab("preview");
      setCanvasNotice(`Saved version ${resp.artifact.current_version || 1}.`);
      void loadSourcesAndArtifacts();
      callbacks?.onArtifactSaved?.();
    } catch (err) {
      setCanvasNotice((err as Error).message);
    } finally {
      setSavingCanvas(false);
    }
  };

  const resolveArtifactFullContent = async (art: ArtifactRecord): Promise<{ title: string; md: string; full: ArtifactRecord }> => {
    const existing = art.content_md || art.content || "";
    const aid = art.artifact_id || art.id || "";
    if (existing.trim() || !aid) {
      return { title: art.title || "artifact", md: existing, full: art };
    }
    try {
      const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(aid)}`);
      const loaded = resp.artifact || art;
      return { title: loaded.title || art.title || "artifact", md: loaded.content_md || loaded.content || "", full: loaded };
    } catch {
      return { title: art.title || "artifact", md: existing, full: art };
    }
  };

  const downloadArtifactMarkdown = async (art: ArtifactRecord) => {
    const { title, md } = await resolveArtifactFullContent(art);
    const hasHeading = md.trimStart().startsWith("# ");
    const body = hasHeading ? `${md}\n` : `# ${title}\n\n${md}\n`;
    const blob = new Blob([body], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "artifact"}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  };

  const copyArtifactMarkdown = async (art: ArtifactRecord) => {
    const { title, md } = await resolveArtifactFullContent(art);
    const body = md.trimStart().startsWith("# ") ? md : `# ${title}\n\n${md}`;
    try {
      await navigator.clipboard.writeText(body);
      setCanvasNotice(`Copied "${title}" to clipboard.`);
    } catch {
      setCanvasNotice("Could not access clipboard — use Export MD instead.");
    }
  };

  const attachArtifactToThread = async (art: ArtifactRecord) => {
    const { title, md } = await resolveArtifactFullContent(art);
    const slug = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "artifact";
    const fname = `${slug}.md`;
    setAttachedFiles((prev) => {
      if (prev.some((f) => f.filename === fname)) return prev;
      return [
        ...prev,
        {
          filename: fname,
          kind: "markdown",
          mime_type: "text/markdown",
          bytes: md.length,
          preview: md.slice(0, 220),
          text: md,
          total_chars: md.length,
          truncated: false,
        },
      ];
    });
    setCanvasNotice(`Attached "${title}" to the current chat composer.`);
  };

  const assignArtifactToProject = async (art: ArtifactRecord, projectId: string) => {
    const aid = art.artifact_id || art.id || "";
    if (!aid) return;
    const pid = projectId.trim() || null;
    try {
      const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(aid)}/project`, {
        method: "PATCH",
        body: JSON.stringify({ project_id: pid }),
      });
      const updated = resp.artifact || { ...art, project_id: pid };
      if (canvasArtifact && (canvasArtifact.artifact_id || canvasArtifact.id) === aid) {
        setCanvasArtifact(updated);
      }
      setTurns((prev) =>
        prev.map((t) => ({
          ...t,
          drafts: t.drafts?.map((d) => ((d.artifact_id || d.id) === aid ? { ...d, project_id: pid } : d)),
        }))
      );
      const pName = pid ? projectsList.find((p) => (p.project_id || p.id) === pid)?.name || "project" : "";
      setCanvasNotice(pid ? `Added "${updated.title}" to project "${pName}".` : `Removed "${updated.title}" from project.`);
      void loadSourcesAndArtifacts();
      callbacks?.onArtifactSaved?.();
    } catch (err) {
      setCanvasNotice((err as Error).message || "Could not assign artifact to project.");
    }
  };

  const exportCanvasMarkdown = () => {
    if (!canvasArtifact) return;
    void downloadArtifactMarkdown(canvasArtifact);
  };

  const signCanvasArtifact = async () => {
    if (!canvasArtifact) return;
    const aid = canvasArtifact.artifact_id || canvasArtifact.id || "";
    if (!aid) return;
    setCanvasNotice(null);
    try {
      const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(aid)}/signature/bridge`, {
        method: "POST",
      });
      setCanvasArtifact(resp.artifact);
      setCanvasNotice("Cryptographically signed with Seed Signature.");
      callbacks?.onArtifactSaved?.();
    } catch (err) {
      setCanvasNotice((err as Error).message || "Seed Signature authority is not configured on this server.");
    }
  };

  const requestCompanionPair = async () => {
    setPairNotice(null);
    try {
      const resp = await apiJson<{ pairing_code?: string; code?: string }>("/api/v2/companion/pair/request", {
        method: "POST",
        body: JSON.stringify({ device_name: `${runnerId}-workstation` }),
      });
      setPairCode(resp.pairing_code || resp.code || null);
    } catch (err) {
      setPairNotice((err as Error).message);
    }
  };

  const downloadCompanionInstaller = async () => {
    setPairNotice(null);
    setDownloadingCompanion(true);
    try {
      const resp = await apiJson<{ pairing_code?: string; code?: string }>("/api/v2/companion/pair/request", {
        method: "POST",
        body: JSON.stringify({ device_name: "SeedCoder-PC" }),
      });
      const code = resp.pairing_code || resp.code || "";
      setPairCode(code || null);
      const params = new URLSearchParams();
      if (code) params.set("code", code);
      if (workspacePath.trim()) params.set("workspace_path", workspacePath.trim());
      const dlUrl = `/api/v2/companion/download?${params.toString()}`;
      const a = document.createElement("a");
      a.href = dlUrl;
      a.download = "SeedReflections-SeedCoder.zip";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setPairNotice("Downloaded SeedReflections-SeedCoder.zip! Unzip it and double-click Run-Companion.cmd to pair automatically.");
    } catch (err) {
      setPairNotice((err as Error).message);
    } finally {
      setDownloadingCompanion(false);
    }
  };

  const revokeCompanionDevice = async (deviceId: string) => {
    try {
      await apiJson("/api/v2/companion/devices/revoke", {
        method: "POST",
        body: JSON.stringify({ id: deviceId }),
      });
      await loadCompanionState();
    } catch (err) {
      setPairNotice((err as Error).message);
    }
  };

  const cancelCompanionJob = async (jobId: string) => {
    try {
      await apiJson(`/api/v2/companion/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
      await loadCompanionState();
    } catch {
      // ignore
    }
  };

  const decideCompanionPermission = async (
    jobId: string,
    permissionId: string,
    decision: "allow" | "deny",
    expectedGeneration?: number,
  ) => {
    try {
      await apiJson(`/api/v2/companion/jobs/${encodeURIComponent(jobId)}/permission`, {
        method: "POST",
        body: JSON.stringify({
          request_id: permissionId,
          behavior: decision,
          ...(typeof expectedGeneration === "number" ? { expected_generation: expectedGeneration } : {}),
        }),
      });
      await loadCompanionState();
    } catch {
      // ignore
    }
  };

  const filteredSources = useMemo(() => {
    const q = sourceQuery.trim().toLowerCase();
    if (!q) return archiveSources.slice(0, 30);
    return archiveSources
      .filter((s) => s.title.toLowerCase().includes(q) || (s.platform || "").toLowerCase().includes(q))
      .slice(0, 30);
  }, [archiveSources, sourceQuery]);

  // Build personalized conversation starters directly from the user's own uploaded threads & top seeds
  const personalizedStarters = useMemo(() => {
    const starters: Array<{
      id: string;
      kicker: string;
      title: string;
      prompt: string;
      source?: AttachedConversation;
      seed?: SuggestedSeedItem;
    }> = [];

    if (suggestedSeeds.length > 0) {
      const s = suggestedSeeds[0];
      starters.push({
        id: `st-seed-${s.id}`,
        kicker: "Recover Idea",
        title: s.title,
        prompt: `Help me recover and develop this idea from my archive: "${s.title}". Summarize what I already explored and propose concrete next steps.`,
        seed: s,
      });
    }

    const pickedConvs = archiveSources.filter((c) => c.title && !/^conversation\s+\d+$/i.test(c.title)).slice(0, 2);
    if (pickedConvs[0]) {
      starters.push({
        id: `st-conv-0-${pickedConvs[0].conversation_id}`,
        kicker: "Continue Thread",
        title: pickedConvs[0].title,
        prompt: `Review my conversation "${pickedConvs[0].title}" — list the key decisions made, what is still open, and draft the next deliverable.`,
        source: pickedConvs[0],
      });
    }
    if (pickedConvs[1]) {
      starters.push({
        id: `st-conv-1-${pickedConvs[1].conversation_id}`,
        kicker: "Build Plan",
        title: pickedConvs[1].title,
        prompt: `Turn my conversation "${pickedConvs[1].title}" into a structured action plan and save it as a draft artifact.`,
        source: pickedConvs[1],
      });
    }

    if (totalConversations > 0) {
      starters.push({
        id: "st-archive-synthesis",
        kicker: "Across Your Archive",
        title: `Surface forgotten ideas & open decisions across ${totalConversations.toLocaleString()} conversations`,
        prompt: `Search across my imported archive and highlight my top 5 unfinished ideas, open decisions, and recommended next moves.`,
      });
    }

    return starters.slice(0, 4);
  }, [suggestedSeeds, archiveSources, totalConversations]);

  // Build 12-card editorial Library page (Suggested Seeds, Conversations, Documents)
  const recentCards = useMemo(() => {
    const qLower = libraryQuery.trim().toLowerCase();
    const items: Array<{
      id: string;
      kind: "seed" | "artifact" | "source";
      chipLabel: string;
      chipClass: string;
      metaRight: string;
      title: string;
      snippet: string;
      seed?: SuggestedSeedItem;
      artifact?: ArtifactRecord;
      source?: AttachedConversation;
    }> = [];

    if (recentFilter === "all" || recentFilter === "seeds") {
      const limit = recentFilter === "seeds" ? LIBRARY_PAGE_SIZE : 3;
      for (const seed of suggestedSeeds.slice(0, limit)) {
        items.push({
          id: `seed-${seed.id}`,
          kind: "seed",
          chipLabel: seed.kind === "decision" ? "Suggested Decision" : "Suggested Seed",
          chipClass: "aw-dot-green",
          metaRight: seed.platform || "archive",
          title: seed.title || "Untitled suggestion",
          snippet: (seed.interpretation || seed.conversation_title || "Click to recover or work on this idea.").slice(0, 180),
          seed,
        });
      }
    }

    if (recentFilter === "all" || recentFilter === "artifacts") {
      const matchingArts = qLower
        ? recentArtifacts.filter((a) =>
            `${a.title || ""} ${a.content_md || a.content || ""}`.toLowerCase().includes(qLower),
          )
        : recentArtifacts;
      const artSlice =
        recentFilter === "artifacts"
          ? matchingArts.slice(libraryPage * LIBRARY_PAGE_SIZE, (libraryPage + 1) * LIBRARY_PAGE_SIZE)
          : matchingArts.slice(0, 3);
      for (const art of artSlice) {
        const k = (art.kind || art.type || "document").replace("_", " ");
        items.push({
          id: `art-${art.artifact_id || art.id}`,
          kind: "artifact",
          chipLabel: k,
          chipClass: k === "plan" ? "aw-dot-purple" : "aw-dot-blue",
          metaRight: art.status || art.state || "draft",
          title: art.title || "Untitled document",
          snippet: (art.content_md || art.content || "").replace(/[#*`]/g, "").trim().slice(0, 180),
          artifact: art,
        });
      }
    }

    if (recentFilter === "all" || recentFilter === "sources") {
      const limit = recentFilter === "sources" ? LIBRARY_PAGE_SIZE : LIBRARY_PAGE_SIZE;
      for (const conv of archiveSources.slice(0, limit)) {
        const dateStr = conv.updated_at ? String(conv.updated_at).slice(0, 10) : "Imported";
        items.push({
          id: `src-${conv.conversation_id}`,
          kind: "source",
          chipLabel: conv.platform || "archive",
          chipClass: "aw-dot-cyan",
          metaRight: dateStr,
          title: conv.title,
          snippet: (conv.preview || "Open to read the full conversation or add it to your Workspace.").slice(0, 180),
          source: conv,
        });
      }
    }

    return items.slice(0, LIBRARY_PAGE_SIZE);
  }, [recentArtifacts, archiveSources, suggestedSeeds, recentFilter, libraryQuery, libraryPage]);

  const activeLibraryTotal =
    recentFilter === "seeds"
      ? pendingSeedCount
      : recentFilter === "artifacts"
        ? recentArtifacts.length
        : totalConversations;
  const totalLibraryPages = Math.max(1, Math.ceil(activeLibraryTotal / LIBRARY_PAGE_SIZE));

  const hasCanvasContent = Boolean(canvasArtifact || canvasProposal || canvasSource);
  const pendingPermissionJobs = companionJobs.filter((j) => Boolean(j.pending_permission));
  const isHomeState = turns.length === 0 && pendingPermissionJobs.length === 0;

  const runtimeLabel =
    runnerId === "builtin"
      ? "SeedReflections Agent"
      : runnerId === "seed_coder"
        ? "Local Folder Agent"
        : runnerId === "opencode"
          ? "External · OpenCode"
          : "External · Goose";
  const scopeLabel =
    scope === "read_only" ? "Read-only" : scope === "draft_and_propose" ? "Draft & Propose" : "Project Sandbox";
  const selectedProviderReady = modelOptions
    ? billed === "platform"
      ? Boolean(modelOptions.platform_ai?.providers.find((p) => p.provider === provider)?.available)
      : Boolean(modelOptions.own_key?.providers.find((p) => p.provider === provider)?.connected)
    : false;
  const curatedModelLabel = modelOptions?.platform_ai?.curated_models?.find((m) => m.id === model)?.label?.split(" · ")[0];
  const shortModelLabel = !modelOptions
    ? model || "AI Model"
    : selectedProviderReady
      ? provider === "openrouter" && (!model || model === "auto")
        ? "Auto · Multi-Model"
        : curatedModelLabel || model || "AI Model"
      : "Connect AI model";

  // Reusable clean composer (rendered centered in Hero state, pinned at bottom during active thread)
  const renderComposer = (isHero: boolean) => (
    <div className={`aw-composer ${isHero ? "hero" : ""} ${draggingOver ? "dragging" : ""}`}>
      {fileReceipts.length > 0 && (
        <details className="aw-import-receipts" open={uploadingFile || undefined}
          style={{maxHeight: "25vh", overflowY: "auto", overflowWrap: "anywhere", padding: "8px 12px"}}>
          <summary style={{cursor: "pointer"}} aria-live="polite">
            {fileReceipts.length} selected / {fileReceipts.filter(item => /^(Processed|Attached|Already)/.test(item.status)).length} processed
            {" / "}{fileReceipts.filter(item => /^(Partial|Failed|Paused)/.test(item.status)).length} need attention
          </summary>
          <ol>{fileReceipts.map((item, i) => <li key={i}>{item.name} - {item.status}</li>)}</ol>
          {!uploadingFile && <button type="button" className="aw-lib-action-btn" onClick={() => setFileReceipts([])}>Dismiss list</button>}
        </details>
      )}
      {(attachedConvs.length > 0 || attachedFiles.length > 0) && (
        <div className="aw-attached-row">
          {attachedConvs.map((c) => (
            <span key={c.conversation_id} className="aw-attached-chip">
              <span>@{c.title}</span>
              <button
                type="button"
                aria-label={`Remove ${c.title}`}
                onClick={() =>
                  setAttachedConvs((prev) => prev.filter((x) => x.conversation_id !== c.conversation_id))
                }
              >
                ×
              </button>
            </span>
          ))}
          {attachedFiles.map((f, idx) => (
            <span key={`${f.filename}-${idx}`} className="aw-attached-chip">
              {f.kind === "image" && f.data_b64 && f.mime_type ? (
                <img
                  className="aw-attached-thumb"
                  src={`data:${f.mime_type};base64,${f.data_b64}`}
                  alt={f.filename}
                />
              ) : (
                <OpIcon name={f.kind === "audio" ? "mic" : "paperclip"} size={13} />
              )}
              <span>
                {f.filename}
                {f.conversation_id && f.total_chunks ? ` (${f.total_chunks} chunks · indexed)` : ""}
              </span>
              <button
                type="button"
                aria-label={`Remove ${f.filename}`}
                onClick={() => setAttachedFiles((prev) => prev.filter((_, i) => i !== idx))}
              >
                ×
              </button>
            </span>
          ))}
          {(attachedConvs.length > 0 || attachedFiles.some((f) => Boolean(f.conversation_id))) && (
            <button
              type="button"
              className={`aw-attached-chip ${attachedOnlyScope ? "aw-scope-locked" : ""}`}
              style={{
                cursor: "pointer",
                borderColor: attachedOnlyScope ? "var(--aw-green)" : "var(--aw-border-strong)",
                background: attachedOnlyScope ? "var(--aw-green-dim)" : "var(--aw-surface)",
                color: attachedOnlyScope ? "var(--aw-green)" : "var(--aw-text-secondary)",
                fontWeight: 600,
              }}
              title={
                attachedOnlyScope
                  ? "Locked to attached thread(s) only to save cost and stay focused. Click to allow whole-archive search."
                  : "Whole-archive search enabled alongside attached thread(s). Click to lock to attached thread(s) only."
              }
              onClick={() => setAttachedOnlyScope((prev) => !prev)}
            >
              {attachedOnlyScope ? "🔒 This thread only" : "🌐 Whole archive"}
            </button>
          )}
        </div>
      )}

      <textarea
        ref={textareaRef}
        className="aw-textarea"
        rows={isHero ? 2 : 1}
        value={prompt}
        placeholder={
          draggingOver
            ? "Drop any document or screenshot (PNG, JPG, WebP, GIF, PDF, DOCX, JSON…) to attach…"
            : "What should we work on? Ask, @ cite a source, or drop/paste a document or screenshot…"
        }
        aria-label="Workspace prompt"
        onChange={(e) => {
          setPrompt(e.target.value);
          e.target.style.height = "auto";
          e.target.style.height = `${Math.min(e.target.scrollHeight, 180)}px`;
        }}
        onPaste={(e) => {
          const items = Array.from(e.clipboardData?.items || []);
          const imageFiles = items
            .filter((item) => item.kind === "file" && item.type.startsWith("image/"))
            .map((item) => item.getAsFile())
            .filter((f): f is File => Boolean(f));
          if (imageFiles.length > 0) {
            e.preventDefault();
            void handleFilesSelected(imageFiles);
          }
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            void sendMessage();
          }
        }}
      />

      {pendingCloudSend && (
        <div
          className="aw-permission-card"
          role="dialog"
          aria-label="Confirm cloud transmission"
          style={{ marginBottom: 8, borderColor: "rgba(22, 121, 75, 0.34)", background: "var(--aw-green-dim)" }}
        >
          <div className="aw-deliverable-kicker" style={{ color: "var(--aw-green)" }}>
            Privacy Guard · Confirm Before Sending to Cloud
          </div>
          <div style={{ fontSize: 12.5, color: "var(--aw-text)", lineHeight: 1.5 }}>
            Sending <strong>{pendingCloudSend.promptChars.toLocaleString()} chars</strong>
            {pendingCloudSend.convCount > 0 ? ` + ${pendingCloudSend.convCount} attached thread(s)` : ""}
            {pendingCloudSend.fileCount > 0 ? ` + ${pendingCloudSend.fileCount} file(s)` : ""} ({pendingCloudSend.projectLabel}) to{" "}
            <code className="aw-inline-code">
              {pendingCloudSend.provider} · {pendingCloudSend.model}
            </code>
            .
          </div>
          <div style={{ fontSize: 11.5, color: "var(--aw-text-secondary)", lineHeight: 1.45 }}>
            {pendingCloudSend.provider === "openrouter" && pendingCloudSend.billed === "platform"
              ? "Managed OpenRouter call requests Zero Data Retention (zdr: true, data_collection: deny) upstream. Content still leaves this machine over HTTPS."
              : "Direct cloud API call under your selected provider's own retention and logging terms. Choose local Ollama if nothing should leave this computer."}
          </div>
          <div className="aw-deliverable-actions" style={{ marginTop: 2 }}>
            <button
              type="button"
              className="aw-btn-primary"
              onClick={() => void sendMessage(pendingCloudSend.text, true)}
            >
              Send to cloud
            </button>
            <button
              type="button"
              className="aw-btn-ghost"
              onClick={() => {
                setBilled("platform");
                setProvider("ollama");
                const ollamaMeta = modelOptions?.platform_ai?.providers.find((p) => p.provider === "ollama");
                setModel(ollamaMeta?.installed_models?.[0] || MODEL_PRESETS.ollama.defaultModel);
                setPendingCloudSend(null);
              }}
            >
              Switch to Local Ollama
            </button>
            <button
              type="button"
              className="aw-btn-ghost"
              onClick={() => setPendingCloudSend(null)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {(recordingVoice || transcribingVoice || voiceNotice) && (
        <div className={`aw-voice-banner ${recordingVoice ? "recording" : ""}`}>
          {recordingVoice ? (
            <>
              <span className="aw-voice-dot" aria-hidden="true" />
              <span>
                Recording voice note ({Math.floor(recordingSeconds / 60)}:{String(recordingSeconds % 60).padStart(2, "0")}) — click the mic button to stop &amp; transcribe
              </span>
            </>
          ) : transcribingVoice ? (
            <span>Transcribing audio…</span>
          ) : (
            <>
              <span>{voiceNotice}</span>
              <button type="button" className="aw-voice-dismiss" onClick={() => setVoiceNotice(null)} aria-label="Dismiss voice notice">
                ×
              </button>
            </>
          )}
        </div>
      )}

      <div className="aw-composer-foot">
        <div className="aw-composer-left">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".json,.jsonl,application/json,.pdf,.docx,.xlsx,.xlsm,.html,.htm,.txt,.md,.rtf,.csv,.tsv,.zip,.xml,.log,.png,.jpg,.jpeg,.webp,.gif,.mp3,.wav,.m4a,.webm,.ogg,.flac,image/*,audio/*"
            style={{ display: "none" }}
            onChange={(e) => {
              if (e.target.files?.length) {
                void handleFilesSelected(e.target.files);
                e.target.value = "";
              }
            }}
          />
          {!isHero && (
            <button
              type="button"
              className="aw-icon-btn"
              title="Upload any document, export, image, or audio file"
              disabled={uploadingFile}
              onClick={() => fileInputRef.current?.click()}
            >
              {uploadingFile ? "…" : "+"}
            </button>
          )}

          <button
            type="button"
            className={`aw-icon-btn ${openPopover === "sources" ? "open" : ""}`}
            title="Mention (@) an imported conversation or SeedBridge source"
            aria-label="Mention a source"
            data-aw-pop-trigger="sources"
            onClick={() => {
              void loadSourcesAndArtifacts();
              setOpenPopover((p) => (p === "sources" ? null : "sources"));
            }}
          >
            @
          </button>

          {!isHero && (
            <button
              type="button"
              className="aw-icon-btn"
              title="Paste notes, transcript, or external idea"
              onClick={() => setPasteOpen(true)}
            >
              <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                <path d="M5.5 2.5h5a1 1 0 0 1 1 1v1h-7v-1a1 1 0 0 1 1-1Z" />
                <path d="M4.5 3.5H3.5a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-9a1 1 0 0 0-1-1h-1" />
              </svg>
            </button>
          )}

          <button
            type="button"
            className={`aw-ctrl-pill ${openPopover === "scope" ? "open" : ""}`}
            data-aw-pop-trigger="scope"
            onClick={() => setOpenPopover((p) => (p === "scope" ? null : "scope"))}
          >
            <span>{scopeLabel}</span>
            <span style={{ opacity: 0.55 }}>▾</span>
          </button>

          <button
            type="button"
            className={`aw-ctrl-pill ${deepWorkMode ? "open" : ""}`}
            title="Run multi-step research, Python/Excel builds, and drafting in the background (up to 20 steps — keeps running if you leave the tab)"
            aria-pressed={deepWorkMode}
            onClick={() => setDeepWorkMode((v) => !v)}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <OpIcon name="compass" size={13} />
              {deepWorkMode ? "Deep Work · On" : "Deep Work"}
            </span>
          </button>

          <button
            type="button"
            className={`aw-ctrl-pill ${openPopover === "skills" || activeSkillIds.length > 0 ? "open" : ""}`}
            data-aw-pop-trigger="skills"
            title="Activate specialist Skills (UI & Web Design, Code Architect, Strategy, Custom SKILL.md)"
            onClick={() => {
              setSkillError(null);
              setOpenPopover((p) => (p === "skills" ? null : "skills"));
            }}
          >
            <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <OpIcon name="layers" size={13} />
              {activeSkillIds.length === 0
                ? "Skills"
                : activeSkillIds.length === 1
                  ? availableSkills.find((s) => s.id === activeSkillIds[0])?.name || "1 Skill"
                  : `${activeSkillIds.length} Skills`}
            </span>
            <span style={{ opacity: 0.55 }}>▾</span>
          </button>

          {/* Skills Selector & Custom SKILL.md Creator Popover */}
          {openPopover === "skills" && (
            <div className={`aw-popover ${isHero ? "aw-popover-down" : ""}`} style={{ width: 320 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <div className="aw-popover-title" style={{ margin: 0 }}>Specialist Skills</div>
                <button
                  type="button"
                  className="aw-lib-action-btn primary"
                  onClick={() => {
                    setSkillError(null);
                    setCreateSkillOpen((v) => !v);
                  }}
                >
                  {createSkillOpen ? "← Back" : "＋ New Skill"}
                </button>
              </div>
              {createSkillOpen ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <input
                    type="text"
                    className="aw-pop-input"
                    placeholder="Skill name (e.g. Grant Writer, React UI)"
                    value={newSkillName}
                    onChange={(e) => setNewSkillName(e.target.value)}
                  />
                  <input
                    type="text"
                    className="aw-pop-input"
                    placeholder="Category (Design, Engineering, Legal…)"
                    value={newSkillCategory}
                    onChange={(e) => setNewSkillCategory(e.target.value)}
                  />
                  <input
                    type="text"
                    className="aw-pop-input"
                    placeholder="Short description (optional)"
                    value={newSkillDesc}
                    onChange={(e) => setNewSkillDesc(e.target.value)}
                  />
                  <textarea
                    className="aw-canvas-editor"
                    style={{ minHeight: 96, fontSize: 12 }}
                    placeholder="Playbook instructions (SKILL.md rules the AI should follow when this skill is active)…"
                    value={newSkillInstructions}
                    onChange={(e) => setNewSkillInstructions(e.target.value)}
                  />
                  {skillError && <div style={{ fontSize: 11.5, color: "var(--aw-red)" }}>{skillError}</div>}
                  <button
                    type="button"
                    className="aw-btn-primary"
                    disabled={savingSkill}
                    onClick={() => void submitNewCustomSkill()}
                  >
                    {savingSkill ? "Saving…" : "Save & Activate Skill"}
                  </button>
                </div>
              ) : (
                <div className="aw-source-list" style={{ maxHeight: 280 }}>
                  {availableSkills.map((sk) => {
                    const active = activeSkillIds.includes(sk.id);
                    return (
                      <div key={sk.id} className={`aw-skill-item ${active ? "selected" : ""}`}>
                        <button
                          type="button"
                          className="aw-skill-toggle"
                          onClick={() => toggleSkillId(sk.id)}
                        >
                          <span className="aw-skill-head">
                            <strong style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                              <OpIcon name={sk.icon} size={13} /> {sk.name}
                            </strong>
                            <span className="aw-skill-cat">{sk.category}</span>
                          </span>
                          {sk.description && <small>{sk.description}</small>}
                        </button>
                        {!sk.builtin && (
                          <button
                            type="button"
                            className="aw-icon-btn"
                            title="Delete custom skill"
                            onClick={() => void removeCustomSkill(sk.id)}
                          >
                            ×
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* @-Source Picker Popover */}
          {openPopover === "sources" && (
            <div className={`aw-popover ${isHero ? "aw-popover-down" : ""}`}>
              <div className="aw-popover-title">Attach source from archive / SeedBridge</div>
              <input
                type="text"
                className="aw-pop-input"
                placeholder="Filter conversations…"
                value={sourceQuery}
                onChange={(e) => setSourceQuery(e.target.value)}
                autoFocus
              />
              <div className="aw-source-list">
                {filteredSources.map((src) => {
                  const already = attachedConvs.some((c) => c.conversation_id === src.conversation_id);
                  return (
                    <button
                      key={src.conversation_id}
                      type="button"
                      className={`aw-pop-option ${already ? "selected" : ""}`}
                      onClick={() => {
                        if (!already) setAttachedConvs((prev) => [...prev, src]);
                        setOpenPopover(null);
                      }}
                    >
                      <strong>{src.title}</strong>
                      <small>{src.platform || "archive"}</small>
                    </button>
                  );
                })}
                {!filteredSources.length && (
                  <div style={{ padding: "8px 6px", fontSize: 12, color: "var(--aw-text-muted)" }}>
                    No imported conversations yet. Use SeedBridge, Upload Doc, or Paste below to bring in material.
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Scope Popover */}
          {openPopover === "scope" && (
            <div className={`aw-popover ${isHero ? "aw-popover-down" : ""}`}>
              <div className="aw-popover-title">Capability scope</div>
              {[
                {
                  id: "read_only" as const,
                  name: "Read-only",
                  desc: "Search & read archive passages only. No drafts or proposals.",
                },
                {
                  id: "draft_and_propose" as const,
                  name: "Draft & Propose",
                  desc: "Draft artifacts and propose line diffs or decisions for your review.",
                },
                {
                  id: "project_sandbox" as const,
                  name: "Local Folder Sandbox",
                  desc: "Run SeedReflections Local Folder Agent inside one authorized project folder with Allow / Deny cards.",
                },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className={`aw-pop-option ${scope === opt.id ? "selected" : ""}`}
                  onClick={() => {
                    setScope(opt.id);
                    setOpenPopover(null);
                  }}
                >
                  <strong>{opt.name}</strong>
                  <small>{opt.desc}</small>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="aw-composer-right">
          {(companionEnabled || runnerId !== "builtin") && (
            <button
              type="button"
              className={`aw-ctrl-pill ${openPopover === "runtime" ? "open" : ""}`}
              data-aw-pop-trigger="runtime"
              title="SeedReflections Agent mode (Workspace Agent / Local Folder Agent)"
              onClick={() => setOpenPopover((p) => (p === "runtime" ? null : "runtime"))}
            >
              <span>{runtimeLabel}</span>
              <span style={{ opacity: 0.55 }}>▾</span>
            </button>
          )}

          <button
            type="button"
            className={`aw-ctrl-pill ${openPopover === "model" ? "open" : ""}`}
            data-aw-pop-trigger="model"
            title={
              selectedProviderReady && model
                ? `AI Model (${billed === "platform" ? "SeedReflections AI" : "My Account"} · ${model})`
                : "No AI model connected yet — click to choose a provider or add a key in Settings"
            }
            onClick={() => setOpenPopover((p) => (p === "model" ? null : "model"))}
          >
            <span>{shortModelLabel}</span>
            <span style={{ opacity: 0.55 }}>▾</span>
          </button>

          {/* Runtime Popover */}
          {openPopover === "runtime" && (
            <div className={`aw-popover aw-popover-right ${isHero ? "aw-popover-down" : ""}`}>
              <div className="aw-popover-title">SeedReflections Agent</div>
              {[
                {
                  id: "builtin" as const,
                  name: "SeedReflections Workspace Agent",
                  desc: "Archive analytics, live web, Python sandbox, diff proposals, and connected read-only tools.",
                },
                {
                  id: "seed_coder" as const,
                  name: "SeedReflections Local Folder Agent",
                  desc: "Read, edit files, and run tests in one authorized local folder with per-action Allow / Deny cards (MIT companion).",
                },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className={`aw-pop-option ${runnerId === opt.id ? "selected" : ""}`}
                  onClick={() => {
                    setRunnerId(opt.id);
                    if (opt.id === "seed_coder") {
                      setScope("project_sandbox");
                    } else if (scope === "project_sandbox") {
                      setScope("draft_and_propose");
                    }
                  }}
                >
                  <strong>{opt.name}</strong>
                  <small>{opt.desc}</small>
                </button>
              ))}
              <div style={{ fontSize: 10.5, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--aw-text-muted)", padding: "8px 6px 2px" }}>
                External MCP Engines (Archive-Draft Only)
              </div>
              {[
                {
                  id: "opencode" as const,
                  name: "OpenCode Engine (MIT)",
                  desc: "Archive-grounded reading & drafts via MCP only. Local folder coding is disabled on this adapter.",
                },
                {
                  id: "goose" as const,
                  name: "Goose Engine (Apache-2.0)",
                  desc: "Archive-grounded reading & drafts via MCP only. Local folder coding is disabled on this adapter.",
                },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className={`aw-pop-option ${runnerId === opt.id ? "selected" : ""}`}
                  onClick={() => {
                    setRunnerId(opt.id);
                    setScope("draft_and_propose");
                  }}
                >
                  <strong>{opt.name}</strong>
                  <small>{opt.desc}</small>
                </button>
              ))}

              {runnerId !== "builtin" && (
                <div style={{ borderTop: "1px solid var(--aw-border-subtle)", paddingTop: 8, display: "flex", flexDirection: "column", gap: 6 }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, fontSize: 12, color: "var(--aw-text-secondary)" }}>
                    <span>
                      {companionDevices.length
                        ? `Paired: ${companionDevices[0].name}`
                        : companionEnabled
                          ? "No local companion paired yet."
                          : "Start server with SEED_REFLECTIONS_COMPANION_ENABLED=1 to enable local pairing."}
                    </span>
                    {companionDevices.length > 0 && (
                      <button
                        type="button"
                        className="aw-lib-action-btn"
                        onClick={() => void revokeCompanionDevice(companionDevices[0].id)}
                      >
                        Disconnect
                      </button>
                    )}
                  </div>
                  {(runnerId === "seed_coder" || scope === "project_sandbox") && (
                    <div className="aw-pop-field">
                      <label>Authorized local project folder (optional override)</label>
                      <input
                        type="text"
                        className="aw-pop-input"
                        placeholder="e.g. C:\Projects\my-app"
                        value={workspacePath}
                        onChange={(e) => setWorkspacePath(e.target.value)}
                      />
                    </div>
                  )}
                  {companionEnabled && (
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="aw-btn-primary"
                        disabled={downloadingCompanion}
                        onClick={() => void downloadCompanionInstaller()}
                      >
                        {downloadingCompanion ? "Packaging…" : "Download Local Folder Agent (.zip)"}
                      </button>
                      <button type="button" className="aw-btn-ghost" onClick={() => void requestCompanionPair()}>
                        CLI Pair Code
                      </button>
                    </div>
                  )}
                  {pairCode && (
                    <div className="aw-tool-detail" style={{ whiteSpace: "pre-wrap", fontSize: 11 }}>
                      {runnerId === "seed_coder"
                        ? `One-time pair code: ${pairCode}\nUnzip SeedReflections-SeedCoder.zip and double-click Run-Companion.cmd (auto-pairs with zero API key setup).`
                        : `Pair code: ${pairCode}\npython -m scia_runtime.worker_cli run --server ${typeof window !== "undefined" ? window.location.origin : ""} --runner ${runnerId} --pair-code ${pairCode}`}
                    </div>
                  )}
                  {pairNotice && <div className="aw-alert">{pairNotice}</div>}
                </div>
              )}
              {runners.length > 0 && (
                <div style={{ fontSize: 11, color: "var(--aw-text-muted)", paddingTop: 2 }}>
                  {runners.length} registered runtimes available
                </div>
              )}
            </div>
          )}

          {/* Model Popover — Aligned to SeedReflections AI vs Own Model Account doctrine */}
          {openPopover === "model" && (
            <div className={`aw-popover aw-popover-right ${isHero ? "aw-popover-down" : ""}`} style={{ width: 340 }}>
              <div className="aw-popover-title">AI Model Source</div>
              <button
                type="button"
                className={`aw-pop-option ${billed === "platform" ? "selected" : ""}`}
                onClick={() => {
                  setBilled("platform");
                  if (modelOptions?.platform_ai?.available && modelOptions.platform_ai.default_provider) {
                    setProvider(modelOptions.platform_ai.default_provider);
                    setModel(modelOptions.platform_ai.default_model);
                  } else {
                    setProvider("");
                    setModel("");
                  }
                }}
              >
                <strong>Use SeedReflections AI</strong>
                <small>
                  {modelOptions && !modelOptions.platform_ai?.available
                    ? "Not yet active on this server — connect your own model key below to start."
                    : "Supplied by SeedReflections with plan allowances. No API key required."}
                </small>
              </button>
              <button
                type="button"
                className={`aw-pop-option ${billed === "own_key" ? "selected" : ""}`}
                onClick={() => {
                  setBilled("own_key");
                  const firstConnected = modelOptions?.own_key?.providers.find((p) => p.connected);
                  if (firstConnected) {
                    setProvider(firstConnected.provider);
                    setModel(firstConnected.models[0] || MODEL_PRESETS[firstConnected.provider]?.defaultModel || "");
                  } else if (provider === "ollama") {
                    setProvider("gemini");
                    setModel(MODEL_PRESETS.gemini.defaultModel);
                  }
                }}
              >
                <strong>Use my own model account</strong>
                <small>Uses your encrypted key from Settings. Billed by your provider; archive & work stay here.</small>
              </button>

              <div style={{ borderTop: "1px solid var(--aw-border-subtle)", paddingTop: 8, display: "flex", flexDirection: "column", gap: 8 }}>
                <div className="aw-pop-field">
                  <label>Provider</label>
                  <select
                    className="aw-pop-select"
                    value={provider || (billed === "own_key" ? "gemini" : "ollama")}
                    onChange={(e) => {
                      const next = e.target.value;
                      setProvider(next);
                      setModel(MODEL_PRESETS[next]?.defaultModel || "");
                    }}
                  >
                    {billed === "platform"
                      ? (modelOptions?.platform_ai?.providers || Object.entries(MODEL_PRESETS).map(([k, v]) => ({ provider: k, label: v.label, available: k === "ollama", models: v.models }))).map((item) => (
                          <option key={item.provider} value={item.provider}>
                            {item.label} {item.available ? "· Ready" : "· Not configured"}
                          </option>
                        ))
                      : (modelOptions?.own_key?.providers || Object.entries(MODEL_PRESETS).filter(([k]) => k !== "ollama").map(([k, v]) => ({ provider: k, label: v.label, connected: false, models: v.models }))).map((item) => (
                          <option key={item.provider} value={item.provider}>
                            {item.label} {item.connected ? "· Connected" : "· Key not added"}
                          </option>
                        ))}
                  </select>
                </div>

                <div className="aw-pop-field">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <label>Model</label>
                    {provider === "ollama" && (
                      <button
                        type="button"
                        className="aw-lib-action-btn"
                        style={{ fontSize: 11, padding: "2px 6px" }}
                        onClick={() => void refreshModelOptions(false)}
                      >
                        ↻ Refresh local
                      </button>
                    )}
                  </div>
                  {provider === "openrouter" && modelOptions?.platform_ai?.curated_models?.length ? (
                    <select
                      className="aw-pop-select"
                      value={model || "auto"}
                      onChange={(e) => setModel(e.target.value)}
                    >
                      {modelOptions.platform_ai.curated_models.map((cm) => (
                        <option key={cm.id} value={cm.id}>
                          {cm.label}
                        </option>
                      ))}
                    </select>
                  ) : provider === "ollama" ? (() => {
                    const ollamaMeta = modelOptions?.platform_ai?.providers.find((p) => p.provider === "ollama");
                    const installed = ollamaMeta?.installed_models || [];
                    const allLocal = ollamaMeta?.models || MODEL_PRESETS.ollama.models;
                    const installedSet = new Set(installed);
                    return (
                      <>
                        <select
                          className="aw-pop-select"
                          value={allLocal.includes(model) ? model : allLocal[0] || ""}
                          onChange={(e) => setModel(e.target.value)}
                        >
                          {allLocal.map((m) => (
                            <option key={m} value={m}>
                              {m} {installedSet.has(m) ? "· Installed" : "· Pull via Ollama"}
                            </option>
                          ))}
                        </select>
                        <div style={{ fontSize: 11, color: "var(--aw-text-muted)", marginTop: 4 }}>
                          {installed.length > 0
                            ? `${installed.length} local model(s) auto-detected from Ollama.`
                            : "No local Ollama models detected yet — run `ollama pull qwen4:35b-a3b` or any GGUF model, then click Refresh."}
                        </div>
                      </>
                    );
                  })() : (
                    <>
                      <input
                        type="text"
                        className="aw-pop-input"
                        value={model}
                        list="aw-model-datalist"
                        onChange={(e) => setModel(e.target.value)}
                      />
                      <datalist id="aw-model-datalist">
                        {(MODEL_PRESETS[provider]?.models || []).map((m) => (
                          <option key={m} value={m} />
                        ))}
                      </datalist>
                    </>
                  )}
                </div>

                {provider === "openrouter" && modelOptions?.platform_ai?.routing_lanes && modelOptions.platform_ai.routing_lanes.length > 0 && (
                  <div
                    style={{
                      border: "1px solid var(--aw-border-subtle)",
                      borderRadius: 8,
                      padding: "8px 10px",
                      fontSize: 11,
                      lineHeight: 1.45,
                      display: "flex",
                      flexDirection: "column",
                      gap: 4,
                      background: "var(--aw-bg-subtle, rgba(255,255,255,0.03))",
                    }}
                  >
                    <div style={{ fontWeight: 600, color: "var(--aw-text-primary)" }}>
                      Auto Task Routing {modelOptions.platform_ai.zdr_enforced ? "· Zero Data Retention" : ""}
                    </div>
                    {modelOptions.platform_ai.routing_lanes.map((ln) => (
                      <div key={ln.lane} style={{ display: "flex", justifyContent: "space-between", gap: 8, color: "var(--aw-text-secondary)" }}>
                        <span>{ln.label}</span>
                        <code style={{ fontSize: 10.5, opacity: 0.9 }}>{ln.model}</code>
                      </div>
                    ))}
                  </div>
                )}

                {billed === "own_key" && (
                  <button
                    type="button"
                    className="aw-btn-ghost"
                    style={{ width: "100%" }}
                    onClick={() => {
                      setOpenPopover(null);
                      callbacks?.onOpenSettings?.();
                    }}
                  >
                    Manage my model keys in Settings →
                  </button>
                )}

                <label
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: 8,
                    padding: "8px 10px",
                    borderRadius: 8,
                    border: "1px solid var(--aw-border-subtle)",
                    background: "var(--aw-surface)",
                    fontSize: 11.5,
                    color: "var(--aw-text)",
                    cursor: "pointer",
                  }}
                >
                  <input
                    type="checkbox"
                    checked={cloudDisclosureEnabled}
                    onChange={(e) => {
                      const next = e.target.checked;
                      setCloudDisclosureEnabled(next);
                      try {
                        localStorage.setItem("seed_cloud_disclosure_gate", next ? "1" : "0");
                      } catch {
                        // ignore
                      }
                    }}
                    style={{ marginTop: 2 }}
                  />
                  <span>
                    <strong>Privacy Guard: ask before sending to cloud</strong>
                    <span style={{ display: "block", color: "var(--aw-text-muted)", fontSize: 11, marginTop: 2 }}>
                      Shows exact payload size, destination provider, and retention tier before any non-local call.
                    </span>
                  </span>
                </label>

                {deploymentMode !== "local" && (
                  <a
                    href="/api/v2/local/download"
                    download="SeedReflections-Private-Local.zip"
                    className="aw-btn-ghost"
                    style={{ width: "100%", textAlign: "center", textDecoration: "none", display: "block" }}
                  >
                    Download Private Local Launcher (.zip)
                  </a>
                )}

                <div style={{ fontSize: 11, lineHeight: 1.45, color: "var(--aw-text-muted)" }}>
                  {modelOptions?.connection_note ||
                    "A model key runs new tasks inside SeedReflections; it does not import past chats from that provider."}
                </div>
              </div>
            </div>
          )}

          <button
            type="button"
            className={`aw-icon-btn aw-voice-corner-btn ${recordingVoice ? "recording" : ""}`}
            title={recordingVoice ? "Stop recording & transcribe" : "Record a voice note"}
            aria-label={recordingVoice ? "Stop voice recording" : "Record voice note"}
            disabled={transcribingVoice}
            onClick={() => void toggleVoiceRecording()}
          >
            <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
              <rect x="5.5" y="1.75" width="5" height="8" rx="2.5" />
              <path d="M3.25 7.75a4.75 4.75 0 0 0 9.5 0" />
              <path d="M8 12.5v2" />
              <path d="M5.75 14.5h4.5" />
            </svg>
          </button>

          {streaming ? (
            <button
              type="button"
              className="aw-send-btn stop"
              title="Stop generating"
              aria-label="Stop generating"
              onClick={() => abortRef.current?.abort()}
            >
              ■
            </button>
          ) : (
            <button
              type="button"
              className="aw-send-btn"
              title={prompt.trim() ? "Send message (Enter)" : "Type a message to send"}
              aria-label="Send message"
              disabled={!prompt.trim()}
              onClick={() => void sendMessage()}
            >
              ↑
            </button>
          )}
        </div>
      </div>
    </div>
  );

  return (
    <div
      className="aw-root"
      onDragOver={(e) => {
        e.preventDefault();
        setDraggingOver(true);
      }}
      onDragLeave={() => setDraggingOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDraggingOver(false);
        if (e.dataTransfer.files?.length) {
          void handleFilesSelected(e.dataTransfer.files);
        }
      }}
    >
      {/* Whisper-quiet top bar */}
      <div className="aw-topbar">
        <div className="aw-topbar-left">
          <button
            type="button"
            className={`aw-pill-btn ${chatsRailOpen ? "aw-active" : "aw-subtle"}`}
            title={chatsRailOpen ? "Hide saved chats sidebar" : "Show saved chats sidebar"}
            onClick={() => setChatsRailOpen((v) => !v)}
          >
            <OpIcon name="menu" size={14} />
            <span>Chats{sessions.length > 0 ? ` (${sessions.length})` : ""}</span>
          </button>
          <div className="aw-session-wrap">
            <button
              type="button"
              className="aw-pill-btn"
              data-aw-pop-trigger="sessions"
              title={sessionTitle || "Switch or start a work thread"}
              onClick={() => setOpenPopover((p) => (p === "sessions" ? null : "sessions"))}
            >
              <span className="aw-session-pill-label">
                {sessionId ? sessionTitle || `Thread ${sessionId.slice(0, 6)}` : "New thread"}
              </span>
              <span style={{ opacity: 0.55 }}>▾</span>
            </button>
            {openPopover === "sessions" && (
              <div className="aw-popover aw-popover-down" style={{ width: 320 }}>
                <div className="aw-popover-title">Active work threads</div>
                <button type="button" className="aw-pop-option" onClick={startNewSession}>
                  <strong>+ Start fresh thread</strong>
                  <small>Return to Workspace home — all prior threads stay saved privately</small>
                </button>
                {sessions.length > 0 && <div className="aw-popover-title">Resume recent</div>}
                <div className="aw-source-list">
                  {sessions.map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      className={`aw-pop-option ${s.id === sessionId ? "selected" : ""}`}
                      onClick={() => void loadSessionById(s.id)}
                    >
                      <strong>
                        {s.pinned ? "★ " : ""}
                        {s.title || `Thread ${s.id.slice(0, 6)}`}
                      </strong>
                      <small>
                        {s.turn_count ? `${s.turn_count} ${s.turn_count === 1 ? "turn" : "turns"}` : s.model_id || s.runtime_kind}
                        {s.updated_at ? ` · ${formatRelativeTime(s.updated_at)}` : ""}
                      </small>
                    </button>
                  ))}
                  {!sessions.length && (
                    <div style={{ padding: "6px 8px", fontSize: 12, color: "var(--aw-text-muted)" }}>
                      No saved work threads yet.
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {focusSeed && (
            <span className="aw-focus-chip" title={focusSeed.title}>
              <span>Focus: {focusSeed.title}</span>
              <button type="button" aria-label="Clear focus" onClick={() => setFocusSeed(null)}>
                ×
              </button>
            </span>
          )}

          {/* Isolated Project Switcher */}
          <div className="aw-session-wrap">
            <button
              type="button"
              className={`aw-pill-btn ${activeProject ? "aw-active" : ""}`}
              data-aw-pop-trigger="projects"
              title={activeProject ? `Isolated inside project "${activeProject.name}"` : "Switch into an isolated Project"}
              onClick={() => {
                void loadProjects();
                setOpenPopover((p) => (p === "projects" ? null : "projects"));
              }}
            >
              <OpIcon name="layers" size={13} />
              <span className="aw-session-pill-label">
                {activeProject ? `Project: ${activeProject.name}` : "All Workspace"}
              </span>
              <span style={{ opacity: 0.55 }}>▾</span>
            </button>
            {openPopover === "projects" && (
              <div className="aw-popover aw-popover-down" style={{ width: 320 }}>
                <div className="aw-popover-title">Isolated Project Scope</div>
                <button
                  type="button"
                  className={`aw-pop-option ${!activeProject ? "selected" : ""}`}
                  onClick={() => enterProject(null)}
                >
                  <strong>All Workspace (Full Archive)</strong>
                  <small>Search and synthesize across every imported conversation and doc</small>
                </button>
                <div className="aw-source-list">
                  {projectsList.map((p) => (
                    <button
                      key={p.project_id}
                      type="button"
                      className={`aw-pop-option ${activeProject?.project_id === p.project_id ? "selected" : ""}`}
                      onClick={() => enterProject(p)}
                    >
                      <strong>{p.name}</strong>
                      <small>
                        {Number(p.conversation_count || 0).toLocaleString()} isolated source{Number(p.conversation_count || 0) === 1 ? "" : "s"}
                        {p.instructions ? " · custom rules" : ""}
                      </small>
                    </button>
                  ))}
                  {!projectsList.length && (
                    <div style={{ padding: "6px 8px", fontSize: 12, color: "var(--aw-text-muted)" }}>
                      No isolated projects yet. Create one below to wall off a project&apos;s chats, docs, and AI rules.
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  className="aw-btn-primary"
                  style={{ width: "100%", marginTop: 6 }}
                  onClick={() => {
                    setOpenPopover(null);
                    setProjectModal("create");
                  }}
                >
                  ＋ New Isolated Project
                </button>
              </div>
            )}
          </div>
        </div>

        <div className="aw-topbar-right">
          <button
            type="button"
            className={`aw-pill-btn ${(srt1Summary?.state_version || 0) > 0 ? "aw-active" : "aw-subtle"}`}
            title="Inspect SRT1 Living Continuity State, Decisions, Seeds & Token Savings"
            onClick={() => {
              setSrt1Notice(null);
              void loadSrt1State();
              setSrt1ModalOpen(true);
            }}
          >
            <span>
              SRT1
              {(srt1Summary?.state_version || 0) > 0 ? ` v${srt1Summary?.state_version}` : ""}
              {(srt1Summary?.tokens_avoided || 0) > 0
                ? ` · ${(srt1Summary?.tokens_avoided || 0).toLocaleString()} tok saved`
                : (srt1Summary?.decisions_count || 0) > 0
                  ? ` · ${srt1Summary?.decisions_count} dec`
                  : ""}
            </span>
          </button>
          <span className={`aw-status-dot ${streaming ? "busy" : sseConnected ? "live" : ""}`} />
          <span className="aw-status-label">
            {streaming ? "Working…" : sseConnected ? "Live" : "Ready"}
          </span>
          {hasCanvasContent && (
            <button
              type="button"
              className={`aw-pill-btn ${canvasOpen ? "aw-active" : ""}`}
              onClick={() => setCanvasOpen((v) => !v)}
            >
              {canvasOpen ? "Hide canvas" : "Open canvas"}
            </button>
          )}
          {turns.length > 0 && (
            <>
              <button
                type="button"
                className="aw-pill-btn aw-subtle"
                title="Download this entire conversation as Markdown"
                onClick={downloadFullThreadMarkdown}
              >
                ↓ Export .md
              </button>
              <button type="button" className="aw-pill-btn aw-subtle" onClick={startNewSession}>
                New chat
              </button>
            </>
          )}
        </div>
      </div>

      {/* Active Isolated Project Banner */}
      {activeProject && (
        <div
          style={{
            margin: "8px 20px 0",
            padding: "8px 14px",
            borderRadius: 10,
            border: "1px solid var(--aw-border-strong)",
            background: "var(--aw-green-dim)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 10,
            flexWrap: "wrap",
            fontSize: 12.5,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <strong style={{ color: "var(--aw-text)" }}>Isolated Project · {activeProject.name}</strong>
            <span style={{ color: "var(--aw-text-secondary)" }}>
              {totalConversations.toLocaleString()} source{totalConversations === 1 ? "" : "s"} walled in
              {activeProject.instructions ? " · custom instructions active" : ""}
            </span>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <button
              type="button"
              className="aw-lib-action-btn"
              onClick={() => {
                setProjInstructionsDraft(activeProject.instructions || "");
                setProjectModal("instructions");
              }}
            >
              Instructions
            </button>
            <button
              type="button"
              className="aw-lib-action-btn primary"
              onClick={() => {
                setBulkAssignQuery(activeProject.name);
                setProjectModal("bulk_assign");
              }}
            >
              ＋ Pull matching chats
            </button>
            <button
              type="button"
              className="aw-lib-action-btn"
              onClick={() => enterProject(null)}
            >
              Exit Project
            </button>
          </div>
        </div>
      )}

      {/* Live Background Deep Work Banner */}
      {activeDeepJob && (
        <div
          style={{
            margin: "8px 20px 0",
            padding: "10px 14px",
            borderRadius: 10,
            border: "1px solid var(--aw-border-strong)",
            background: activeDeepJob.status === "failed" ? "var(--aw-red-dim)" : "var(--aw-green-dim)",
            display: "flex",
            flexDirection: "column",
            gap: 6,
            fontSize: 12.5,
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <strong style={{ color: "var(--aw-text)" }}>
                Deep Work · {activeDeepJob.status === "running" || activeDeepJob.status === "queued" ? "Running in background" : activeDeepJob.status === "completed" ? "Completed" : activeDeepJob.status === "cancelled" ? "Cancelled" : "Failed"}
              </strong>
              <span style={{ color: "var(--aw-text-secondary)" }}>
                {activeDeepJob.steps && activeDeepJob.steps.length > 0
                  ? activeDeepJob.steps[activeDeepJob.steps.length - 1].label
                  : activeDeepJob.prompt.slice(0, 72)}
                {activeDeepJob.tools && activeDeepJob.tools.length > 0 ? ` · ${activeDeepJob.tools.length} tool step(s)` : ""}
              </span>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              {(activeDeepJob.status === "queued" || activeDeepJob.status === "running") ? (
                <button
                  type="button"
                  className="aw-lib-action-btn"
                  onClick={async () => {
                    try {
                      const res = await fetch(`/api/v2/work/jobs/${encodeURIComponent(activeDeepJob.id)}/cancel`, {
                        method: "POST",
                        headers: authHeaders(),
                        credentials: "same-origin",
                      });
                      if (res.ok) {
                        const d = await res.json();
                        if (d.job) setActiveDeepJob(d.job);
                      }
                    } catch {
                      // ignore
                    }
                  }}
                >
                  Cancel
                </button>
              ) : (
                <>
                  {activeDeepJob.session_id && activeDeepJob.session_id !== sessionId && (
                    <button
                      type="button"
                      className="aw-lib-action-btn primary"
                      onClick={() => void loadSessionById(activeDeepJob.session_id)}
                    >
                      Open Thread
                    </button>
                  )}
                  <button
                    type="button"
                    className="aw-lib-action-btn"
                    onClick={() => setActiveDeepJob(null)}
                  >
                    Dismiss
                  </button>
                </>
              )}
            </div>
          </div>
          {activeDeepJob.error && (
            <div style={{ color: "var(--aw-red)", fontSize: 12 }}>{activeDeepJob.error}</div>
          )}
          {activeDeepJob.files && activeDeepJob.files.length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {activeDeepJob.files.map((f) => (
                <button
                  key={f.file_id}
                  type="button"
                  className="aw-lib-action-btn primary"
                  onClick={() =>
                    void downloadGeneratedFile({
                      file_id: f.file_id,
                      filename: f.filename,
                      mime_type: f.mime_type || "application/octet-stream",
                      size_bytes: f.size_bytes || 0,
                      download_url: f.download_url || `/api/v2/work/files/${f.file_id}`,
                    })
                  }
                >
                  Download {f.filename}
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Main Split: Collapsible Left Saved-Chats Rail + Active Thread + Slide-Open Right Canvas */}
      <div className="aw-body">
        {chatsRailOpen && (
          <aside className="aw-chats-rail" aria-label="Saved workspace conversations">
            <div className="aw-chats-rail-head">
              <span className="aw-chats-rail-title">Saved chats</span>
              <div className="aw-chats-rail-head-actions">
                <button
                  type="button"
                  className="aw-chats-new-btn"
                  title="Start a new workspace conversation"
                  onClick={startNewSession}
                >
                  ＋ New
                </button>
                <button
                  type="button"
                  className="aw-chats-close-btn"
                  title="Hide sidebar"
                  aria-label="Hide saved chats sidebar"
                  onClick={() => setChatsRailOpen(false)}
                >
                  ×
                </button>
              </div>
            </div>
            <div className="aw-chats-search-wrap">
              <input
                type="search"
                className="aw-chats-search"
                value={chatsFilter}
                onChange={(e) => setChatsFilter(e.target.value)}
                placeholder="Filter saved chats…"
                aria-label="Filter saved workspace chats"
              />
            </div>
            <div className="aw-chats-list">
              {(() => {
                const q = chatsFilter.trim().toLowerCase();
                const filtered = sessions
                  .filter((s) => {
                    if (!q) return true;
                    return (
                      (s.title || "").toLowerCase().includes(q) ||
                      (s.preview || "").toLowerCase().includes(q)
                    );
                  })
                  .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)));
                if (!filtered.length) {
                  return (
                    <div className="aw-chats-empty">
                      {sessions.length
                        ? "No saved chats match your filter."
                        : "Every conversation you run in Workspace is automatically saved right here."}
                    </div>
                  );
                }
                return filtered.map((s) => {
                  const isActive = s.id === sessionId;
                  const isRenaming = renamingSessionId === s.id;
                  return (
                    <div
                      key={s.id}
                      className={`aw-chat-row ${isActive ? "active" : ""}`}
                    >
                      {isRenaming ? (
                        <input
                          type="text"
                          className="aw-chat-rename-input"
                          value={renameDraft}
                          autoFocus
                          onChange={(e) => setRenameDraft(e.target.value)}
                          onBlur={() => void commitRenameSession(s.id)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") void commitRenameSession(s.id);
                            if (e.key === "Escape") setRenamingSessionId(null);
                          }}
                        />
                      ) : (
                        <>
                          <button
                            type="button"
                            className="aw-chat-row-main"
                            title={s.title || `Thread ${s.id.slice(0, 6)}`}
                            onClick={() => void loadSessionById(s.id)}
                          >
                            <span className="aw-chat-row-title">
                              {s.pinned ? "★ " : ""}
                              {s.title || `Thread ${s.id.slice(0, 6)}`}
                            </span>
                            <span className="aw-chat-row-meta">
                              {s.turn_count ? `${s.turn_count} ${s.turn_count === 1 ? "turn" : "turns"}` : "Saved"}
                              {s.updated_at ? ` · ${formatRelativeTime(s.updated_at)}` : ""}
                            </span>
                          </button>
                          <div className="aw-chat-row-actions">
                            <button
                              type="button"
                              className="aw-chat-act-btn"
                              title={s.pinned ? "Unpin chat" : "Pin chat"}
                              aria-label={s.pinned ? "Unpin chat" : "Pin chat"}
                              onClick={(e) => {
                                e.stopPropagation();
                                void togglePinSession(s);
                              }}
                            >
                              {s.pinned ? "★" : "☆"}
                            </button>
                            <button
                              type="button"
                              className="aw-chat-act-btn"
                              title="Rename chat"
                              aria-label="Rename chat"
                              onClick={(e) => {
                                e.stopPropagation();
                                setRenameDraft(s.title || "");
                                setRenamingSessionId(s.id);
                              }}
                            >
                              ✎
                            </button>
                            <button
                              type="button"
                              className="aw-chat-act-btn danger"
                              title="Delete chat"
                              aria-label="Delete chat"
                              onClick={(e) => {
                                e.stopPropagation();
                                void deleteSessionById(s.id);
                              }}
                            >
                              ×
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                  );
                });
              })()}
            </div>
            <div className="aw-chats-rail-foot">
              {callbacks?.onToggleMemory && (
                <button
                  type="button"
                  className="aw-chats-foot-btn"
                  onClick={() => callbacks.onToggleMemory?.()}
                >
                  <OpIcon name="layers" size={13} />
                  <span>Project memory &amp; ideas</span>
                </button>
              )}
            </div>
          </aside>
        )}
        <div className="aw-stage">
          <div className="aw-thread-scroll" ref={scrollRef} onScroll={handleThreadScroll}>
            {isHomeState ? (
              <div className="aw-playground-home">
                <div className="aw-hero-greeting">
                  <h2 className="aw-hero-title">
                    {timeGreeting()}
                    {userName ? `, ${userName}!` : "!"}
                  </h2>
                  <p className="aw-hero-sub">What SEEDS do we recover today?</p>
                </div>

                {/* Centered Generous Prompt Card */}
                <div className="aw-hero-composer-wrap">{renderComposer(true)}</div>

                {/* Clean Horizontal Row of Purposeful Workspace Action Pills */}
                <div className="aw-action-pills" role="group" aria-label="Ingest sources or open tools">
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <span className="aw-pill-dot aw-dot-blue">↑</span>
                    <span>Upload File</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => setPasteOpen(true)}
                  >
                    <span className="aw-pill-dot aw-dot-amber">≡</span>
                    <span>Paste Notes</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => {
                      setWebError(null);
                      setWebModalOpen(true);
                    }}
                  >
                    <span className="aw-pill-dot aw-dot-cyan">◎</span>
                    <span>Web Page</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => {
                      setClipperError(null);
                      setClipperModalOpen(true);
                    }}
                  >
                    <span className="aw-pill-dot aw-dot-purple"><OpIcon name="scissors" size={12} /></span>
                    <span>Clipper</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => callbacks?.onOpenSources?.("folder")}
                  >
                    <span className="aw-pill-dot aw-dot-green">⇄</span>
                    <span>SeedBridge</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => void openInlineToolsModal()}
                  >
                    <span className="aw-pill-dot aw-dot-teal">⌘</span>
                    <span>Tools</span>
                  </button>
                </div>

                {/* Inline Import Progress / Completion Banner (never wipes the Workspace!) */}
                {importBanner && (
                  <div className={`aw-import-banner ${importBanner.state}`} role="status">
                    <div className="aw-import-banner-copy">
                      <div className="aw-import-banner-title">{importBanner.title}</div>
                      <div className="aw-import-banner-detail">{importBanner.detail}</div>
                    </div>
                    <div className="aw-import-banner-actions">
                      {pendingSeedCount > 0 && callbacks?.onOpenReview && (
                        <button
                          type="button"
                          className="aw-lib-action-btn primary"
                          onClick={() => callbacks.onOpenReview?.()}
                        >
                          Review {pendingSeedCount.toLocaleString()} seeds →
                        </button>
                      )}
                      <button
                        type="button"
                        className="aw-icon-btn"
                        aria-label="Dismiss status"
                        onClick={() => setImportBanner(null)}
                      >
                        ×
                      </button>
                    </div>
                  </div>
                )}

                {/* First-Class Active Work Strip — Separate from Old Archive Imports */}
                {!libraryQuery.trim() && (
                  <section className="aw-active-work-section" aria-label="Continue your active work">
                    <div className="aw-recent-head">
                      <div className="aw-recent-title-wrap">
                        <span className="aw-recent-title">Continue Active Work</span>
                        <span className="aw-recent-count">
                          {sessions.length} active {sessions.length === 1 ? "thread" : "threads"}
                          {recentArtifacts.length > 0 ? ` · ${recentArtifacts.length} saved ${recentArtifacts.length === 1 ? "draft" : "drafts"}` : ""}
                        </span>
                      </div>
                      <div className="aw-active-work-controls">
                        <span className="aw-private-pill" title="Saved privately in your workspace to resume anytime — never used to train models">
                          Private · Never trained on
                        </span>
                        {(sessions.length > 0 || recentArtifacts.length > 0) && (
                          <div className="aw-recent-tabs">
                            <button
                              type="button"
                              className={`aw-recent-tab ${activeWorkTab === "threads" ? "active" : ""}`}
                              onClick={() => setActiveWorkTab("threads")}
                            >
                              Active Threads ({sessions.length})
                            </button>
                            <button
                              type="button"
                              className={`aw-recent-tab ${activeWorkTab === "drafts" ? "active" : ""}`}
                              onClick={() => setActiveWorkTab("drafts")}
                            >
                              Drafts &amp; Docs ({recentArtifacts.length})
                            </button>
                          </div>
                        )}
                      </div>
                    </div>

                    {sessions.length === 0 && recentArtifacts.length === 0 ? (
                      <div className="aw-active-empty-strip">
                        Every new conversation and draft you create here saves privately in this section so you can pick right back up — completely separate from your past imports below.
                      </div>
                    ) : activeWorkTab === "drafts" || (sessions.length === 0 && recentArtifacts.length > 0) ? (
                      recentArtifacts.length === 0 ? (
                        <div className="aw-active-empty-strip">
                          No saved drafts yet. Ask the Workspace to draft a plan, brief, or interactive page and it will appear here.
                        </div>
                      ) : (
                        <div className="aw-active-grid">
                          {recentArtifacts.slice(0, 6).map((art) => {
                            const artId = art.artifact_id || art.id || art.title;
                            return (
                              <article key={`aw-draft-${artId}`} className="aw-active-card">
                                <div className="aw-lib-card-top">
                                  <span className="aw-lib-chip aw-dot-purple">
                                    {(art.kind || art.type || "draft").replace("_", " ")}
                                  </span>
                                  <span className="aw-lib-date">
                                    {art.updated_at ? formatRelativeTime(art.updated_at) : `v${art.current_version || 1}`}
                                  </span>
                                </div>
                                <div className="aw-lib-card-title">{art.title || "Untitled draft"}</div>
                                <div className="aw-lib-card-excerpt">
                                  {(art.content_md || art.content || "Saved work artifact ready in Canvas.").slice(0, 150)}
                                </div>
                                <div className="aw-lib-card-actions">
                                  <span className="aw-active-meta">{art.state || art.status || "Draft"}</span>
                                  <button
                                    type="button"
                                    className="aw-lib-action-btn primary"
                                    onClick={() => void openArtifactInCanvas(art, "preview")}
                                  >
                                    Open in Canvas →
                                  </button>
                                </div>
                              </article>
                            );
                          })}
                        </div>
                      )
                    ) : (
                      <div className="aw-active-grid">
                        {sessions.slice(0, 6).map((sess) => {
                          const isRenaming = renamingSessionId === sess.id;
                          return (
                            <article key={sess.id} className={`aw-active-card ${sess.pinned ? "pinned" : ""}`}>
                              <div className="aw-lib-card-top">
                                <span className={`aw-lib-chip ${sess.pinned ? "aw-dot-green" : "aw-dot-cyan"}`}>
                                  {sess.pinned ? "Pinned Thread" : "Active Thread"}
                                </span>
                                <span className="aw-lib-date">
                                  {formatRelativeTime(sess.updated_at) || "Saved"}
                                </span>
                              </div>
                              {isRenaming ? (
                                <input
                                  type="text"
                                  className="aw-pop-input"
                                  value={renameDraft}
                                  autoFocus
                                  maxLength={100}
                                  onChange={(e) => setRenameDraft(e.target.value)}
                                  onBlur={() => void commitRenameSession(sess.id)}
                                  onKeyDown={(e) => {
                                    if (e.key === "Enter") {
                                      e.preventDefault();
                                      void commitRenameSession(sess.id);
                                    } else if (e.key === "Escape") {
                                      setRenamingSessionId(null);
                                    }
                                  }}
                                />
                              ) : (
                                <div className="aw-lib-card-title">{sess.title || `Thread ${sess.id.slice(0, 6)}`}</div>
                              )}
                              <div className="aw-lib-card-excerpt">
                                {sess.preview || "Resume this private workspace thread where you left off."}
                              </div>
                              <div className="aw-lib-card-actions">
                                <div className="aw-active-card-tools">
                                  <span className="aw-active-meta">
                                    {sess.turn_count || 0} {(sess.turn_count || 0) === 1 ? "turn" : "turns"}
                                    {sess.pending_proposals ? ` · ${sess.pending_proposals} pending` : ""}
                                  </span>
                                  <button
                                    type="button"
                                    className="aw-mini-icon-btn"
                                    title={sess.pinned ? "Unpin thread" : "Pin to top"}
                                    aria-label={sess.pinned ? "Unpin thread" : "Pin thread"}
                                    onClick={() => void togglePinSession(sess)}
                                  >
                                    <OpIcon name={sess.pinned ? "pin-on" : "pin-off"} size={13} />
                                  </button>
                                  <button
                                    type="button"
                                    className="aw-mini-icon-btn"
                                    title="Rename thread"
                                    aria-label="Rename thread"
                                    onClick={() => {
                                      setRenamingSessionId(sess.id);
                                      setRenameDraft(sess.title || "");
                                    }}
                                  >
                                    <OpIcon name="pen" size={13} />
                                  </button>
                                  <button
                                    type="button"
                                    className="aw-mini-icon-btn danger"
                                    title="Delete thread"
                                    aria-label="Delete thread"
                                    onClick={() => void deleteSessionById(sess.id)}
                                  >
                                    ×
                                  </button>
                                </div>
                                <button
                                  type="button"
                                  className="aw-lib-action-btn primary"
                                  onClick={() => void loadSessionById(sess.id)}
                                >
                                  Resume →
                                </button>
                              </div>
                            </article>
                          );
                        })}
                      </div>
                    )}
                  </section>
                )}

                {/* Personalized Conversation Starters from User's Past Archive */}
                {personalizedStarters.length > 0 && !libraryQuery.trim() && (
                  <section className="aw-starters-wrap" aria-label="Suggested next moves from your past archive">
                    <div className="aw-starters-label">Suggested next moves from your archive</div>
                    <div className="aw-starters-grid">
                      {personalizedStarters.map((st) => (
                        <button
                          key={st.id}
                          type="button"
                          className="aw-starter-chip"
                          onClick={() => {
                            if (st.source) {
                              setAttachedConvs((prev) =>
                                prev.some((c) => c.conversation_id === st.source!.conversation_id)
                                  ? prev
                                  : [...prev, st.source!],
                              );
                            }
                            if (st.seed) {
                              setFocusSeed({ seed_id: st.seed.id, title: st.seed.title });
                              if (st.seed.conversation_id) {
                                setAttachedConvs((prev) =>
                                  prev.some((c) => c.conversation_id === st.seed!.conversation_id)
                                    ? prev
                                    : [
                                        ...prev,
                                        {
                                          conversation_id: st.seed!.conversation_id!,
                                          title: st.seed!.conversation_title || st.seed!.title,
                                          platform: st.seed!.platform,
                                        },
                                      ],
                                );
                              }
                            }
                            setPrompt(st.prompt);
                            textareaRef.current?.focus();
                          }}
                        >
                          <span className="aw-starter-text">
                            <span className="aw-starter-kicker">{st.kicker}</span>
                            <span className="aw-starter-title">{st.title}</span>
                          </span>
                          <span className="aw-starter-arrow" aria-hidden="true">→</span>
                        </button>
                      ))}
                    </div>
                  </section>
                )}

                {/* Searchable Reference Library (Past Imports & Suggested Seeds) */}
                <section className="aw-recent-section" aria-label="Reference library and past imports">
                  <div className="aw-recent-head">
                    <div className="aw-recent-title-wrap">
                      <span className="aw-recent-title">
                        {activeProject ? `Project Sources · ${activeProject.name}` : "Reference Library · Past Imports"}
                      </span>
                      <span className="aw-recent-count">
                        {totalConversations.toLocaleString()} imported {totalConversations === 1 ? "chat" : "chats"}
                        {pendingSeedCount > 0 ? ` · ${pendingSeedCount.toLocaleString()} suggested seeds` : ""}
                      </span>
                    </div>
                    <div className="aw-recent-tabs">
                      {(
                        [
                          ["all", "All"],
                          ["seeds", pendingSeedCount > 0 ? `Suggested Seeds (${pendingSeedCount.toLocaleString()})` : "Suggested Seeds"],
                          ["sources", "Imported Chats"],
                          ["artifacts", "Documents"],
                        ] as Array<[RecentFilter, string]>
                      ).map(([f, label]) => (
                        <button
                          key={f}
                          type="button"
                          className={`aw-recent-tab ${recentFilter === f ? "active" : ""}`}
                          onClick={() => {
                            setRecentFilter(f);
                            setLibraryPage(0);
                          }}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Full-Library Search Bar right above the cards */}
                  <div className="aw-lib-search-row">
                    <div className="aw-lib-search-box">
                      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
                        <circle cx="6.8" cy="6.8" r="4.8" />
                        <path d="M10.6 10.6 14 14" strokeLinecap="round" />
                      </svg>
                      <input
                        type="search"
                        className="aw-lib-search-input"
                        placeholder={
                          totalConversations > 0
                            ? `Search across all ${totalConversations.toLocaleString()} conversations, seeds & documents…`
                            : "Search your Library to add anything to this Workspace…"
                        }
                        value={libraryQuery}
                        onChange={(e) => {
                          setLibraryPage(0);
                          setLibraryQuery(e.target.value);
                        }}
                        aria-label="Search entire Library from Workspace"
                      />
                      {libraryQuery && (
                        <button
                          type="button"
                          className="aw-lib-search-clear"
                          aria-label="Clear search"
                          onClick={() => {
                            setLibraryPage(0);
                            setLibraryQuery("");
                          }}
                        >
                          ×
                        </button>
                      )}
                    </div>
                    <select
                      className="aw-pill-btn"
                      aria-label="Sort Library conversations"
                      value={librarySort}
                      onChange={(e) => {
                        setLibraryPage(0);
                        setLibrarySort(e.target.value as "newest" | "title_asc" | "title_desc" | "oldest" | "platform");
                      }}
                      style={{ paddingRight: 10 }}
                    >
                      <option value="newest">Newest</option>
                      <option value="title_asc">A → Z</option>
                      <option value="title_desc">Z → A</option>
                      <option value="oldest">Oldest</option>
                      <option value="platform">Platform</option>
                    </select>
                    {totalConversations > 0 && (
                      <button
                        type="button"
                        className="aw-pill-btn"
                        disabled={cleaningTitles}
                        onClick={() => void cleanNoisyLibraryTitles()}
                        title="Replace noisy or clipped filenames with clean readable titles"
                      >
                        {cleaningTitles ? "Cleaning…" : "Clean titles"}
                      </button>
                    )}
                    {pendingSeedCount > 0 && callbacks?.onOpenReview && (
                      <button
                        type="button"
                        className="aw-pill-btn"
                        onClick={() => callbacks.onOpenReview?.()}
                        title="Open full Review inbox to approve or dismiss proposed seeds"
                      >
                        Review ({pendingSeedCount.toLocaleString()})
                      </button>
                    )}
                  </div>

                  {librarySearching ? (
                    <div style={{ padding: "24px 0", textAlign: "center", fontSize: 13, color: "var(--aw-text-muted)" }}>
                      Searching your Library…
                    </div>
                  ) : recentCards.length > 0 ? (
                    <>
                    <div className="aw-recent-grid">
                      {recentCards.map((card) => (
                        <article
                          key={card.id}
                          className={`aw-lib-card ${card.kind === "seed" ? "seed-card" : ""}`}
                        >
                          <div className="aw-lib-card-top">
                            <span className={`aw-lib-chip ${card.chipClass}`}>{card.chipLabel}</span>
                            <span className="aw-lib-date">{card.metaRight}</span>
                          </div>
                          <div className="aw-lib-card-title">{card.title}</div>
                          <div className="aw-lib-card-excerpt">{card.snippet}</div>
                          <div className="aw-lib-card-actions">
                            <button
                              type="button"
                              className="aw-lib-action-btn"
                              onClick={() => {
                                if (card.kind === "artifact" && card.artifact) {
                                  void openArtifactInCanvas(card.artifact, "preview");
                                } else if (card.kind === "source" && card.source) {
                                  void openSourceInCanvas({
                                    conversation_id: card.source.conversation_id,
                                    title: card.source.title,
                                    messages: [],
                                  });
                                } else if (card.kind === "seed" && card.seed?.conversation_id) {
                                  void openSourceInCanvas({
                                    conversation_id: card.seed.conversation_id,
                                    title: card.seed.conversation_title || card.title,
                                    messages: [],
                                  });
                                } else if (callbacks?.onOpenReview) {
                                  callbacks.onOpenReview();
                                }
                              }}
                            >
                              Read
                            </button>
                            <button
                              type="button"
                              className="aw-lib-action-btn primary"
                              onClick={() => {
                                if (card.kind === "source" && card.source) {
                                  setAttachedConvs((prev) =>
                                    prev.some((c) => c.conversation_id === card.source!.conversation_id)
                                      ? prev
                                      : [...prev, card.source!],
                                  );
                                  textareaRef.current?.focus();
                                } else if (card.kind === "seed" && card.seed) {
                                  setFocusSeed({ seed_id: card.seed.id, title: card.seed.title });
                                  if (card.seed.conversation_id) {
                                    setAttachedConvs((prev) =>
                                      prev.some((c) => c.conversation_id === card.seed!.conversation_id)
                                        ? prev
                                        : [
                                            ...prev,
                                            {
                                              conversation_id: card.seed!.conversation_id!,
                                              title: card.seed!.conversation_title || card.seed!.title,
                                              platform: card.seed!.platform,
                                            },
                                          ],
                                    );
                                  }
                                  setPrompt(`Continue developing this seed: "${card.seed.title}" — summarize what was already decided and draft the concrete next steps.`);
                                  textareaRef.current?.focus();
                                } else if (card.kind === "artifact" && card.artifact) {
                                  void openArtifactInCanvas(card.artifact, "edit");
                                  setPrompt(`Revise and expand my saved document "${card.artifact.title}".`);
                                  textareaRef.current?.focus();
                                }
                              }}
                            >
                              + Work on this
                            </button>
                            {card.kind === "source" && card.source && (
                              activeProject ? (
                                <button
                                  type="button"
                                  className="aw-lib-action-btn"
                                  title="Remove from this project (stays in your main Library)"
                                  onClick={() => void removeConvFromActiveProject(card.source!)}
                                >
                                  Remove
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="aw-lib-action-btn"
                                  title="Add this conversation or doc to an isolated Project"
                                  onClick={() => {
                                    void loadProjects();
                                    setAssigningConv(card.source!);
                                  }}
                                >
                                  + Project
                                </button>
                              )
                            )}
                          </div>
                        </article>
                      ))}
                    </div>
                    {totalLibraryPages > 1 && (
                      <div className="aw-lib-pager" role="navigation" aria-label="Browse more cards">
                        <span className="aw-lib-pager-info">
                          Showing {(libraryPage * LIBRARY_PAGE_SIZE + 1).toLocaleString()}–
                          {Math.min((libraryPage + 1) * LIBRARY_PAGE_SIZE, activeLibraryTotal).toLocaleString()} of{" "}
                          {activeLibraryTotal.toLocaleString()} · Page {libraryPage + 1} of {totalLibraryPages}
                        </span>
                        <div className="aw-lib-pager-btns">
                          <button
                            type="button"
                            className="aw-lib-action-btn"
                            disabled={libraryPage <= 0 || librarySearching}
                            onClick={() => setLibraryPage((p) => Math.max(0, p - 1))}
                          >
                            ← Prev 12
                          </button>
                          <button
                            type="button"
                            className="aw-lib-action-btn primary"
                            disabled={libraryPage + 1 >= totalLibraryPages || librarySearching}
                            onClick={() => setLibraryPage((p) => Math.min(totalLibraryPages - 1, p + 1))}
                          >
                            Next 12 →
                          </button>
                        </div>
                      </div>
                    )}
                  </>
                  ) : (
                    <div style={{ padding: "28px 16px", textAlign: "center", borderRadius: 12, border: "1px dashed var(--aw-border)", color: "var(--aw-text-muted)", fontSize: 13 }}>
                      {activeProject && !libraryQuery.trim() ? (
                        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 10 }}>
                          <div>
                            No sources assigned to <strong>{activeProject.name}</strong> yet. Pull all matching chats from your archive in one click, or click <em>+ Project</em> on any item in All Workspace.
                          </div>
                          <button
                            type="button"
                            className="aw-btn-primary"
                            disabled={projectBusy}
                            onClick={() => void runBulkAssignToActiveProject(activeProject.name)}
                          >
                            {projectBusy ? "Pulling…" : `Pull all conversations matching "${activeProject.name}"`}
                          </button>
                        </div>
                      ) : libraryQuery.trim()
                        ? `No matches found in your Library for "${libraryQuery.trim()}".`
                        : "Upload an export, paste notes, or import a web page above—your conversations and suggested seeds will appear right here."}
                    </div>
                  )}
                </section>
              </div>
            ) : (
              <div className="aw-thread-inner">
                {turns.map((turn) =>
                  turn.role === "user" ? (
                    <div key={turn.id} className="aw-turn aw-turn-user">
                      {((turn.attachedConversations?.length || 0) > 0 || (turn.attachedFiles?.length || 0) > 0) && (
                        <div className="aw-user-attachments">
                          {turn.attachedConversations?.map((c) => (
                            <span key={c.conversation_id} className="aw-attached-chip">
                              <span>@{c.title}</span>
                            </span>
                          ))}
                          {turn.attachedFiles?.map((f, idx) => (
                            <span key={`${f.filename}-${idx}`} className="aw-attached-chip">
                              {f.kind === "image" && f.data_b64 && f.mime_type ? (
                                <img
                                  className="aw-attached-thumb"
                                  src={`data:${f.mime_type};base64,${f.data_b64}`}
                                  alt={f.filename}
                                />
                              ) : (
                                <OpIcon name="paperclip" size={13} />
                              )}
                              <span>
                {f.filename}
                {f.conversation_id && f.total_chunks ? ` (${f.total_chunks} chunks · indexed)` : ""}
              </span>
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="aw-user-bubble">{turn.content}</div>
                    </div>
                  ) : (
                    <div key={turn.id} className="aw-turn aw-turn-assistant">
                      <div className="aw-assistant-header" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <span className="aw-assistant-badge">SeedReflections</span>
                        {turn.usage?.model && (
                          <span
                            title={`Answered by ${turn.usage.model}${turn.usage.provider ? ` via ${turn.usage.provider}` : ""}`}
                            style={{
                              fontSize: 11,
                              fontWeight: 500,
                              padding: "2px 8px",
                              borderRadius: 999,
                              border: "1px solid var(--aw-border)",
                              background: "var(--aw-bg-subtle, rgba(22,121,75,0.08))",
                              color: "var(--aw-text-secondary)",
                            }}
                          >
                            {formatAttributionModel(turn.usage.model)}
                            {turn.usage.lane_label ? ` · ${turn.usage.lane_label}` : ""}
                            {turn.usage.zdr ? " · ZDR" : ""}
                          </span>
                        )}
                        {turn.streaming && <span>Streaming…</span>}
                      </div>

                      {(() => {
                        const steps = turn.steps || [];
                        const plan = turn.plan || [];
                        const tools = turn.tools || [];
                        const hasActivity = steps.length > 0 || plan.length > 0 || tools.length > 0;
                        if (!hasActivity) return null;
                        const isOpen = !!expandedActivity[turn.id];
                        const activeTool = [...tools].reverse().find((t) => t.ok === undefined);
                        const lastTool = tools[tools.length - 1];
                        const activeStep = [...steps].reverse().find((s) => s.status === "in_progress");
                        const lastStep = steps[steps.length - 1];
                        const planDone = plan.filter((st) => st.status === "done").length;
                        const summaryLabel = turn.streaming
                          ? (activeTool?.label || activeTool?.tool || activeStep?.label || lastTool?.label || lastStep?.label || "Working…")
                          : tools.length > 0
                            ? `Checked ${tools.length} step${tools.length === 1 ? "" : "s"}${plan.length ? ` · ${planDone}/${plan.length} plan` : ""}`
                            : (lastStep?.label || `Completed ${steps.length} step${steps.length === 1 ? "" : "s"}`);
                        return (
                          <div className={`aw-activity-wrap ${turn.streaming ? "running" : "done"}`}>
                            <button
                              type="button"
                              className="aw-activity-toggle"
                              aria-expanded={isOpen}
                              onClick={() =>
                                setExpandedActivity((prev) => ({ ...prev, [turn.id]: !prev[turn.id] }))
                              }
                            >
                              <span className={`aw-activity-dot ${turn.streaming ? "running" : "done"}`}>
                                {turn.streaming ? "◌" : "✓"}
                              </span>
                              <span className="aw-activity-summary">{summaryLabel}</span>
                              {tools.length > 0 && turn.streaming && (
                                <span className="aw-activity-count">{tools.length}</span>
                              )}
                              <span className="aw-activity-caret">{isOpen ? "▾" : "▸"}</span>
                            </button>
                            {isOpen && (
                              <div className="aw-activity-panel">
                                {steps.length > 0 && (
                                  <div className="aw-steps">
                                    {steps.map((s) => (
                                      <div key={s.id} className={`aw-step-row ${s.status}`}>
                                        <span className={`aw-step-icon ${s.status}`}>
                                          {s.status === "done" ? "✓" : "◌"}
                                        </span>
                                        <span>{s.label}</span>
                                      </div>
                                    ))}
                                  </div>
                                )}
                                {plan.length > 0 && (
                                  <div className="aw-plan-box">
                                    <div className="aw-plan-head">
                                      <span>Execution Plan</span>
                                      <span>{planDone} / {plan.length} done</span>
                                    </div>
                                    <div className="aw-plan-list">
                                      {plan.map((st, idx) => (
                                        <div key={`${turn.id}-plan-${idx}`} className={`aw-plan-item ${st.status}`}>
                                          <span className={`aw-plan-icon ${st.status}`}>
                                            {st.status === "done" ? "✓" : st.status === "in_progress" ? "●" : "○"}
                                          </span>
                                          <span>{st.title}</span>
                                        </div>
                                      ))}
                                    </div>
                                  </div>
                                )}
                                {tools.length > 0 && (
                                  <>
                                    <div className="aw-tools-row">
                                      {tools.map((tool, idx) => {
                                        const tKey = `${turn.id}-${idx}`;
                                        return (
                                          <button
                                            key={tKey}
                                            type="button"
                                            className={`aw-tool-pill ${tool.ok === true ? "ok" : tool.ok === false ? "err" : ""}`}
                                            onClick={() =>
                                              setExpandedTools((prev) => ({ ...prev, [tKey]: !prev[tKey] }))
                                            }
                                          >
                                            <span>{tool.ok === true ? "✓" : tool.ok === false ? "!" : "…"}</span>
                                            <span>{tool.label || tool.tool}</span>
                                          </button>
                                        );
                                      })}
                                    </div>
                                    {tools.map((tool, idx) => {
                                      const tKey = `${turn.id}-${idx}`;
                                      if (!expandedTools[tKey]) return null;
                                      return (
                                        <div key={`${tKey}-detail`} className="aw-tool-detail">
                                          {`args: ${JSON.stringify(tool.args, null, 2)}`}
                                          {tool.summary ? `\n\nresult: ${tool.summary}` : ""}
                                        </div>
                                      );
                                    })}
                                  </>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })()}

                      {turn.content && <MarkdownView content={turn.content} />}
                      {turn.sources?.map(src => src.originals ?
                        <OriginalReader key={src.originals.fingerprint} source={src} latest={turn === turns[turns.length - 1]} /> : null)}
                      {turn.error && <div className="aw-alert">{turn.error}</div>}

                      {(() => {
                        const inlineHtml = extractHtmlPreview(turn.content);
                        if (!inlineHtml) return null;
                        return (
                          <div className="aw-card-row">
                            <div className="aw-deliverable-card">
                              <div className="aw-deliverable-meta">
                                <span className="aw-deliverable-kicker">Interactive HTML · Sandboxed Preview Ready</span>
                                <span className="aw-deliverable-title">Render this design live in the side Canvas</span>
                              </div>
                              <div className="aw-deliverable-actions">
                                <button
                                  type="button"
                                  className="aw-btn-primary"
                                  onClick={() => openLivePreview(inlineHtml, "Live Design Preview")}
                                >
                                  ▶ Live Preview
                                </button>
                                <button
                                  type="button"
                                  className="aw-btn-ghost"
                                  onClick={() => downloadHtmlSnippet(inlineHtml, "seedreflections-design")}
                                >
                                  Download .html
                                </button>
                              </div>
                            </div>
                          </div>
                        );
                      })()}

                      {turn.files && turn.files.length > 0 && (
                        <div className="aw-card-row">
                          {turn.files.map((file) => {
                            const kb =
                              file.size_bytes >= 1024 * 1024
                                ? `${(file.size_bytes / (1024 * 1024)).toFixed(1)} MB`
                                : file.size_bytes >= 1024
                                  ? `${(file.size_bytes / 1024).toFixed(1)} KB`
                                  : `${file.size_bytes} B`;
                            return (
                              <div key={file.file_id} className="aw-deliverable-card">
                                <div className="aw-deliverable-meta">
                                  <span className="aw-deliverable-kicker">
                                    Generated file · {kb}
                                  </span>
                                  <span className="aw-deliverable-title">{file.filename}</span>
                                </div>
                                <div className="aw-deliverable-actions">
                                  <button
                                    type="button"
                                    className="aw-btn-primary"
                                    onClick={() => void downloadGeneratedFile(file)}
                                  >
                                    ↓ Download
                                  </button>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}

                      {turn.memories && turn.memories.length > 0 && (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
                          {turn.memories.map((m) => (
                            <span
                              key={m.id}
                              style={{
                                fontSize: 11.5,
                                padding: "3px 8px",
                                borderRadius: 999,
                                border: "1px solid var(--aw-border-subtle)",
                                color: "var(--aw-text-secondary)",
                              }}
                              title={m.content}
                            >
                              Remembered: <strong>{m.note_key}</strong>
                            </span>
                          ))}
                        </div>
                      )}

                      {turn.drafts && turn.drafts.length > 0 && (
                        <div className="aw-card-row">
                          {turn.drafts.map((art) => (
                            <div key={art.artifact_id || art.id} className="aw-deliverable-card">
                              <div className="aw-deliverable-meta">
                                <span className="aw-deliverable-kicker">
                                  Draft artifact · {(art.kind || art.type || "note").replace("_", " ")}
                                </span>
                                <span className="aw-deliverable-title">{art.title}</span>
                              </div>
                              <div className="aw-deliverable-actions" style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                                <button
                                  type="button"
                                  className="aw-btn-ghost"
                                  title="Download Markdown directly without opening Canvas"
                                  onClick={() => void downloadArtifactMarkdown(art)}
                                >
                                  ↓ .md
                                </button>
                                <button
                                  type="button"
                                  className="aw-btn-ghost"
                                  title="Copy full Markdown to clipboard"
                                  onClick={() => void copyArtifactMarkdown(art)}
                                >
                                  Copy
                                </button>
                                <button
                                  type="button"
                                  className="aw-btn-ghost"
                                  title="Attach this artifact to the active chat composer"
                                  onClick={() => void attachArtifactToThread(art)}
                                >
                                  ＋ Thread
                                </button>
                                <button
                                  type="button"
                                  className="aw-btn-primary"
                                  onClick={() => void openArtifactInCanvas(art, "preview")}
                                >
                                  Open in canvas
                                </button>
                              </div>
                            </div>
                          ))}
                        </div>
                      )}

                      {turn.pendingPythonRuns && turn.pendingPythonRuns.length > 0 && (
                        <div className="aw-card-row">
                          {turn.pendingPythonRuns.map((run) => (
                            <div key={run.run_id} className="aw-deliverable-card" style={{ flexDirection: "column", alignItems: "stretch", gap: 10 }}>
                              <div className="aw-deliverable-meta">
                                <span className="aw-deliverable-kicker">
                                  Local Python Approval Required · {run.status.replace("_", " ")}
                                </span>
                                <span className="aw-deliverable-title">
                                  {run.description || "Review Python script before running on this computer"}
                                </span>
                              </div>
                              <pre
                                style={{
                                  margin: 0,
                                  padding: "10px 12px",
                                  borderRadius: 8,
                                  background: "var(--bg-surface, #f4f5f9)",
                                  border: "1px solid var(--border, #e4e6ef)",
                                  fontSize: 12,
                                  lineHeight: 1.45,
                                  overflowX: "auto",
                                  maxHeight: 260,
                                }}
                              >
                                <code>{run.code}</code>
                              </pre>
                              {run.result && (run.result.stdout || run.result.stderr || run.result.error) && (
                                <pre
                                  style={{
                                    margin: 0,
                                    padding: "8px 10px",
                                    borderRadius: 6,
                                    background: "var(--bg-raised, #eceef5)",
                                    fontSize: 11.5,
                                    overflowX: "auto",
                                    maxHeight: 180,
                                  }}
                                >
                                  {[run.result.stdout, run.result.stderr, run.result.error].filter(Boolean).join("\n")}
                                </pre>
                              )}
                              {run.status === "pending_approval" && (
                                <div className="aw-deliverable-actions">
                                  <button
                                    type="button"
                                    className="aw-btn-primary"
                                    onClick={() => void resolvePythonRun(run, "approve")}
                                  >
                                    Approve &amp; Run Locally
                                  </button>
                                  <button
                                    type="button"
                                    className="aw-btn-ghost"
                                    onClick={() => void resolvePythonRun(run, "reject")}
                                  >
                                    Reject
                                  </button>
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                      )}

                      {turn.proposals && turn.proposals.length > 0 && (
                        <div className="aw-card-row">
                          {turn.proposals.map((prop) => (
                            <div key={prop.id} className="aw-deliverable-card">
                              <div className="aw-deliverable-meta">
                                <span className="aw-deliverable-kicker">
                                  {prop.kind === "artifact_revision" ? "Proposed revision" : "Proposed decision"} · {prop.status}
                                </span>
                                <span className="aw-deliverable-title">
                                  {String(prop.payload?.summary || prop.payload?.statement || "Review proposed change")}
                                </span>
                              </div>
                              <div className="aw-deliverable-actions">
                                {prop.kind === "artifact_revision" && (
                                  <button
                                    type="button"
                                    className="aw-btn-ghost"
                                    onClick={() => void openProposalInCanvas(prop)}
                                  >
                                    Inspect diff
                                  </button>
                                )}
                                {prop.status === "pending" && (
                                  <>
                                    <button
                                      type="button"
                                      className="aw-btn-primary"
                                      onClick={() => void resolveProposal(prop.id, "accept")}
                                    >
                                      Accept
                                    </button>
                                    <button
                                      type="button"
                                      className="aw-btn-ghost"
                                      onClick={() => void resolveProposal(prop.id, "dismiss")}
                                    >
                                      Dismiss
                                    </button>
                                  </>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}

                      {turn.sources && turn.sources.length > 0 && (
                        <div className="aw-sources-bar">
                          {turn.sources.map((src) => (
                            <button
                              key={src.conversation_id}
                              type="button"
                              className="aw-source-chip"
                              title={`Inspect source: ${src.title}`}
                              onClick={() => void openSourceInCanvas(src)}
                            >
                              <OpIcon name="file" size={13} />
                              <span>{src.title}</span>
                              {src.messages?.length ? <span>· #{src.messages[0]}{src.messages.length > 1 ? " +" + (src.messages.length - 1) : ""}</span> : null}
                            </button>
                          ))}
                        </div>
                      )}

                      {!turn.streaming && turn.content && !turn.sources?.some(s => s.originals) && (
                        <div className="aw-turn-actions" role="group" aria-label="Response actions">
                          <button
                            type="button"
                            className={`aw-turn-act-btn ${copiedTurnId === turn.id ? "copied" : ""}`}
                            onClick={() => void copyTurnMarkdown(turn.id, turn.content)}
                            title="Copy response Markdown to clipboard"
                          >
                            {copiedTurnId === turn.id ? "✓ Copied" : "Copy"}
                          </button>
                          <button
                            type="button"
                            className="aw-turn-act-btn"
                            onClick={() =>
                              downloadMarkdownText(
                                turn.content,
                                deriveResponseTitle(turn.content, sessionTitle || "seedreflections-response")
                              )
                            }
                            title="Download this response as a .md file"
                          >
                            ↓ Download .md
                          </button>
                          <button
                            type="button"
                            className="aw-turn-act-btn"
                            disabled={savingArtifactTurnId === turn.id}
                            onClick={() => void saveTurnAsArtifact(turn)}
                            title="Save this response as a Work Artifact and open in Canvas"
                          >
                            {savingArtifactTurnId === turn.id ? "Saving…" : "Save as Artifact"}
                          </button>
                        </div>
                      )}

                      {turn.usage && (turn.usage.prompt_tokens > 0 || turn.usage.completion_tokens > 0 || Boolean(turn.usage.model)) && (
                        <div className="aw-turn-foot">
                          {turn.usage.model ? `${turn.usage.model} · ` : ""}
                          {turn.usage.prompt_tokens} in · {turn.usage.completion_tokens} out
                          {turn.usage.cost_usd > 0 ? ` · $${turn.usage.cost_usd.toFixed(4)}` : " · local / $0"}
                        </div>
                      )}
                    </div>
                  )
                )}

                {pendingPermissionJobs.map((job) => (
                  <div key={job.id} className="aw-permission-card">
                    <div className="aw-deliverable-kicker" style={{ color: "var(--aw-amber)" }}>
                      Local repo permission request · {job.runner_id || job.runner || "seed_coder"}
                    </div>
                    <div>
                      <strong>{job.pending_permission?.tool}</strong>{" "}
                      {job.pending_permission?.target && (
                        <code className="aw-inline-code">{job.pending_permission.target}</code>
                      )}
                    </div>
                    {job.pending_permission?.summary && (
                      <pre
                        style={{
                          fontSize: 11.5,
                          color: "var(--aw-text-secondary)",
                          background: "var(--aw-surface-subtle, rgba(15,23,42,0.04))",
                          padding: "8px 10px",
                          borderRadius: 6,
                          overflowX: "auto",
                          whiteSpace: "pre-wrap",
                          margin: "6px 0",
                          fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                        }}
                      >
                        {job.pending_permission.summary}
                      </pre>
                    )}
                    <div className="aw-deliverable-actions">
                      <button
                        type="button"
                        className="aw-btn-primary"
                        onClick={() =>
                          job.pending_permission &&
                          void decideCompanionPermission(
                            job.id,
                            job.pending_permission.request_id || job.pending_permission.id,
                            "allow",
                            job.pending_permission.generation ?? job.generation,
                          )
                        }
                      >
                        Allow once
                      </button>
                      <button
                        type="button"
                        className="aw-btn-danger"
                        onClick={() =>
                          job.pending_permission &&
                          void decideCompanionPermission(
                            job.id,
                            job.pending_permission.request_id || job.pending_permission.id,
                            "deny",
                            job.pending_permission.generation ?? job.generation,
                          )
                        }
                      >
                        Deny &amp; stop
                      </button>
                    </div>
                  </div>
                ))}

                {companionJobs
                  .filter((j) => {
                    const st = j.state || j.status;
                    return (st === "queued" || st === "running") && !j.pending_permission;
                  })
                  .slice(0, 2)
                  .map((job) => (
                    <div key={`active-${job.id}`} className="aw-permission-card" style={{ borderColor: "var(--aw-border-subtle)" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                        <div className="aw-deliverable-kicker" style={{ color: "var(--aw-green, #16794b)", margin: 0 }}>
                          {job.state === "running" ? "SeedCoder running locally" : "Queued for paired computer"} · {job.id.slice(0, 8)}
                        </div>
                        <button
                          type="button"
                          className="aw-lib-action-btn"
                          onClick={() => void cancelCompanionJob(job.id)}
                        >
                          Cancel
                        </button>
                      </div>
                      {job.recent_steps && job.recent_steps.length > 0 && (
                        <div style={{ fontSize: 12, color: "var(--aw-text-secondary)", marginTop: 4 }}>
                          Latest: {job.recent_steps[job.recent_steps.length - 1].step}
                        </div>
                      )}
                    </div>
                  ))}
              </div>
            )}
          </div>

          {!isHomeState && isScrolledUp && (
            <button
              type="button"
              className="aw-jump-bottom"
              onClick={jumpToBottom}
            >
              ↓ Jump to latest
            </button>
          )}

          {/* Bottom Composer (only shown once conversation starts; Home state uses centered Hero Composer) */}
          {!isHomeState && <div className="aw-composer-shell">{renderComposer(false)}</div>}
        </div>

        {/* Slide-Open Right Canvas (CLOSED by default) */}
        {canvasOpen && (
          <aside className="aw-canvas" aria-label="Deliverable and source canvas">
            <div className="aw-canvas-head">
              <span className="aw-canvas-title">
                {canvasTab === "source"
                  ? canvasSource?.title || "Source evidence"
                  : canvasTab === "live"
                    ? canvasLiveTitle || canvasArtifact?.title || "Live preview"
                    : canvasArtifact?.title || "Deliverable canvas"}
              </span>
              <button
                type="button"
                className="aw-icon-btn"
                title="Close canvas"
                aria-label="Close canvas"
                onClick={() => setCanvasOpen(false)}
              >
                ×
              </button>
            </div>

            <div className="aw-canvas-tabs" role="tablist">
              {(["live", "preview", "edit", "diff", "source"] as CanvasTab[]).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  role="tab"
                  aria-selected={canvasTab === tab}
                  className={`aw-canvas-tab ${canvasTab === tab ? "active" : ""}`}
                  onClick={() => setCanvasTab(tab)}
                >
                  {tab === "live"
                    ? "▶ Live"
                    : tab === "preview"
                      ? "Preview"
                      : tab === "edit"
                        ? "Edit"
                        : tab === "diff"
                          ? "Diff"
                          : "Source"}
                </button>
              ))}
            </div>

            <div className="aw-canvas-body">
              {canvasConflict && <div className="aw-alert" style={{ marginBottom: 10 }}>{canvasConflict}</div>}
              {canvasNotice && <div className="aw-alert info" style={{ marginBottom: 10 }}>{canvasNotice}</div>}

              {canvasTab === "live" &&
                (() => {
                  const effectiveHtml =
                    canvasLiveHtml || extractHtmlPreview(canvasEditDraft || canvasArtifact?.content_md || canvasArtifact?.content || "");
                  if (!effectiveHtml) {
                    return (
                      <div style={{ color: "var(--aw-text-muted)", fontSize: 13, lineHeight: 1.55 }}>
                        No interactive HTML design loaded yet. Activate the <strong>UI &amp; Web Design</strong> skill in the composer and ask SeedReflections to design a landing page, dashboard, or interactive tool—it will render live right here inside a secure sandbox.
                      </div>
                    );
                  }
                  return (
                    <div className="aw-live-wrap">
                      <div className="aw-live-bar">
                        <div style={{ display: "flex", gap: 6 }}>
                          <button
                            type="button"
                            className={`aw-lib-action-btn ${liveViewport === "desktop" ? "primary" : ""}`}
                            onClick={() => setLiveViewport("desktop")}
                          >
                            Desktop
                          </button>
                          <button
                            type="button"
                            className={`aw-lib-action-btn ${liveViewport === "mobile" ? "primary" : ""}`}
                            onClick={() => setLiveViewport("mobile")}
                          >
                            Mobile
                          </button>
                        </div>
                        <button
                          type="button"
                          className="aw-lib-action-btn"
                          onClick={() => downloadHtmlSnippet(effectiveHtml, canvasLiveTitle || canvasArtifact?.title || "preview")}
                        >
                          Download .html
                        </button>
                      </div>
                      <div className="aw-live-frame-host">
                        <iframe
                          title="SeedReflections sandboxed live preview"
                          sandbox="allow-scripts"
                          srcDoc={effectiveHtml}
                          className={`aw-live-iframe ${liveViewport === "mobile" ? "mobile" : ""}`}
                        />
                      </div>
                    </div>
                  );
                })()}

              {canvasTab === "preview" &&
                (canvasArtifact ? (
                  <MarkdownView content={canvasArtifact.content_md || canvasArtifact.content || ""} />
                ) : (
                  <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                    Click any document card or draft to preview it here.
                  </div>
                ))}

              {canvasTab === "edit" &&
                (canvasArtifact ? (
                  <textarea
                    className="aw-canvas-editor"
                    value={canvasEditDraft}
                    onChange={(e) => setCanvasEditDraft(e.target.value)}
                    aria-label="Edit artifact markdown"
                  />
                ) : (
                  <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>No document loaded to edit yet.</div>
                ))}

              {canvasTab === "diff" &&
                (canvasProposal?.diff_text ? (
                  <div className="aw-diff">
                    {canvasProposal.diff_text.split("\n").map((line, i) => {
                      const cls =
                        line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")
                          ? "hunk"
                          : line.startsWith("+")
                            ? "add"
                            : line.startsWith("-")
                              ? "del"
                              : "";
                      return (
                        <div key={i} className={`aw-diff-line ${cls}`}>
                          {line || " "}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                    Select a revision proposal to inspect its unified line-by-line diff.
                  </div>
                ))}

              {canvasTab === "source" &&
                (canvasSource ? (
                  canvasSource.loading ? (
                    <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>Loading original conversation…</div>
                  ) : (
                    <>
                      {canvasSource.citedOrdinals.length > 0 && (
                        <div style={{ position: "sticky", top: 0, zIndex: 2, background: "var(--aw-bg, #111827)", padding: 8 }}>
                          <label>Jump to citation{" "}
                            <select value={sourceTarget ?? ""} onChange={ev => setSourceTarget(Number(ev.target.value))}>
                              {canvasSource.citedOrdinals.map(n => <option key={n} value={n}>#{n}</option>)}
                            </select>
                          </label>
                          <button type="button" className="aw-pill-btn"
                            onClick={() => targetMessage.current?.scrollIntoView({block: "start"})}>Show passage</button>
                          {!canvasSource.messages.some(m => m.ordinal === sourceTarget) &&
                            <div role="status">Cited message unavailable in this conversation view.</div>}
                        </div>
                      )}
                      {(canvasSource.attachments?.length || 0) > 0 && (
                        <div
                          style={{
                            marginBottom: 12,
                            padding: "10px 12px",
                            borderRadius: 10,
                            border: "1px solid var(--aw-border)",
                            background: "var(--aw-surface)",
                          }}
                        >
                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
                            <strong style={{ fontSize: 12 }}>Thread Work Package</strong>
                            <span
                              style={{
                                fontSize: 11,
                                fontWeight: 600,
                                padding: "2px 8px",
                                borderRadius: 999,
                                background: canvasSource.attachment_coverage?.complete ? "rgba(16,185,129,0.16)" : "rgba(245,158,11,0.18)",
                                color: canvasSource.attachment_coverage?.complete ? "#10b981" : "#f59e0b",
                              }}
                            >
                              {canvasSource.attachment_coverage?.label || `${canvasSource.attachments?.length || 0} files`}
                            </span>
                          </div>
                          <div style={{ maxHeight: 190, overflowY: "auto", display: "flex", flexDirection: "column", gap: 6 }}>
                            {(canvasSource.attachments || []).map((att) => {
                              const isTextOnlyBinary = att.status === "inline_text_recovered" && att.kind !== "artifact" && att.kind !== "pasted_doc";
                              const badgeLabel =
                                att.status === "recovered_bytes"
                                  ? "Original preserved"
                                  : att.status === "inline_text_recovered"
                                    ? isTextOnlyBinary
                                      ? "Text only · original missing"
                                      : att.kind === "artifact"
                                        ? "Artifact preserved"
                                        : "Pasted text"
                                    : "Missing bytes";
                              const badgeOk = att.status === "recovered_bytes" || (att.status === "inline_text_recovered" && !isTextOnlyBinary);
                              return (
                                <div
                                  key={att.id}
                                  style={{
                                    display: "flex",
                                    alignItems: "center",
                                    justifyContent: "space-between",
                                    gap: 8,
                                    padding: "6px 8px",
                                    borderRadius: 8,
                                    border: "1px solid var(--aw-border)",
                                    fontSize: 12,
                                  }}
                                >
                                  <div style={{ minWidth: 0, flex: 1 }}>
                                    <div style={{ fontWeight: 600, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }} title={att.filename}>
                                      {att.direction === "generated" ? "✦ " : "📎 "}
                                      {att.filename}
                                    </div>
                                    <div style={{ fontSize: 11, color: "var(--aw-text-muted)" }}>
                                      {att.direction === "generated" ? "AI-Created" : att.direction === "pasted" ? "Pasted" : "Uploaded"}
                                      {att.message_ordinal != null && att.message_ordinal >= 0 ? ` · Turn #${att.message_ordinal + 1}` : ""}
                                      {att.version_label ? ` · ${att.version_label}` : ""}
                                    </div>
                                  </div>
                                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                                    <span
                                      style={{
                                        fontSize: 10,
                                        fontWeight: 600,
                                        padding: "2px 6px",
                                        borderRadius: 999,
                                        background: badgeOk ? "rgba(16,185,129,0.16)" : "rgba(245,158,11,0.18)",
                                        color: badgeOk ? "#10b981" : "#f59e0b",
                                      }}
                                    >
                                      {badgeLabel}
                                    </span>
                                    {att.downloadable && (
                                      <button
                                        type="button"
                                        className="aw-btn-ghost"
                                        style={{ padding: "3px 8px", fontSize: 11 }}
                                        onClick={() => void downloadWorkspaceAttachment(canvasSource.conversation_id, att)}
                                      >
                                        {isTextOnlyBinary ? "Download text" : "Download"}
                                      </button>
                                    )}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      )}
                      {canvasSource.messages.length ? (
                        canvasSource.messages.map((m) => {
                          const isCited = canvasSource.citedOrdinals.includes(m.ordinal);
                          return (
                            <div key={m.ordinal} ref={m.ordinal === sourceTarget ? targetMessage : undefined} style={{ scrollMarginTop: 76 }} className={`aw-source-msg ${isCited ? "cited" : ""}`}>
                              <div className="aw-source-msg-head">
                                <span>#{m.ordinal} · {m.role}</span>
                                {isCited && <span style={{ color: "var(--aw-cyan)" }}>Cited</span>}
                              </div>
                              <div style={{ fontSize: 13, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                                {m.content}
                              </div>
                              {(m.attachments?.length || 0) > 0 && (
                                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
                                  {(m.attachments || []).map((att) => (
                                    <button
                                      key={att.id}
                                      type="button"
                                      disabled={!att.downloadable}
                                      onClick={() => att.downloadable && void downloadWorkspaceAttachment(canvasSource.conversation_id, att)}
                                      style={{
                                        display: "inline-flex",
                                        alignItems: "center",
                                        gap: 4,
                                        padding: "3px 8px",
                                        borderRadius: 999,
                                        border: `1px solid ${att.downloadable ? "var(--aw-border)" : "rgba(245,158,11,0.45)"}`,
                                        background: att.downloadable ? "var(--aw-surface)" : "rgba(245,158,11,0.14)",
                                        color: "var(--aw-text)",
                                        fontSize: 11,
                                        cursor: att.downloadable ? "pointer" : "default",
                                      }}
                                      title={att.downloadable ? "Click to download" : "Missing bytes — recover in Library"}
                                    >
                                      <span>{att.direction === "generated" ? "✦" : "📎"}</span>
                                      <span>{att.filename}</span>
                                      {!att.downloadable && <span style={{ color: "#f59e0b", fontWeight: 600 }}>· Missing</span>}
                                    </button>
                                  ))}
                                </div>
                              )}
                            </div>
                          );
                        })
                      ) : (
                        <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                          Original messages could not be loaded for this conversation.
                        </div>
                      )}
                    </>
                  )
                ) : (
                  <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                    Click any cited source chip or imported conversation to inspect verbatim messages and attached files here.
                  </div>
                ))}
            </div>

            {(canvasArtifact || (canvasTab === "diff" && canvasProposal?.status === "pending")) && (
              <div className="aw-canvas-foot">
                {canvasTab === "edit" && canvasArtifact ? (
                  <>
                    <span style={{ fontSize: 12, color: "var(--aw-text-muted)" }}>
                      v{canvasArtifact.current_version || 1}
                    </span>
                    <button
                      type="button"
                      className="aw-btn-primary"
                      disabled={savingCanvas}
                      onClick={() => void saveCanvasArtifact()}
                    >
                      {savingCanvas ? "Saving…" : "Save version"}
                    </button>
                  </>
                ) : canvasTab === "diff" && canvasProposal?.status === "pending" ? (
                  <>
                    <span style={{ fontSize: 12, color: "var(--aw-text-muted)" }}>Human review required</span>
                    <div className="aw-deliverable-actions">
                      <button
                        type="button"
                        className="aw-btn-ghost"
                        onClick={() => void resolveProposal(canvasProposal.id, "dismiss")}
                      >
                        Dismiss
                      </button>
                      <button
                        type="button"
                        className="aw-btn-primary"
                        onClick={() => void resolveProposal(canvasProposal.id, "accept")}
                      >
                        Apply revision
                      </button>
                    </div>
                  </>
                ) : canvasArtifact ? (
                  <div style={{ display: "flex", flexDirection: "column", gap: 8, width: "100%" }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                      <span style={{ fontSize: 12, color: "var(--aw-text-muted)" }}>
                        {canvasArtifact.signature_state === "signed_valid"
                          ? "✓ Signed"
                          : canvasArtifact.signature_state === "signed_then_edited"
                            ? "Edited since signing"
                            : "Unsigned draft"}
                      </span>
                      <select
                        aria-label="Assign artifact to project"
                        value={canvasArtifact.project_id || ""}
                        onChange={(e) => void assignArtifactToProject(canvasArtifact, e.target.value)}
                        style={{
                          fontSize: 12,
                          padding: "4px 8px",
                          borderRadius: 8,
                          border: "1px solid var(--aw-border)",
                          background: "var(--aw-surface)",
                          color: "var(--aw-text)",
                          maxWidth: 190,
                        }}
                      >
                        <option value="">＋ Add to Project…</option>
                        {projectsList.map((p) => {
                          const pidVal = p.project_id || p.id || "";
                          return (
                            <option key={pidVal} value={pidVal}>
                              Project: {p.name}
                            </option>
                          );
                        })}
                      </select>
                    </div>
                    <div className="aw-deliverable-actions" style={{ display: "flex", flexWrap: "wrap", gap: 6, justifyContent: "flex-end" }}>
                      <button
                        type="button"
                        className="aw-btn-ghost"
                        title="Attach this artifact to the current chat composer"
                        onClick={() => void attachArtifactToThread(canvasArtifact)}
                      >
                        ＋ Thread
                      </button>
                      <button
                        type="button"
                        className="aw-btn-ghost"
                        onClick={() => void copyArtifactMarkdown(canvasArtifact)}
                      >
                        Copy
                      </button>
                      <button type="button" className="aw-btn-ghost" onClick={exportCanvasMarkdown}>
                        Export MD
                      </button>
                      <button type="button" className="aw-btn-ghost" onClick={() => void signCanvasArtifact()}>
                        Sign
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>
            )}
          </aside>
        )}
      </div>

      {/* Inline Paste Notes / Idea Modal */}
      {pasteOpen && (
        <div className="aw-modal-backdrop" onClick={() => setPasteOpen(false)}>
          <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>Paste notes, transcript, or external idea</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setPasteOpen(false)}>
                ×
              </button>
            </div>
            <div className="aw-pop-field">
              <label>Title (optional)</label>
              <input
                type="text"
                className="aw-pop-input"
                placeholder="e.g. Product strategy notes from Claude"
                value={pasteTitle}
                onChange={(e) => setPasteTitle(e.target.value)}
              />
            </div>
            <div className="aw-pop-field">
              <label>Content</label>
              <textarea
                className="aw-canvas-editor"
                style={{ minHeight: 170 }}
                placeholder="Paste any conversation, rough idea, document excerpt, or specification…"
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                autoFocus
              />
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button type="button" className="aw-btn-ghost" onClick={() => setPasteOpen(false)}>
                Cancel
              </button>
              <button
                type="button"
                className="aw-btn-primary"
                disabled={!pasteText.trim()}
                onClick={attachPastedNote}
              >
                Attach to prompt
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Inline Web Page Importer Modal */}
      {clipperModalOpen && (
        <div className="aw-modal-backdrop" onClick={() => !clipperBusy && setClipperModalOpen(false)}>
          <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>Browser Clipper v0.8.2 (Auto-Download Files &amp; ChatGPT Tree)</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setClipperModalOpen(false)}>
                ×
              </button>
            </div>
            <div style={{ fontSize: 12.5, color: "var(--aw-text-muted)", lineHeight: 1.5, marginBottom: 12 }}>
              Capture 100% of any open <strong>ChatGPT, Claude, Gemini, DeepSeek, Perplexity, or Grok</strong> thread —
              including lazy-loaded &amp; virtualized chats — as clean Markdown. Save directly to SeedReflections, copy
              Markdown, or download <code>.md</code>. Runs only when you click (zero background tracking).
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 14 }}>
              <a
                href="/api/v2/extension/download"
                download="seedreflections-browser-clipper-v0.8.2.zip"
                className="aw-btn-primary"
                style={{ textDecoration: "none", display: "inline-flex", alignItems: "center" }}
              >
                ↓ Download Extension v0.8.2 (.zip)
              </a>
              <button
                type="button"
                className="aw-btn-secondary"
                disabled={clipperBusy}
                onClick={() => void createInlineClipperToken()}
              >
                {clipperBusy ? "Creating token…" : clipperToken ? "Create Another Token" : "Create Clipper Token"}
              </button>
            </div>
            {clipperError && (
              <div style={{ color: "var(--aw-danger, #f87171)", fontSize: 12.5, marginBottom: 10 }}>{clipperError}</div>
            )}
            {clipperToken && (
              <div
                style={{
                  background: "rgba(63, 185, 80, 0.1)",
                  border: "1px solid rgba(63, 185, 80, 0.35)",
                  borderRadius: 10,
                  padding: "10px 12px",
                  marginBottom: 14,
                  fontSize: 12.5,
                }}
              >
                <div style={{ fontWeight: 700, color: "var(--aw-green)", marginBottom: 6 }}>
                  Clipper Token Created (shown once — paste into the extension popup):
                </div>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <input
                    type="text"
                    readOnly
                    value={clipperToken}
                    className="aw-pop-input"
                    style={{ flex: 1, fontFamily: "monospace", fontSize: 12 }}
                    onFocus={(e) => e.currentTarget.select()}
                  />
                  <button
                    type="button"
                    className="aw-btn-secondary"
                    onClick={() => {
                      void navigator.clipboard.writeText(clipperToken);
                      setClipperCopied(true);
                    }}
                  >
                    {clipperCopied ? "Copied ✓" : "Copy"}
                  </button>
                </div>
              </div>
            )}
            <ol
              style={{
                margin: 0,
                paddingLeft: 18,
                display: "grid",
                gap: 6,
                fontSize: 12,
                color: "var(--aw-text-muted)",
                lineHeight: 1.5,
              }}
            >
              <li>
                Download &amp; unzip <code>seedreflections-browser-clipper-v0.8.2.zip</code>.
              </li>
              <li>
                In Chrome or Edge open <code>chrome://extensions</code> → enable <strong>Developer mode</strong> →{" "}
                <strong>Load unpacked</strong> → pick the unzipped folder.
              </li>
              <li>
                Pin <strong>SeedReflections Capture</strong>, paste your token with{" "}
                <code>{window.location.origin}</code>, and click <strong>Capture full thread (100%)</strong> on any AI
                chat.
              </li>
            </ol>
            <div className="aw-modal-actions" style={{ marginTop: 14 }}>
              <button type="button" className="aw-btn-secondary" onClick={() => setClipperModalOpen(false)}>
                Close
              </button>
            </div>
          </div>
        </div>
      )}

      {webModalOpen && (() => {
        const privateProvider = detectPrivateAiChatProvider(webUrl);
        return (
          <div className="aw-modal-backdrop" onClick={() => !webImporting && setWebModalOpen(false)}>
            <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
              <div className="aw-modal-head">
                <h3>Import a public web page</h3>
                <button type="button" className="aw-icon-btn" disabled={webImporting} onClick={() => setWebModalOpen(false)}>
                  ×
                </button>
              </div>
              <div className="aw-pop-field">
                <label>Public web page or PDF URL</label>
                <input
                  type="url"
                  className="aw-pop-input"
                  placeholder="https://example.com/article"
                  value={webUrl}
                  onChange={(e) => {
                    setWebUrl(e.target.value);
                    setWebError(null);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && webUrl.trim() && !webImporting && !privateProvider) {
                      e.preventDefault();
                      void submitInlineWebImport();
                    }
                  }}
                  autoFocus
                />
              </div>
              {privateProvider && (
                <div
                  style={{
                    borderRadius: 10,
                    border: "1px solid rgba(227, 169, 74, 0.45)",
                    background: "rgba(227, 169, 74, 0.1)",
                    padding: "11px 13px",
                    fontSize: 12.5,
                    lineHeight: 1.5,
                    color: "var(--aw-text)",
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                  }}
                >
                  <div>
                    <strong>Private {privateProvider} conversation detected.</strong> This link requires your browser login, so a server fetch cannot read it. Capture it directly from your active {privateProvider} tab in 1 click with the <strong>SeedReflections Browser Clipper</strong>, or drop the text into <strong>Paste Notes</strong>.
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                    <button
                      type="button"
                      className="aw-lib-action-btn primary"
                      onClick={() => {
                        setWebModalOpen(false);
                        setWebUrl("");
                        setPasteOpen(true);
                      }}
                    >
                      Switch to Paste Notes
                    </button>
                    <a
                      href="/api/v2/extension/download"
                      download="seedreflections-browser-clipper.zip"
                      className="aw-lib-action-btn"
                      style={{ textDecoration: "none" }}
                    >
                      ↓ Download Browser Clipper (.zip)
                    </a>
                    <button
                      type="button"
                      className="aw-lib-action-btn"
                      onClick={() => {
                        setWebModalOpen(false);
                        setClipperError(null);
                        setClipperModalOpen(true);
                      }}
                    >
                      Clipper Setup →
                    </button>
                  </div>
                </div>
              )}
              {webError && !privateProvider && (
                <div style={{ color: "var(--aw-danger, #f87171)", fontSize: 12.5, marginBottom: 4 }}>{webError}</div>
              )}
              {!privateProvider && (
                <div style={{ fontSize: 11.5, color: "var(--aw-text-muted)", lineHeight: 1.45 }}>
                  Works with public articles, docs, and PDFs. To clip a private ChatGPT, Claude, or Gemini tab in 1 click,{" "}
                  <a
                    href="/api/v2/extension/download"
                    download="seedreflections-browser-clipper.zip"
                    style={{ color: "var(--aw-green)", textDecoration: "underline" }}
                  >
                    download the Browser Clipper (.zip)
                  </a>
                  .
                </div>
              )}
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
                <button type="button" className="aw-btn-ghost" disabled={webImporting} onClick={() => setWebModalOpen(false)}>
                  Cancel
                </button>
                <button
                  type="button"
                  className="aw-btn-primary"
                  disabled={!webUrl.trim() || webImporting || Boolean(privateProvider)}
                  onClick={() => void submitInlineWebImport()}
                >
                  {webImporting ? "Importing…" : "Import page"}
                </button>
              </div>
            </div>
          </div>
        );
      })()}

      {/* Inline Tools Drawer / Modal */}
      {toolsModalOpen && (
        <div className="aw-modal-backdrop" onClick={() => setToolsModalOpen(false)}>
          <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>Workspace Tools</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setToolsModalOpen(false)}>
                ×
              </button>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--aw-text-muted)", margin: "0 0 12px" }}>
              Connect read-only external tools and MCP servers once, then let your Workspace partner inspect live repositories, calendars, and Drive files with full source attribution.
            </p>
            {connectorNotice && (
              <div
                style={{
                  fontSize: 12.5,
                  padding: "8px 10px",
                  borderRadius: 8,
                  marginBottom: 10,
                  border: `1px solid ${connectorNotice.kind === "ok" ? "rgba(22, 121, 75, 0.3)" : "rgba(220, 38, 38, 0.3)"}`,
                  background: connectorNotice.kind === "ok" ? "rgba(22, 121, 75, 0.08)" : "rgba(220, 38, 38, 0.08)",
                  color: connectorNotice.kind === "ok" ? "var(--aw-green, #16794b)" : "var(--aw-danger, #dc2626)",
                }}
              >
                {connectorNotice.text}
              </div>
            )}
            {toolsLoading ? (
              <div style={{ padding: "16px 0", fontSize: 13, color: "var(--aw-text-muted)" }}>Loading tools…</div>
            ) : toolsError ? (
              <div style={{ padding: "10px 0", fontSize: 13, color: "var(--aw-danger, #dc2626)" }}>{toolsError}</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10, maxHeight: 360, overflowY: "auto", marginBottom: 14 }}>
                {liveConnectors.length > 0 && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--aw-text-muted)" }}>
                      Live Read-Only Tools
                    </div>
                    {liveConnectors.map((conn) => {
                      const isConnected = conn.status === "connected";
                      const isAuthReady = conn.status === "authorization_required";
                      const isBusy = connectorBusyId === conn.provider_id;
                      const isGitHub = conn.provider_id === "github";
                      return (
                        <div
                          key={conn.provider_id}
                          style={{
                            display: "flex",
                            flexDirection: "column",
                            gap: 8,
                            padding: "10px 12px",
                            borderRadius: 10,
                            border: "1px solid var(--aw-border)",
                            background: "var(--aw-surface-2, #f8fafc)",
                          }}
                        >
                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
                            <div style={{ minWidth: 0 }}>
                              <div style={{ fontSize: 13.5, fontWeight: 600 }}>{conn.display_name}</div>
                              <div style={{ fontSize: 12, color: "var(--aw-text-muted)", marginTop: 2 }}>{conn.detail}</div>
                            </div>
                            <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                              <span
                                style={{
                                  fontSize: 11.5,
                                  fontWeight: 600,
                                  padding: "3px 8px",
                                  borderRadius: 999,
                                  whiteSpace: "nowrap",
                                  border: `1px solid ${isConnected ? "rgba(22, 121, 75, 0.35)" : "var(--aw-border)"}`,
                                  background: isConnected ? "rgba(22, 121, 75, 0.08)" : "transparent",
                                  color: isConnected ? "var(--aw-green, #16794b)" : "var(--aw-text-muted)",
                                }}
                              >
                                {isConnected ? "Connected" : isAuthReady ? "Ready" : isGitHub ? "PAT ready" : "OAuth setup"}
                              </span>
                              {isConnected ? (
                                <button
                                  type="button"
                                  className="aw-btn-ghost"
                                  disabled={isBusy}
                                  style={{ fontSize: 11.5, padding: "4px 8px" }}
                                  onClick={() => void disconnectLiveConnector(conn.provider_id)}
                                >
                                  {isBusy ? "Removing…" : "Disconnect"}
                                </button>
                              ) : isAuthReady ? (
                                <button
                                  type="button"
                                  className="aw-btn-primary"
                                  disabled={isBusy}
                                  style={{ fontSize: 11.5, padding: "4px 10px" }}
                                  onClick={() => void startOAuthConnector(conn.provider_id)}
                                >
                                  {isBusy ? "Opening…" : "Authorize"}
                                </button>
                              ) : null}
                            </div>
                          </div>
                          {isGitHub && !isConnected && (
                            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                              <input
                                type="password"
                                autoComplete="off"
                                value={githubPatInput}
                                onChange={(e) => setGithubPatInput(e.target.value)}
                                placeholder="Paste read-only GitHub PAT (ghp_… or github_pat_…)"
                                style={{
                                  flex: 1,
                                  minWidth: 0,
                                  fontSize: 12,
                                  padding: "6px 9px",
                                  borderRadius: 8,
                                  border: "1px solid var(--aw-border)",
                                  background: "var(--aw-surface, #ffffff)",
                                  color: "var(--aw-text)",
                                }}
                              />
                              <button
                                type="button"
                                className="aw-btn-primary"
                                disabled={isBusy || githubPatInput.trim().length < 10}
                                style={{ fontSize: 12, padding: "6px 10px", whiteSpace: "nowrap" }}
                                onClick={() => void connectGitHubWithPat()}
                              >
                                {isBusy ? "Verifying…" : "Connect"}
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
                {workspaceTools.length > 0 && (
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", color: "var(--aw-text-muted)" }}>
                      MCP &amp; Workspace Integrations
                    </div>
                    {workspaceTools.map((tool) => {
                      const isConnected = Boolean(tool.connected || tool.status === "connected");
                      const statusLabel =
                        tool.status && tool.status.startsWith("MCP")
                          ? tool.status
                          : isConnected
                            ? "Connected"
                            : tool.configured === false
                              ? "Needs setup"
                              : tool.status || "Available";
                      return (
                        <div
                          key={tool.id}
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: 10,
                            padding: "10px 12px",
                            borderRadius: 10,
                            border: "1px solid var(--aw-border)",
                            background: "var(--aw-surface-2, rgba(255,255,255,0.03))",
                          }}
                        >
                          <div style={{ minWidth: 0 }}>
                            <div style={{ fontSize: 13.5, fontWeight: 600 }}>{tool.name}</div>
                            {tool.description && (
                              <div style={{ fontSize: 12, color: "var(--aw-text-muted)", marginTop: 2 }}>{tool.description}</div>
                            )}
                          </div>
                          <span
                            style={{
                              fontSize: 11.5,
                              fontWeight: 600,
                              padding: "3px 8px",
                              borderRadius: 999,
                              whiteSpace: "nowrap",
                              border: "1px solid var(--aw-border)",
                              color: isConnected ? "var(--aw-green, #16794b)" : "var(--aw-text-muted)",
                            }}
                          >
                            {statusLabel}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
                {liveConnectors.length === 0 && workspaceTools.length === 0 && (
                  <div style={{ padding: "12px 0", fontSize: 13, color: "var(--aw-text-muted)" }}>
                    No external tools connected yet. Open Tools to configure GitHub, Google Drive, Google Calendar, or MCP integrations.
                  </div>
                )}
              </div>
            )}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <button type="button" className="aw-btn-ghost" onClick={() => setToolsModalOpen(false)}>
                Close
              </button>
              <button
                type="button"
                className="aw-btn-primary"
                onClick={() => {
                  setToolsModalOpen(false);
                  callbacks?.onOpenTools?.();
                }}
              >
                Manage Tools →
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Create Isolated Project Modal */}
      {projectModal === "create" && (
        <div className="aw-modal-backdrop" onClick={() => !projectBusy && setProjectModal(null)}>
          <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>New Isolated Project</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setProjectModal(null)}>×</button>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--aw-text-muted)", margin: "0 0 12px" }}>
              Everything inside this project — archive search, AI working memory, work threads, and standing rules — is strictly isolated from the rest of your archive.
            </p>
            <div style={{ display: "flex", flexDirection: "column", gap: 10, marginBottom: 14 }}>
              <input
                type="text"
                className="aw-pop-input"
                placeholder="Project name (e.g. SCIA MIKH Factory, LegalTrigger, ATMOSPHYRE)"
                value={newProjName}
                onChange={(e) => {
                  const v = e.target.value;
                  setNewProjName(v);
                  if (!newProjMatchQuery || newProjMatchQuery === newProjName) setNewProjMatchQuery(v);
                }}
              />
              <input
                type="text"
                className="aw-pop-input"
                placeholder="Short description / goal (optional)"
                value={newProjDesc}
                onChange={(e) => setNewProjDesc(e.target.value)}
              />
              <input
                type="text"
                className="aw-pop-input"
                placeholder="Auto-pull matching chats by keyword (optional, e.g. SCIA)"
                value={newProjMatchQuery}
                onChange={(e) => setNewProjMatchQuery(e.target.value)}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button type="button" className="aw-btn-ghost" disabled={projectBusy} onClick={() => setProjectModal(null)}>Cancel</button>
              <button type="button" className="aw-btn-primary" disabled={!newProjName.trim() || projectBusy} onClick={() => void submitCreateIsolatedProject()}>
                {projectBusy ? "Creating…" : "Create & Enter Project"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Project Custom Instructions Modal */}
      {projectModal === "instructions" && activeProject && (
        <div className="aw-modal-backdrop" onClick={() => !projectBusy && setProjectModal(null)}>
          <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>Project Instructions · {activeProject.name}</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setProjectModal(null)}>×</button>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--aw-text-muted)", margin: "0 0 10px" }}>
              Standing rules, coding conventions, tone, or architecture constraints that apply strictly inside this project.
            </p>
            <textarea
              className="aw-canvas-editor"
              style={{ minHeight: 150, marginBottom: 12 }}
              placeholder="e.g. Always follow our 79-section SCIA MIKH architecture, write production-grade Python/TypeScript, and cite exact specs..."
              value={projInstructionsDraft}
              onChange={(e) => setProjInstructionsDraft(e.target.value)}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button type="button" className="aw-btn-ghost" disabled={projectBusy} onClick={() => setProjectModal(null)}>Cancel</button>
              <button type="button" className="aw-btn-primary" disabled={projectBusy} onClick={() => void saveActiveProjectInstructions()}>
                {projectBusy ? "Saving…" : "Save Instructions"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Bulk Assign Matching Archive Sources to Active Project Modal */}
      {projectModal === "bulk_assign" && activeProject && (
        <div className="aw-modal-backdrop" onClick={() => !projectBusy && setProjectModal(null)}>
          <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>Pull Matching Sources into {activeProject.name}</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setProjectModal(null)}>×</button>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--aw-text-muted)", margin: "0 0 10px" }}>
              Enter a keyword (like <strong>SCIA</strong>, <strong>MIKH</strong>, or <strong>ATMOSPHYRE</strong>) to assign every matching conversation and Antigravity doc from your archive into this isolated project.
            </p>
            <input
              type="text"
              className="aw-pop-input"
              style={{ marginBottom: 14 }}
              placeholder="Keyword to match across your full archive…"
              value={bulkAssignQuery}
              onChange={(e) => setBulkAssignQuery(e.target.value)}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button type="button" className="aw-btn-ghost" disabled={projectBusy} onClick={() => setProjectModal(null)}>Cancel</button>
              <button type="button" className="aw-btn-primary" disabled={!bulkAssignQuery.trim() || projectBusy} onClick={() => void runBulkAssignToActiveProject()}>
                {projectBusy ? "Assigning…" : "Assign Matching Sources"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* SRT1 Living Continuity State & Context-Economy Modal */}
      {srt1ModalOpen && (
        <div className="aw-modal-backdrop" onClick={() => !srt1Busy && setSrt1ModalOpen(false)}>
          <div className="aw-modal" style={{ maxWidth: 640, maxHeight: "84vh", overflowY: "auto" }} onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>SRT1 Living Continuity State {srt1Summary?.state_version ? `· v${srt1Summary.state_version}` : ""}</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setSrt1ModalOpen(false)}>×</button>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--aw-text-muted)", margin: "0 0 12px" }}>
              Maintains authoritative intent, governing decisions, corrections, constraints, unresolved issues, and emergent seeds so the AI stays in continuity without re-reading full transcripts.
            </p>
            {srt1Notice && (
              <div style={{ marginBottom: 10, padding: "8px 10px", borderRadius: 8, background: "var(--aw-green-dim)", color: "var(--aw-green)", fontSize: 12.5 }}>
                {srt1Notice}
              </div>
            )}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 8, marginBottom: 14 }}>
              <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)", background: "var(--aw-surface)" }}>
                <div style={{ fontSize: 11, color: "var(--aw-text-muted)" }}>Tokens Saved</div>
                <strong style={{ fontSize: 15, color: "var(--aw-green)" }}>{(srt1Summary?.tokens_avoided || 0).toLocaleString()}</strong>
              </div>
              <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)", background: "var(--aw-surface)" }}>
                <div style={{ fontSize: 11, color: "var(--aw-text-muted)" }}>Decisions</div>
                <strong style={{ fontSize: 15 }}>{srt1Summary?.decisions_count || 0}</strong>
              </div>
              <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)", background: "var(--aw-surface)" }}>
                <div style={{ fontSize: 11, color: "var(--aw-text-muted)" }}>Corrections</div>
                <strong style={{ fontSize: 15 }}>{srt1Summary?.corrections_count || 0}</strong>
              </div>
              <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)", background: "var(--aw-surface)" }}>
                <div style={{ fontSize: 11, color: "var(--aw-text-muted)" }}>Seeds / Open</div>
                <strong style={{ fontSize: 15 }}>{srt1Summary?.seeds_count || 0} / {srt1Summary?.unresolved_count || 0}</strong>
              </div>
            </div>

            {srt1Detail?.state && (() => {
              const st = srt1Detail.state as {
                active_intent?: string | { text?: string } | null;
                originating_intent?: string | { text?: string } | null;
                current_focus?: string | { text?: string } | null;
                continuation_point?: string | { text?: string; summary?: string } | null;
                governing_decisions?: Array<{ item_id: string; text?: string; content?: { text?: string } }>;
                applicable_corrections?: Array<{ item_id: string; text?: string; content?: { text?: string } }>;
                active_constraints?: Array<{ item_id: string; text?: string; content?: { text?: string } }>;
                unresolved_items?: Array<{ item_id: string; text?: string; content?: { text?: string } }>;
                reasoning_traces?: Array<{
                  item_id: string;
                  text?: string;
                  detail?: {
                    rationale?: string;
                    alternatives_rejected?: string[];
                    assumptions?: string[];
                    next_line_of_thought?: string;
                  };
                }>;
                seeds?: Array<{ item_id: string; text?: string; content?: { text?: string }; status?: string }>;
              };
              const textOf = (x: unknown): string => {
                if (!x) return "";
                if (typeof x === "string") return x;
                if (typeof x === "object") {
                  const obj = x as { text?: string; summary?: string; content?: { text?: string } };
                  return obj.text || obj.summary || obj.content?.text || "";
                }
                return String(x);
              };
              const activeIntentText = textOf(st.active_intent) || textOf(st.originating_intent);
              const contPointText = textOf(st.continuation_point);
              return (
                <div style={{ display: "flex", flexDirection: "column", gap: 10, fontSize: 12.5 }}>
                  {activeIntentText && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-text-muted)", marginBottom: 4 }}>Active Intent</div>
                      <div>{activeIntentText}</div>
                      {contPointText && (
                        <div style={{ marginTop: 4, fontSize: 11.5, color: "var(--aw-text-secondary)" }}>
                          <strong>Next:</strong> {contPointText}
                        </div>
                      )}
                    </div>
                  )}

                  {(st.governing_decisions || []).length > 0 && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-text-muted)", marginBottom: 4 }}>Governing Decisions</div>
                      {(st.governing_decisions || []).map((d) => (
                        <div key={d.item_id} style={{ padding: "3px 0", borderBottom: "1px solid var(--aw-border-subtle)" }}>• {textOf(d)}</div>
                      ))}
                    </div>
                  )}

                  {(st.applicable_corrections || []).length > 0 && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-amber)", marginBottom: 4 }}>Active Corrections</div>
                      {(st.applicable_corrections || []).map((c) => (
                        <div key={c.item_id} style={{ padding: "3px 0" }}>• {textOf(c)}</div>
                      ))}
                    </div>
                  )}

                  {(st.active_constraints || []).length > 0 && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-text-muted)", marginBottom: 4 }}>Constraints</div>
                      {(st.active_constraints || []).map((c) => (
                        <div key={c.item_id} style={{ padding: "3px 0" }}>• {textOf(c)}</div>
                      ))}
                    </div>
                  )}

                  {(st.unresolved_items || []).length > 0 && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-text-muted)", marginBottom: 4 }}>Unresolved Items</div>
                      {(st.unresolved_items || []).map((u) => (
                        <div key={u.item_id} style={{ padding: "3px 0" }}>• {textOf(u)}</div>
                      ))}
                    </div>
                  )}

                  {(st.reasoning_traces || []).length > 0 && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-text-muted)", marginBottom: 6 }}>
                        Prior AI Thought-Process Continuity
                      </div>
                      {(st.reasoning_traces || []).map((rt) => (
                        <div key={rt.item_id} style={{ padding: "5px 0", borderBottom: "1px solid var(--aw-border-subtle)" }}>
                          <div><strong>Why:</strong> {textOf(rt)}</div>
                          {(rt.detail?.alternatives_rejected || []).length > 0 && (
                            <div style={{ fontSize: 11.5, color: "var(--aw-text-secondary)", marginTop: 2 }}>
                              <strong>Ruled out:</strong> {(rt.detail?.alternatives_rejected || []).join(" · ")}
                            </div>
                          )}
                          {(rt.detail?.assumptions || []).length > 0 && (
                            <div style={{ fontSize: 11.5, color: "var(--aw-text-secondary)", marginTop: 2 }}>
                              <strong>Assumed:</strong> {(rt.detail?.assumptions || []).join(" · ")}
                            </div>
                          )}
                          {rt.detail?.next_line_of_thought && (
                            <div style={{ fontSize: 11.5, color: "var(--aw-green)", marginTop: 2 }}>
                              <strong>Next line of thought:</strong> {rt.detail.next_line_of_thought}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {(st.seeds || []).length > 0 && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-border)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-green)", marginBottom: 6 }}>Captured Seeds</div>
                      {(st.seeds || []).map((sd) => {
                        const label = textOf(sd);
                        return (
                          <div key={sd.item_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, padding: "4px 0" }}>
                            <span>• {label}</span>
                            <button
                              type="button"
                              className="aw-turn-act-btn"
                              disabled={srt1Busy}
                              onClick={() => void handleSrt1ReclaimSeed(sd.item_id, label)}
                            >
                              Reclaim
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {(srt1Detail.pending_clarifications || []).length > 0 && (
                    <div style={{ padding: "8px 10px", borderRadius: 8, border: "1px solid var(--aw-amber)" }}>
                      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--aw-amber)", marginBottom: 6 }}>Pending Clarifications</div>
                      {srt1Detail.pending_clarifications.map((cl) => (
                        <div key={cl.clarification_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, padding: "4px 0" }}>
                          <span>{cl.reason || "Confirm continuity update"}</span>
                          <div style={{ display: "flex", gap: 6 }}>
                            <button type="button" className="aw-btn-primary" disabled={srt1Busy} onClick={() => void handleSrt1Clarification(cl.clarification_id, true)}>Confirm</button>
                            <button type="button" className="aw-btn-ghost" disabled={srt1Busy} onClick={() => void handleSrt1Clarification(cl.clarification_id, false)}>Reject</button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}

                  {!activeIntentText && !(st.governing_decisions || []).length && !(st.seeds || []).length && (
                    <div style={{ padding: "12px", borderRadius: 8, background: "var(--aw-surface)", color: "var(--aw-text-muted)" }}>
                      SRT1 is armed and listening on this stream. As you talk (or use explicit markers like <code>INTENT:</code>, <code>DECISION:</code>, <code>SEED:</code>), SRT1 builds your Living Continuity State automatically.
                    </div>
                  )}
                </div>
              );
            })()}

            <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginTop: 14 }}>
              <button type="button" className="aw-btn-ghost" disabled={srt1Busy} onClick={() => void handleSrt1Checkpoint()}>
                {srt1Busy ? "Working…" : "Save Checkpoint Snapshot"}
              </button>
              <button type="button" className="aw-btn-primary" onClick={() => setSrt1ModalOpen(false)}>Close</button>
            </div>
          </div>
        </div>
      )}

      {/* 1-Click Assign Single Conversation / Doc to a Project Modal */}
      {assigningConv && (
        <div className="aw-modal-backdrop" onClick={() => setAssigningConv(null)}>
          <div className="aw-modal" onClick={(e) => e.stopPropagation()}>
            <div className="aw-modal-head">
              <h3>Add to Project</h3>
              <button type="button" className="aw-icon-btn" onClick={() => setAssigningConv(null)}>×</button>
            </div>
            <p style={{ fontSize: 12.5, color: "var(--aw-text-muted)", margin: "0 0 10px" }}>
              Choose which isolated project should include <strong>{assigningConv.title}</strong>:
            </p>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 240, overflowY: "auto", marginBottom: 12 }}>
              {projectsList.map((p) => (
                <button
                  key={p.project_id}
                  type="button"
                  className="aw-pop-option"
                  onClick={() => void assignSingleConvToProject(assigningConv, p)}
                >
                  <strong>{p.name}</strong>
                  <small>{Number(p.conversation_count || 0).toLocaleString()} sources</small>
                </button>
              ))}
              {!projectsList.length && (
                <div style={{ fontSize: 12.5, color: "var(--aw-text-muted)", padding: "8px 0" }}>
                  No projects created yet. Create one first!
                </div>
              )}
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
              <button type="button" className="aw-btn-ghost" onClick={() => setAssigningConv(null)}>Cancel</button>
              <button
                type="button"
                className="aw-btn-primary"
                onClick={() => {
                  const hint = assigningConv.title.split(/\s+/).slice(0, 3).join(" ");
                  setAssigningConv(null);
                  setNewProjName(hint);
                  setNewProjMatchQuery("");
                  setProjectModal("create");
                }}
              >
                ＋ New Project
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
