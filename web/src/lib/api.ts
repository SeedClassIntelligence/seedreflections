/**
 * Typed API & SSE streaming client for SeedReflections FastAPI v2 Control Plane.
 * Uses a single GET /api/v2/session bootstrap to avoid unauthenticated 401 bursts.
 */

export interface SessionInfo {
  authenticated: boolean;
  user_id: string | null;
  workspace_id: string | null;
  role: string | null;
  mode: string;
  plan_tier: string;
  email: string | null;
  name: string | null;
}

export interface Capabilities {
  product_version: number;
  runtime: string;
  mode: string;
  local_first: boolean;
  hosted_archive_ingestion: boolean;
  billing: boolean;
  teams: boolean;
  external_ai: boolean;
  companion: boolean;
  streaming_sse: boolean;
}

export interface SessionBootstrap {
  session: SessionInfo;
  capabilities: Capabilities;
}

export interface RunnerSpec {
  id: string;
  display_name: string;
  license: string;
  execution_location: string;
  allowed_scopes: string[];
  default_scope: string;
  supports_streaming: boolean;
  requires_device_pairing: boolean;
}

export interface ConversationSummary {
  id: string;
  workspace_id: string;
  title: string;
  snippet: string;
  created_at: string;
  depth: number;
  platform: string;
  coverage_status: string;
}

export interface MessageRecord {
  id: string;
  ordinal: number;
  role: string;
  content: string;
  created_at?: string;
}

export interface CandidateRecord {
  id: string;
  conversation_id: string;
  conversation_title?: string;
  platform?: string;
  message_ordinal?: number;
  kind: string;
  title: string;
  interpretation: string;
  excerpt: string;
  extraction_method: string;
  status: string;
  created_at: string;
}

export interface ReviewEventRecord {
  id: string;
  actor_id: string;
  action: string;
  previous_status: string;
  new_status: string;
  note: string;
  created_at: string;
}

export interface ArtifactRecord {
  id: string;
  kind: string;
  title: string;
  state: string;
  current_version: number;
  created_by: string;
  content_md: string;
  content_sha256: string;
  evidence_manifest: Array<{ conversation_id?: string; title?: string; messages?: number[] }>;
  signature_id: string | null;
  certificate_url: string | null;
  signature_state: "unsigned" | "signed_valid" | "signed_then_edited";
}

export interface WorkProposal {
  id: string;
  kind: "artifact_revision" | "decision";
  base_version: number | null;
  status: "pending" | "accepted" | "dismissed";
  payload: Record<string, any>;
  evidence_refs: Array<{ conversation_id?: string; title?: string; messages?: number[] }>;
  created_at: string;
}

export interface WorkTurn {
  id: string;
  ordinal: number;
  role: "user" | "assistant";
  content: string;
  tool_trace: Array<{ tool: string; args: Record<string, any>; ok: boolean }>;
  cited_sources: Array<{ conversation_id: string; title: string; messages: number[] }>;
}

export interface WorkSessionSummary {
  id: string;
  runtime_kind: string;
  model_id: string;
  created_at: string;
  updated_at: string;
}

export interface DecisionRecord {
  id: string;
  statement: string;
  rationale: string;
  status: string;
  origin: string;
  accepted_by: string;
  accepted_at: string;
}

export interface OverviewResponse {
  workspace_id: string;
  conversations: number;
  messages: number;
  unreadable_conversations: number;
  pending_candidates: number;
  accepted_candidates: number;
  source_coverage: Array<{
    platform: string;
    conversations: number;
    messages: number;
    unreadable: number;
    analyzed: number;
  }>;
}

export interface CompanionJob {
  id: string;
  device_id: string;
  conversation_id: string;
  prompt: string;
  runner: string;
  capability_scope: string;
  state: string;
  generation: number;
  draft_text: string | null;
  source_message: number | null;
  artifact_id: string | null;
  error: string | null;
}

export interface PermissionCardEvent {
  job_id: string;
  generation: number;
  request_id: string;
  tool: string;
  target: string;
  summary: string;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function authHeaders(): Record<string, string> {
  const token =
    window.localStorage.getItem("seedreflections_access_token") ||
    window.localStorage.getItem("sr_access_token") ||
    window.localStorage.getItem("scia_session_token") ||
    window.localStorage.getItem("seedreflections_token") ||
    "";
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...authHeaders(),
    ...(init.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
    ...(init.headers as Record<string, string> | undefined),
  };
  const resp = await fetch(path, { ...init, headers, credentials: "same-origin" });
  const text = await resp.text();
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    throw new ApiError(resp.status, data?.detail || data?.error || `HTTP ${resp.status}`);
  }
  return data as T;
}

export const api = {
  bootstrapSession: () => requestJson<SessionBootstrap>("/api/v2/session"),
  listRunners: () => requestJson<{ runners: RunnerSpec[] }>("/api/v2/runners"),
  getOverview: () => requestJson<OverviewResponse>("/api/v2/overview"),
  listDecisions: () => requestJson<{ decisions: DecisionRecord[] }>("/api/v2/decisions"),

  listConversations: (q = "", limit = 100, offset = 0) =>
    requestJson<{ conversations: ConversationSummary[]; total: number; has_more: boolean }>(
      `/api/v2/conversations?q=${encodeURIComponent(q)}&limit=${limit}&offset=${offset}`
    ),
  getConversation: (id: string) =>
    requestJson<{ conversation: ConversationSummary; messages: MessageRecord[] }>(`/api/v2/conversations/${encodeURIComponent(id)}`),

  uploadJsonExport: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return requestJson<{ job_id: string; status: string }>("/api/v2/imports/json", { method: "POST", body: form });
  },
  getImportJob: (jobId: string) => requestJson<any>(`/api/v2/imports/jobs/${encodeURIComponent(jobId)}`),

  listCandidates: (status = "pending", limit = 100, offset = 0) =>
    requestJson<{ candidates: CandidateRecord[]; total: number; has_more: boolean }>(
      `/api/v2/candidates?status=${encodeURIComponent(status)}&limit=${limit}&offset=${offset}`
    ),
  analyzeArchive: () => requestJson<any>("/api/v2/candidates/analyze", { method: "POST" }),
  reviewCandidate: (id: string, action: string, note = "") =>
    requestJson<{ candidate: CandidateRecord }>(`/api/v2/candidates/${encodeURIComponent(id)}/review`, {
      method: "POST",
      body: JSON.stringify({ action, note }),
    }),
  candidateHistory: (id: string) =>
    requestJson<{ events: ReviewEventRecord[] }>(`/api/v2/candidates/${encodeURIComponent(id)}/history`),
  generateRelationships: () => requestJson<{ created: number }>("/api/v2/relationships/generate", { method: "POST" }),

  createArtifact: (body: { kind: string; title: string; content_md: string }) =>
    requestJson<{ artifact: ArtifactRecord }>("/api/v2/artifacts", { method: "POST", body: JSON.stringify(body) }),
  getArtifact: (id: string) => requestJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(id)}`),
  updateArtifact: (id: string, body: { title: string; content_md: string }) =>
    requestJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  listWorkSessions: () => requestJson<{ sessions: WorkSessionSummary[] }>("/api/v2/work/sessions"),
  getWorkSession: (id: string) =>
    requestJson<{ session: WorkSessionSummary; turns: WorkTurn[]; proposals: WorkProposal[] }>(
      `/api/v2/work/sessions/${encodeURIComponent(id)}`
    ),
  resolveProposal: (id: string, action: "accept" | "dismiss") =>
    requestJson<{ proposal: WorkProposal; artifact: ArtifactRecord | null; decision: DecisionRecord | null }>(
      `/api/v2/work/proposals/${encodeURIComponent(id)}/resolve`,
      { method: "POST", body: JSON.stringify({ action }) }
    ),

  decideCompanionPermission: (jobId: string, requestId: string, behavior: "allow" | "deny", expectedGeneration: number) =>
    requestJson<{ job: CompanionJob }>(`/api/v2/companion/jobs/${encodeURIComponent(jobId)}/permission`, {
      method: "POST",
      body: JSON.stringify({ request_id: requestId, behavior, expected_generation: expectedGeneration }),
    }),
  saveCompanionDraft: (jobId: string) =>
    requestJson<{ artifact: ArtifactRecord; job: CompanionJob }>(
      `/api/v2/companion/jobs/${encodeURIComponent(jobId)}/save-draft`,
      { method: "POST" }
    ),
};

export interface StreamCallbacks {
  onSession?: (sessionId: string) => void;
  onDelta?: (text: string) => void;
  onToolCall?: (ev: { id: string; tool: string; args: Record<string, any> }) => void;
  onToolResult?: (ev: { id: string; tool: string; ok: boolean }) => void;
  onDraftCreated?: (artifact: ArtifactRecord) => void;
  onProposalCreated?: (proposal: WorkProposal) => void;
  onDone?: (payload: any) => void;
  onError?: (detail: string) => void;
}

export async function streamWorkTurn(
  body: {
    prompt: string;
    session_id?: string | null;
    provider: string;
    model: string;
    billed: "platform" | "own_key";
    tool_mode: "read_only" | "draft_and_propose";
    /** SeedFlow pre-model filter; the server applies "executive" when omitted. */
    seedflow?: "off" | "lean" | "standard" | "native" | "executive" | "examined";
  },
  cb: StreamCallbacks
): Promise<void> {
  const resp = await fetch("/api/v2/work/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(body),
  });
  if (!resp.ok || !resp.body) {
    const errText = await resp.text();
    cb.onError?.(errText || `HTTP ${resp.status}`);
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let currentEvent = "message";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      if (line.startsWith("event:")) {
        currentEvent = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        const raw = line.slice(5).trim();
        if (!raw) continue;
        try {
          const payload = JSON.parse(raw);
          if (currentEvent === "session") cb.onSession?.(payload.session_id);
          else if (currentEvent === "delta") cb.onDelta?.(payload.text || "");
          else if (currentEvent === "tool_call") cb.onToolCall?.(payload);
          else if (currentEvent === "tool_result") cb.onToolResult?.(payload);
          else if (currentEvent === "draft_created") cb.onDraftCreated?.(payload.artifact);
          else if (currentEvent === "proposal_created") cb.onProposalCreated?.(payload.proposal);
          else if (currentEvent === "done") cb.onDone?.(payload);
          else if (currentEvent === "error") cb.onError?.(payload.detail || "Model error");
        } catch {
          // ignore malformed SSE chunk
        }
        currentEvent = "message";
      }
    }
  }
}
