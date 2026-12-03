import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MarkdownView } from "../components/MarkdownView";

export interface WorkspaceHostCallbacks {
  onOpenSources?: (tab?: string) => void;
  onArtifactSaved?: () => void;
  onToggleMemory?: () => void;
  onOpenTools?: () => void;
  onOpenSettings?: () => void;
}

export interface WorkspaceBridgeHandle {
  setFocusSeed: (seed: { seed_id: string; title: string } | null) => void;
  attachConversation: (conv: { conversation_id: string; title: string; platform?: string }) => void;
  openArtifact: (artifactId: string) => void;
  clearSession: () => void;
  reloadSources: () => void;
}

interface AttachedFile {
  filename: string;
  kind: string;
  mime_type?: string;
  data_b64?: string;
  bytes: number;
  preview: string;
  text: string;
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
  args: Record<string, unknown>;
  ok?: boolean;
  summary?: string;
}

interface CitedSource {
  conversation_id: string;
  title: string;
  messages: number[];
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

interface ThreadTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  attachedConversations?: AttachedConversation[];
  attachedFiles?: AttachedFile[];
  steps?: StepItem[];
  tools?: ToolTraceItem[];
  sources?: CitedSource[];
  drafts?: ArtifactRecord[];
  proposals?: ProposalRecord[];
  usage?: { prompt_tokens: number; completion_tokens: number; cost_usd: number };
  error?: string;
  streaming?: boolean;
}

interface SessionSummary {
  id: string;
  runtime_kind: string;
  model_id: string;
  updated_at: string;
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
  prompt: string;
  runner_id?: string;
  pending_permission?: {
    id: string;
    tool: string;
    target?: string;
    summary?: string;
    scope?: string;
  } | null;
}

interface SourceMessage {
  ordinal: number;
  role: string;
  content: string;
  created_at?: string;
}

interface CanvasSourceView {
  conversation_id: string;
  title: string;
  citedOrdinals: number[];
  messages: SourceMessage[];
  loading: boolean;
}

interface ModelOptionsCatalog {
  platform_ai: {
    label: string;
    available: boolean;
    cloud_configured: boolean;
    default_provider: string;
    default_model: string;
    providers: Array<{
      provider: string;
      label: string;
      available: boolean;
      models: string[];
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
  connection_note: string;
}

interface ContinuityExcerpt {
  ordinal: number;
  role: string;
  excerpt: string;
  conversation_id?: string;
  title?: string;
}

interface ContinuityCluster {
  cluster_id: string;
  topic: string;
  cross_platform: boolean;
  platforms: string[];
  platform_labels: string[];
  conversation_count: number;
  conversation_ids: string[];
  similarity_score: number;
  shared_concepts: string[];
  handoffs: Array<{ from_platform: string; to_platform: string; gap_hours: number }>;
  timeline: Array<{
    conversation_id: string;
    title: string;
    platform: string;
    platform_label: string;
    updated_at: string;
    handoff_gap_hours?: number | null;
    handoff_detected?: boolean;
  }>;
  perspectives: Array<{
    platform: string;
    platform_label: string;
    conversation_count: number;
    key_emphasis: string[];
    highlights: ContinuityExcerpt[];
    cautions: ContinuityExcerpt[];
  }>;
  agreement_terms: string[];
  divergence_signals: Array<{
    platform: string;
    platform_label: string;
    distinct_focus: string[];
    caveat?: ContinuityExcerpt | null;
  }>;
  governance_note?: string;
}

type PopoverKind = null | "sessions" | "sources" | "runtime" | "model" | "scope";
type CanvasTab = "preview" | "edit" | "diff" | "source" | "continuity";
type RecentFilter = "all" | "artifacts" | "sources";

const MODEL_PRESETS: Record<string, { label: string; defaultModel: string; models: string[] }> = {
  ollama: {
    label: "Ollama",
    defaultModel: "qwen2.5:7b",
    models: ["qwen2.5:7b", "llama3.1:8b", "deepseek-r1:8b", "mistral:7b"],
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

function timeGreeting(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

function authHeaders(): Record<string, string> {
  const token =
    window.localStorage.getItem("scia_session_token") ||
    window.localStorage.getItem("seedreflections_token") ||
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

export const AgentWorkspace: React.FC<{
  callbacks?: WorkspaceHostCallbacks;
  onRegisterBridge?: (handle: WorkspaceBridgeHandle) => void;
}> = ({ callbacks, onRegisterBridge }) => {
  // Core conversation state
  const [userName, setUserName] = useState("");
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<ThreadTurn[]>([]);
  const [prompt, setPrompt] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [sseConnected, setSseConnected] = useState(false);
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({});

  // Context attachments & focus
  const [focusSeed, setFocusSeed] = useState<{ seed_id: string; title: string } | null>(null);
  const [attachedConvs, setAttachedConvs] = useState<AttachedConversation[]>([]);
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  const [uploadingFile, setUploadingFile] = useState(false);
  const [draggingOver, setDraggingOver] = useState(false);

  // Inline Paste Note / Idea Modal
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteTitle, setPasteTitle] = useState("");
  const [pasteText, setPasteText] = useState("");

  // Archive sources & recent artifacts for Recent Work visual gallery
  const [archiveSources, setArchiveSources] = useState<AttachedConversation[]>([]);
  const [recentArtifacts, setRecentArtifacts] = useState<ArtifactRecord[]>([]);
  const [recentFilter, setRecentFilter] = useState<RecentFilter>("all");
  const [sourceQuery, setSourceQuery] = useState("");

  // Compact composer controls (hidden inside sleek popovers)
  const [openPopover, setOpenPopover] = useState<PopoverKind>(null);
  const [modelOptions, setModelOptions] = useState<ModelOptionsCatalog | null>(null);
  const [provider, setProvider] = useState("ollama");
  const [model, setModel] = useState("qwen2.5:7b");
  const [billed, setBilled] = useState<"platform" | "own_key">("platform");
  const [scope, setScope] = useState<"read_only" | "draft_and_propose" | "project_sandbox">("draft_and_propose");
  const [runnerId, setRunnerId] = useState<"builtin" | "opencode" | "goose">("builtin");
  const [workspacePath, setWorkspacePath] = useState("");
  const [runners, setRunners] = useState<RunnerSpec[]>([]);
  const [companionEnabled, setCompanionEnabled] = useState(false);
  const [companionDevices, setCompanionDevices] = useState<CompanionDevice[]>([]);
  const [companionJobs, setCompanionJobs] = useState<CompanionJob[]>([]);
  const [pairCode, setPairCode] = useState<string | null>(null);
  const [pairNotice, setPairNotice] = useState<string | null>(null);

  // Slide-open Right Canvas (CLOSED by default)
  const [canvasOpen, setCanvasOpen] = useState(false);
  const [canvasTab, setCanvasTab] = useState<CanvasTab>("preview");
  const [canvasArtifact, setCanvasArtifact] = useState<ArtifactRecord | null>(null);
  const [canvasEditDraft, setCanvasEditDraft] = useState("");
  const [canvasProposal, setCanvasProposal] = useState<ProposalRecord | null>(null);
  const [canvasSource, setCanvasSource] = useState<CanvasSourceView | null>(null);
  const [canvasNotice, setCanvasNotice] = useState<string | null>(null);
  const [canvasConflict, setCanvasConflict] = useState<string | null>(null);
  const [savingCanvas, setSavingCanvas] = useState(false);
  const [continuityClusters, setContinuityClusters] = useState<ContinuityCluster[]>([]);
  const [continuityLoading, setContinuityLoading] = useState(false);
  const [continuityCrossOnly, setContinuityCrossOnly] = useState(false);
  const [selectedClusterId, setSelectedClusterId] = useState<string | null>(null);
  const [confirmingClusterId, setConfirmingClusterId] = useState<string | null>(null);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const loadSourcesAndArtifacts = useCallback(async () => {
    try {
      const [convData, artData] = await Promise.all([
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
          }>;
        }>("/api/v2/conversations?limit=80"),
        apiJson<{ artifacts?: ArtifactRecord[] }>("/api/v2/artifacts"),
      ]);
      const convList = (convData.conversations || [])
        .map((c) => ({
          conversation_id: c.conversation_id || c.id || "",
          title: c.title || "Untitled conversation",
          platform: c.platform || c.source_provider || "archive",
          preview: c.preview || c.snippet || "",
          updated_at: c.updated_at || "",
        }))
        .filter((c) => Boolean(c.conversation_id));
      setArchiveSources(convList);

      // Deduplicate identical titles in the visual gallery while preserving order
      const seenTitles = new Set<string>();
      const uniqueArts: ArtifactRecord[] = [];
      for (const a of artData.artifacts || []) {
        const key = `${a.title || ""}::${a.kind || a.type || ""}`.toLowerCase();
        if (!seenTitles.has(key)) {
          seenTitles.add(key);
          uniqueArts.push(a);
        }
      }
      setRecentArtifacts(uniqueArts.slice(0, 12));
    } catch {
      // ignore if unauthenticated
    }
  }, []);

  const loadSessions = useCallback(async () => {
    try {
      const data = await apiJson<{ sessions?: SessionSummary[] }>("/api/v2/work/sessions?limit=25");
      setSessions(data.sessions || []);
    } catch {
      // ignore
    }
  }, []);

  const loadCompanionState = useCallback(async () => {
    try {
      const caps = await apiJson<{ companion?: boolean; local_companion?: boolean }>("/api/v2/capabilities");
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

  useEffect(() => {
    void loadSourcesAndArtifacts();
    void loadSessions();
    void loadCompanionState();
    apiJson<{ runners?: RunnerSpec[] }>("/api/v2/runners")
      .then((d) => setRunners(d.runners || []))
      .catch(() => {});
    apiJson<ModelOptionsCatalog>("/api/v2/work/model-options")
      .then((opts) => {
        setModelOptions(opts);
        if (opts.platform_ai?.default_provider) {
          setProvider(opts.platform_ai.default_provider);
          setModel(opts.platform_ai.default_model || MODEL_PRESETS[opts.platform_ai.default_provider]?.defaultModel || "qwen2.5:7b");
        }
      })
      .catch(() => {});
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
      es.addEventListener("companion.permission_requested", () => {
        void loadCompanionState();
      });
      es.addEventListener("companion.job_completed", () => {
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

  // Auto-scroll when in active thread
  useEffect(() => {
    if (turns.length > 0 && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [turns, companionJobs]);

  const openArtifactInCanvas = useCallback(async (artOrId: ArtifactRecord | string, tab: CanvasTab = "preview") => {
    setCanvasNotice(null);
    setCanvasConflict(null);
    if (typeof artOrId === "string") {
      try {
        const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(artOrId)}`);
        const art = resp.artifact;
        setCanvasArtifact(art);
        setCanvasEditDraft(art.content_md || art.content || "");
        setCanvasTab(tab);
        setCanvasOpen(true);
      } catch (err) {
        setCanvasNotice((err as Error).message);
      }
      return;
    }
    setCanvasArtifact(artOrId);
    setCanvasEditDraft(artOrId.content_md || artOrId.content || "");
    setCanvasTab(tab);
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

  const loadContinuityClusters = useCallback(async (crossOnly = false) => {
    setContinuityLoading(true);
    try {
      const data = await apiJson<{ clusters?: ContinuityCluster[] }>(
        `/api/v2/continuity/clusters?cross_platform_only=${crossOnly ? "true" : "false"}&limit=15`
      );
      const list = data.clusters || [];
      setContinuityClusters(list);
      if (list.length > 0) {
        setSelectedClusterId((prev) => (prev && list.some((c) => c.cluster_id === prev) ? prev : list[0].cluster_id));
      } else {
        setSelectedClusterId(null);
      }
    } catch {
      setContinuityClusters([]);
    } finally {
      setContinuityLoading(false);
    }
  }, []);

  const openContinuityInCanvas = useCallback(() => {
    setCanvasOpen(true);
    setCanvasTab("continuity");
    void loadContinuityClusters(continuityCrossOnly);
  }, [loadContinuityClusters, continuityCrossOnly]);

  const compareClusterInWorkspace = (cluster: ContinuityCluster) => {
    const convs: AttachedConversation[] = cluster.timeline.map((node) => ({
      conversation_id: node.conversation_id,
      title: node.title,
      platform: node.platform_label,
    }));
    setAttachedConvs(convs);
    setPrompt(
      `Compare how ${cluster.platform_labels.join(", ")} understood "${cluster.topic}" across these attached conversations. ` +
        `Show what stayed consistent, how the idea evolved, and where the models diverged with exact message citations.`
    );
    textareaRef.current?.focus();
  };

  const confirmContinuityCluster = async (cluster: ContinuityCluster) => {
    setConfirmingClusterId(cluster.cluster_id);
    try {
      const res = await apiJson<{ artifact: ArtifactRecord }>("/api/v2/continuity/confirm", {
        method: "POST",
        body: JSON.stringify({
          title: `Recovered Seed: ${cluster.topic}`,
          conversation_ids: cluster.conversation_ids,
          kind: "brief",
        }),
      });
      if (res.artifact) {
        void openArtifactInCanvas(res.artifact);
        callbacks?.onArtifactSaved?.();
        void loadSourcesAndArtifacts();
      }
    } catch {
      // Keep drawer open on error
    } finally {
      setConfirmingClusterId(null);
    }
  };

  const openSourceInCanvas = useCallback(async (src: CitedSource) => {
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
        conversation?: { title?: string };
        title?: string;
        messages?: SourceMessage[];
      }>(`/api/v2/conversations/${encodeURIComponent(src.conversation_id)}`);
      setCanvasSource({
        conversation_id: src.conversation_id,
        title: data.conversation?.title || data.title || src.title,
        citedOrdinals: src.messages || [],
        messages: data.messages || [],
        loading: false,
      });
    } catch {
      setCanvasSource({
        conversation_id: src.conversation_id,
        title: src.title,
        citedOrdinals: src.messages || [],
        messages: [],
        loading: false,
      });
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
          usage?: { prompt_tokens: number; completion_tokens: number; cost_usd: number };
        }>;
        proposals?: ProposalRecord[];
      }>(`/api/v2/work/sessions/${encodeURIComponent(sid)}`);
      setSessionId(sid);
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

  const startNewSession = useCallback(() => {
    abortRef.current?.abort();
    setStreaming(false);
    setSessionId(null);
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
        void loadSourcesAndArtifacts();
      },
    });
  }, [onRegisterBridge, openArtifactInCanvas, startNewSession, loadSourcesAndArtifacts]);

  const handleFilesSelected = async (files: FileList | File[]) => {
    const arr = Array.from(files).slice(0, 6);
    if (!arr.length) return;
    setUploadingFile(true);
    try {
      for (const file of arr) {
        const fd = new FormData();
        fd.append("file", file);
        const extracted = await apiJson<AttachedFile>("/api/v2/work/extract-attachment", {
          method: "POST",
          body: fd,
        });
        setAttachedFiles((prev) => [...prev, extracted]);
      }
      textareaRef.current?.focus();
    } catch (err) {
      setTurns((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: "assistant",
          content: "",
          error: `Could not attach file: ${(err as Error).message}`,
        },
      ]);
    } finally {
      setUploadingFile(false);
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

  const sendMessage = async (overridePrompt?: string) => {
    const text = (overridePrompt ?? prompt).trim();
    if (!text || streaming) return;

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
      if (!companionEnabled || !companionDevices.length) {
        setTurns((prev) => [
          ...prev,
          userTurn,
          {
            id: `a-${Date.now()}`,
            role: "assistant",
            content:
              `### ${runnerId === "opencode" ? "OpenCode (MIT)" : "Goose (Apache-2.0)"} local companion is not paired yet\n\n` +
              `Click **${runnerId === "opencode" ? "OpenCode" : "Goose"}** in the composer bar to generate a one-time pairing code and connect your machine, or switch back to **Built-in** to stream immediately.`,
          },
        ]);
        return;
      }
      try {
        const targetSource = currentConvs[0]?.conversation_id || archiveSources[0]?.conversation_id || "";
        const created = await apiJson<{ job: CompanionJob }>("/api/v2/companion/jobs", {
          method: "POST",
          body: JSON.stringify({
            device_id: companionDevices[0].id,
            source_conversation_id: targetSource,
            prompt: text,
            runner_id: runnerId,
            capability_scope: scope === "project_sandbox" ? "project_sandbox" : "archive_read_draft",
          }),
        });
        setCompanionJobs((prev) => [created.job, ...prev]);
        setTurns((prev) => [
          ...prev,
          userTurn,
          {
            id: `a-${Date.now()}`,
            role: "assistant",
            content: `Dispatched job \`${created.job.id.slice(0, 8)}\` to **${companionDevices[0].name}** via **${runnerId}**. Any tool or source read will pause here for your explicit permission card.`,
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
          provider,
          model,
          billed,
          tool_mode: scope === "read_only" ? "read_only" : "draft_and_propose",
          runner_id: runnerId,
          workspace_path: workspacePath,
          seed_id: focusSeed?.seed_id || null,
          attached_conversation_ids: currentConvs.map((c) => c.conversation_id),
          attached_files: currentFiles.map((f) => ({
            filename: f.filename,
            kind: f.kind,
            mime_type: f.mime_type,
            data_b64: f.data_b64,
            text: f.text,
            preview: f.preview,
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
        } else if (eventName === "tool_call") {
          const item: ToolTraceItem = {
            id: String(payload.id || ""),
            tool: String(payload.tool || "tool"),
            args: (payload.args as Record<string, unknown>) || {},
          };
          patchAssistant((t) => ({ ...t, tools: [...(t.tools || []), item] }));
        } else if (eventName === "tool_result") {
          patchAssistant((t) => ({
            ...t,
            tools: (t.tools || []).map((item) =>
              item.id === payload.id || (!item.id && item.tool === payload.tool)
                ? { ...item, ok: Boolean(payload.ok), summary: String(payload.summary || "") }
                : item
            ),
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
          patchAssistant((t) => ({
            ...t,
            streaming: false,
            sources: (payload.sources as CitedSource[]) || t.sources || [],
            usage: payload.usage as ThreadTurn["usage"],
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

  const exportCanvasMarkdown = () => {
    if (!canvasArtifact) return;
    const md = `# ${canvasArtifact.title}\n\n${canvasArtifact.content_md || canvasArtifact.content || ""}\n`;
    const blob = new Blob([md], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${canvasArtifact.title.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "artifact"}.md`;
    a.click();
    URL.revokeObjectURL(url);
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

  const decideCompanionPermission = async (jobId: string, permissionId: string, decision: "allow" | "deny") => {
    try {
      await apiJson(`/api/v2/companion/jobs/${encodeURIComponent(jobId)}/permission`, {
        method: "POST",
        body: JSON.stringify({ permission_id: permissionId, decision }),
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

  // Build clean visual Recent Work & Sources cards (up to 6)
  const recentCards = useMemo(() => {
    const items: Array<{
      id: string;
      kind: "artifact" | "source";
      badge: string;
      badgeClass: string;
      title: string;
      subtitle: string;
      snippet: string;
      artifact?: ArtifactRecord;
      source?: AttachedConversation;
    }> = [];

    if (recentFilter === "all" || recentFilter === "artifacts") {
      for (const art of recentArtifacts.slice(0, 6)) {
        const k = (art.kind || art.type || "note").replace("_", " ");
        items.push({
          id: `art-${art.artifact_id || art.id}`,
          kind: "artifact",
          badge: k === "plan" ? "P" : k === "brief" ? "B" : k === "report" ? "R" : "N",
          badgeClass: k === "plan" ? "aw-dot-green" : k === "brief" ? "aw-dot-blue" : "aw-dot-purple",
          title: art.title || "Untitled artifact",
          subtitle: `${k.charAt(0).toUpperCase() + k.slice(1)} · ${art.status || art.state || "draft"}`,
          snippet: (art.content_md || art.content || "").replace(/[#*`]/g, "").trim().slice(0, 140),
          artifact: art,
        });
      }
    }

    if (recentFilter === "all" || recentFilter === "sources") {
      for (const conv of archiveSources.slice(0, 6)) {
        items.push({
          id: `src-${conv.conversation_id}`,
          kind: "source",
          badge: "S",
          badgeClass: "aw-dot-cyan",
          title: conv.title,
          subtitle: `${conv.platform || "archive"} · imported source`,
          snippet: (conv.preview || "Imported conversation ready to cite or synthesize.").slice(0, 140),
          source: conv,
        });
      }
    }

    return items.slice(0, 6);
  }, [recentArtifacts, archiveSources, recentFilter]);

  const hasCanvasContent = Boolean(canvasArtifact || canvasProposal || canvasSource);
  const pendingPermissionJobs = companionJobs.filter((j) => Boolean(j.pending_permission));
  const isHomeState = turns.length === 0 && pendingPermissionJobs.length === 0;

  const runtimeLabel = runnerId === "builtin" ? "Built-in" : runnerId === "opencode" ? "OpenCode" : "Goose";
  const scopeLabel =
    scope === "read_only" ? "Read-only" : scope === "draft_and_propose" ? "Draft & Propose" : "Project Sandbox";
  const shortModelLabel = `${billed === "platform" ? "SeedReflections AI" : "My Account"} · ${model}`;

  // Reusable clean composer (rendered centered in Hero state, pinned at bottom during active thread)
  const renderComposer = (isHero: boolean) => (
    <div className={`aw-composer ${isHero ? "hero" : ""} ${draggingOver ? "dragging" : ""}`}>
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
                <span aria-hidden="true">📎</span>
              )}
              <span>{f.filename}</span>
              <button
                type="button"
                aria-label={`Remove ${f.filename}`}
                onClick={() => setAttachedFiles((prev) => prev.filter((_, i) => i !== idx))}
              >
                ×
              </button>
            </span>
          ))}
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

      <div className="aw-composer-foot">
        <div className="aw-composer-left">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".json,.pdf,.docx,.xlsx,.xlsm,.html,.htm,.txt,.md,.rtf,.csv,.tsv,.zip,.xml,.log,.png,.jpg,.jpeg,.webp,.gif,image/*"
            style={{ display: "none" }}
            onChange={(e) => {
              if (e.target.files?.length) {
                void handleFilesSelected(e.target.files);
                e.target.value = "";
              }
            }}
          />
          <button
            type="button"
            className="aw-icon-btn"
            title="Upload any document, export, or image"
            disabled={uploadingFile}
            onClick={() => fileInputRef.current?.click()}
          >
            {uploadingFile ? "…" : "+"}
          </button>

          <button
            type="button"
            className={`aw-icon-btn ${openPopover === "sources" ? "open" : ""}`}
            title="Mention an imported conversation or SeedBridge source"
            data-aw-pop-trigger="sources"
            onClick={() => {
              void loadSourcesAndArtifacts();
              setOpenPopover((p) => (p === "sources" ? null : "sources"));
            }}
          >
            @
          </button>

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

          <button
            type="button"
            className={`aw-ctrl-pill ${openPopover === "scope" ? "open" : ""}`}
            data-aw-pop-trigger="scope"
            onClick={() => setOpenPopover((p) => (p === "scope" ? null : "scope"))}
          >
            <span>{scopeLabel}</span>
            <span style={{ opacity: 0.55 }}>▾</span>
          </button>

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
                  name: "Project Sandbox (Local Companion)",
                  desc: "Allow OpenCode / Goose to work in an authorized folder with permission cards.",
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
          <button
            type="button"
            className={`aw-ctrl-pill ${openPopover === "runtime" ? "open" : ""}`}
            data-aw-pop-trigger="runtime"
            onClick={() => setOpenPopover((p) => (p === "runtime" ? null : "runtime"))}
          >
            <span>{runtimeLabel}</span>
            <span style={{ opacity: 0.55 }}>▾</span>
          </button>

          <button
            type="button"
            className={`aw-ctrl-pill ${openPopover === "model" ? "open" : ""}`}
            data-aw-pop-trigger="model"
            onClick={() => setOpenPopover((p) => (p === "model" ? null : "model"))}
          >
            <span>{shortModelLabel}</span>
            <span style={{ opacity: 0.55 }}>▾</span>
          </button>

          {/* Runtime Popover */}
          {openPopover === "runtime" && (
            <div className={`aw-popover aw-popover-right ${isHero ? "aw-popover-down" : ""}`}>
              <div className="aw-popover-title">Execution runtime</div>
              {[
                {
                  id: "builtin" as const,
                  name: "Built-in Streaming Agent",
                  desc: "Direct workspace archive tools, diff proposals, and SSE streaming.",
                },
                {
                  id: "opencode" as const,
                  name: "OpenCode (MIT · Local Companion)",
                  desc: "Local coding agent with explicit permission cards and project sandbox.",
                },
                {
                  id: "goose" as const,
                  name: "Goose (Apache-2.0 · Local Companion)",
                  desc: "Local MCP & automation agent with explicit approval gates.",
                },
              ].map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className={`aw-pop-option ${runnerId === opt.id ? "selected" : ""}`}
                  onClick={() => setRunnerId(opt.id)}
                >
                  <strong>{opt.name}</strong>
                  <small>{opt.desc}</small>
                </button>
              ))}

              {runnerId !== "builtin" && (
                <div style={{ borderTop: "1px solid var(--aw-border-subtle)", paddingTop: 8, display: "flex", flexDirection: "column", gap: 6 }}>
                  <div style={{ fontSize: 12, color: "var(--aw-text-secondary)" }}>
                    {companionDevices.length
                      ? `Paired device: ${companionDevices[0].name}`
                      : companionEnabled
                        ? "No local companion paired yet."
                        : "Start server with SEED_REFLECTIONS_COMPANION_ENABLED=1 to enable local pairing."}
                  </div>
                  {scope === "project_sandbox" && (
                    <div className="aw-pop-field">
                      <label>Authorized project folder</label>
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
                    <button type="button" className="aw-btn-ghost" onClick={() => void requestCompanionPair()}>
                      Generate pairing code
                    </button>
                  )}
                  {pairCode && (
                    <div className="aw-tool-detail">
                      {`Pair code: ${pairCode}\npython -m scia_runtime.worker_cli --runner ${runnerId} --pair-code ${pairCode}`}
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
                  if (modelOptions?.platform_ai?.default_provider) {
                    setProvider(modelOptions.platform_ai.default_provider);
                    setModel(modelOptions.platform_ai.default_model);
                  } else {
                    setProvider("ollama");
                    setModel("qwen2.5:7b");
                  }
                }}
              >
                <strong>Use SeedReflections AI</strong>
                <small>Supplied by SeedReflections with plan allowances. No API key required.</small>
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
                    value={provider}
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
                  <label>Model</label>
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
                </div>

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

                <div style={{ fontSize: 11, lineHeight: 1.45, color: "var(--aw-text-muted)" }}>
                  {modelOptions?.connection_note ||
                    "A model key runs new tasks inside SeedReflections; it does not import past chats from that provider."}
                </div>
              </div>
            </div>
          )}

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
              title="Send message"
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
          {callbacks?.onToggleMemory && (
            <button
              type="button"
              className="aw-pill-btn aw-subtle"
              onClick={() => callbacks.onToggleMemory?.()}
            >
              <span>☰</span>
              <span>Project memory</span>
            </button>
          )}
          <button
            type="button"
            className="aw-pill-btn aw-subtle"
            title="Discover correlated SEEDS and model divergences across ChatGPT, Claude, Gemini, and Codex"
            onClick={openContinuityInCanvas}
          >
            <span>⇄</span>
            <span>Idea Continuity</span>
          </button>
          <div className="aw-session-wrap">
            <button
              type="button"
              className="aw-pill-btn"
              data-aw-pop-trigger="sessions"
              onClick={() => setOpenPopover((p) => (p === "sessions" ? null : "sessions"))}
            >
              <span>{sessionId ? `Session ${sessionId.slice(0, 6)}` : "New session"}</span>
              <span style={{ opacity: 0.55 }}>▾</span>
            </button>
            {openPopover === "sessions" && (
              <div className="aw-popover aw-popover-down">
                <div className="aw-popover-title">Workspace sessions</div>
                <button type="button" className="aw-pop-option" onClick={startNewSession}>
                  <strong>+ Start fresh session</strong>
                  <small>Return to the playground home without clearing saved artifacts</small>
                </button>
                {sessions.length > 0 && <div className="aw-popover-title">Recent</div>}
                <div className="aw-source-list">
                  {sessions.map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      className={`aw-pop-option ${s.id === sessionId ? "selected" : ""}`}
                      onClick={() => void loadSessionById(s.id)}
                    >
                      <strong>{s.model_id || s.runtime_kind}</strong>
                      <small>{s.id.slice(0, 8)} · {s.updated_at ? new Date(s.updated_at).toLocaleString() : ""}</small>
                    </button>
                  ))}
                  {!sessions.length && (
                    <div style={{ padding: "6px 8px", fontSize: 12, color: "var(--aw-text-muted)" }}>
                      No saved sessions yet.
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
        </div>

        <div className="aw-topbar-right">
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
            <button type="button" className="aw-pill-btn aw-subtle" onClick={startNewSession}>
              New chat
            </button>
          )}
        </div>
      </div>

      {/* Main Split: Centered AI Playground OR Active Thread + Slide-Open Right Canvas */}
      <div className="aw-body">
        <div className="aw-stage">
          <div className="aw-thread-scroll" ref={scrollRef}>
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

                {/* Clean Horizontal Row of Colorful Source & Action Pills */}
                <div className="aw-action-pills" role="group" aria-label="Bring in material or start work">
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => fileInputRef.current?.click()}
                  >
                    <span className="aw-pill-dot aw-dot-blue">↑</span>
                    <span>Upload Doc</span>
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
                    onClick={() => setPasteOpen(true)}
                  >
                    <span className="aw-pill-dot aw-dot-amber">≡</span>
                    <span>Paste Notes</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => callbacks?.onOpenSources?.("web")}
                  >
                    <span className="aw-pill-dot aw-dot-cyan">◎</span>
                    <span>Web Page</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => callbacks?.onOpenSources?.("drive")}
                  >
                    <span className="aw-pill-dot aw-dot-teal">▲</span>
                    <span>Drive</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    onClick={() => {
                      setPrompt("Draft a structured action plan grounded in my workspace archive and attached documents.");
                      textareaRef.current?.focus();
                    }}
                  >
                    <span className="aw-pill-dot aw-dot-purple">✦</span>
                    <span>Draft Plan</span>
                  </button>
                  <button
                    type="button"
                    className="aw-action-pill"
                    data-aw-pop-trigger="runtime"
                    onClick={() => {
                      setRunnerId("opencode");
                      setOpenPopover("runtime");
                    }}
                  >
                    <span className="aw-pill-dot aw-dot-pink">⌘</span>
                    <span>OpenCode / Goose</span>
                  </button>
                </div>

                {/* Visual 3-Column Recent Work & Sources Gallery */}
                <section className="aw-recent-section" aria-label="Recent work and sources">
                  <div className="aw-recent-head">
                    <span className="aw-recent-title">Recent Work & Sources</span>
                    <div className="aw-recent-tabs">
                      {(["all", "artifacts", "sources"] as RecentFilter[]).map((f) => (
                        <button
                          key={f}
                          type="button"
                          className={`aw-recent-tab ${recentFilter === f ? "active" : ""}`}
                          onClick={() => setRecentFilter(f)}
                        >
                          {f === "all" ? "All" : f === "artifacts" ? "Documents" : "Sources"}
                        </button>
                      ))}
                    </div>
                  </div>

                  {recentCards.length > 0 ? (
                    <div className="aw-recent-grid">
                      {recentCards.map((card) => (
                        <button
                          key={card.id}
                          type="button"
                          className="aw-doc-card"
                          onClick={() => {
                            if (card.kind === "artifact" && card.artifact) {
                              void openArtifactInCanvas(card.artifact, "preview");
                            } else if (card.kind === "source" && card.source) {
                              setAttachedConvs((prev) =>
                                prev.some((c) => c.conversation_id === card.source!.conversation_id)
                                  ? prev
                                  : [...prev, card.source!]
                              );
                              void openSourceInCanvas({
                                conversation_id: card.source.conversation_id,
                                title: card.source.title,
                                messages: [],
                              });
                            }
                          }}
                        >
                          <div className="aw-doc-preview">
                            <div className="aw-doc-sheet-back">
                              <div className="aw-skel-bar short" />
                              <div className="aw-skel-bar long" />
                              <div className="aw-skel-bar mid" />
                            </div>
                            <div className="aw-doc-sheet-front">
                              <div className="aw-doc-snippet">{card.snippet || "Open to preview, edit, or cite."}</div>
                            </div>
                          </div>
                          <div className="aw-doc-meta">
                            <span className={`aw-doc-badge ${card.badgeClass}`}>{card.badge}</span>
                            <div className="aw-doc-info">
                              <div className="aw-doc-name">{card.title}</div>
                              <div className="aw-doc-sub">{card.subtitle}</div>
                            </div>
                          </div>
                        </button>
                      ))}
                      {recentCards.length < 3 && (
                        <button
                          type="button"
                          className="aw-doc-card"
                          onClick={() => fileInputRef.current?.click()}
                        >
                          <div className="aw-doc-preview">
                            <div className="aw-doc-sheet-back">
                              <div className="aw-skel-bar short" />
                              <div className="aw-skel-bar long" />
                            </div>
                            <div className="aw-doc-sheet-front">
                              <div className="aw-doc-snippet">Drop PDF, DOCX, XLSX, TXT, MD, JSON, or ZIP directly into the playground.</div>
                            </div>
                          </div>
                          <div className="aw-doc-meta">
                            <span className="aw-doc-badge aw-dot-blue">↑</span>
                            <div className="aw-doc-info">
                              <div className="aw-doc-name">Upload any document</div>
                              <div className="aw-doc-sub">PDF, Word, Excel, Markdown, JSON exports</div>
                            </div>
                          </div>
                        </button>
                      )}
                      {recentCards.length < 2 && (
                        <button
                          type="button"
                          className="aw-doc-card"
                          onClick={() => callbacks?.onOpenSources?.("folder")}
                        >
                          <div className="aw-doc-preview">
                            <div className="aw-doc-sheet-back">
                              <div className="aw-skel-bar mid" />
                              <div className="aw-skel-bar long" />
                            </div>
                            <div className="aw-doc-sheet-front">
                              <div className="aw-doc-snippet">Connect Codex, Claude Code, Claude Cowork, Cursor, or any folder read-only.</div>
                            </div>
                          </div>
                          <div className="aw-doc-meta">
                            <span className="aw-doc-badge aw-dot-green">⇄</span>
                            <div className="aw-doc-info">
                              <div className="aw-doc-name">Sync with SeedBridge</div>
                              <div className="aw-doc-sub">Local consented read-only history sync</div>
                            </div>
                          </div>
                        </button>
                      )}
                    </div>
                  ) : (
                    <div className="aw-recent-grid">
                      <button
                        type="button"
                        className="aw-doc-card"
                        onClick={() => fileInputRef.current?.click()}
                      >
                        <div className="aw-doc-preview">
                          <div className="aw-doc-sheet-back">
                            <div className="aw-skel-bar short" />
                            <div className="aw-skel-bar long" />
                          </div>
                          <div className="aw-doc-sheet-front">
                            <div className="aw-doc-snippet">Drop PDF, DOCX, XLSX, TXT, MD, JSON, or ZIP directly into the playground.</div>
                          </div>
                        </div>
                        <div className="aw-doc-meta">
                          <span className="aw-doc-badge aw-dot-blue">↑</span>
                          <div className="aw-doc-info">
                            <div className="aw-doc-name">Upload any document</div>
                            <div className="aw-doc-sub">PDF, Word, Excel, Markdown, JSON exports</div>
                          </div>
                        </div>
                      </button>

                      <button
                        type="button"
                        className="aw-doc-card"
                        onClick={() => callbacks?.onOpenSources?.("folder")}
                      >
                        <div className="aw-doc-preview">
                          <div className="aw-doc-sheet-back">
                            <div className="aw-skel-bar mid" />
                            <div className="aw-skel-bar long" />
                          </div>
                          <div className="aw-doc-sheet-front">
                            <div className="aw-doc-snippet">Connect Codex, Claude Code, Claude Cowork, Cursor, or any folder read-only.</div>
                          </div>
                        </div>
                        <div className="aw-doc-meta">
                          <span className="aw-doc-badge aw-dot-green">⇄</span>
                          <div className="aw-doc-info">
                            <div className="aw-doc-name">Sync with SeedBridge</div>
                            <div className="aw-doc-sub">Local consented read-only history sync</div>
                          </div>
                        </div>
                      </button>

                      <button
                        type="button"
                        className="aw-doc-card"
                        onClick={() =>
                          void sendMessage(
                            "Search my workspace archive and summarize my top ideas, abandoned threads, and recommended next steps."
                          )
                        }
                      >
                        <div className="aw-doc-preview">
                          <div className="aw-doc-sheet-back">
                            <div className="aw-skel-bar short" />
                            <div className="aw-skel-bar long" />
                          </div>
                          <div className="aw-doc-sheet-front">
                            <div className="aw-doc-snippet">Recover forgotten ideas, compare decisions, and draft versioned plans with diffs.</div>
                          </div>
                        </div>
                        <div className="aw-doc-meta">
                          <span className="aw-doc-badge aw-dot-purple">✦</span>
                          <div className="aw-doc-info">
                            <div className="aw-doc-name">Explore & synthesize</div>
                            <div className="aw-doc-sub">Ask across ideas, drafts, and conversations</div>
                          </div>
                        </div>
                      </button>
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
                                <span aria-hidden="true">📎</span>
                              )}
                              <span>{f.filename}</span>
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="aw-user-bubble">{turn.content}</div>
                    </div>
                  ) : (
                    <div key={turn.id} className="aw-turn aw-turn-assistant">
                      <div className="aw-assistant-header">
                        <span className="aw-assistant-badge">SeedReflections Agent</span>
                        {turn.streaming && <span>Streaming…</span>}
                      </div>

                      {turn.steps && turn.steps.length > 0 && (
                        <div className="aw-steps">
                          {turn.steps.map((s) => (
                            <div key={s.id} className={`aw-step-row ${s.status}`}>
                              <span className={`aw-step-icon ${s.status}`}>
                                {s.status === "done" ? "✓" : "◌"}
                              </span>
                              <span>{s.label}</span>
                            </div>
                          ))}
                        </div>
                      )}

                      {turn.tools && turn.tools.length > 0 && (
                        <>
                          <div className="aw-tools-row">
                            {turn.tools.map((tool, idx) => {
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
                                  <span>{tool.tool}</span>
                                </button>
                              );
                            })}
                          </div>
                          {turn.tools.map((tool, idx) => {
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

                      {turn.content && <MarkdownView content={turn.content} />}
                      {turn.error && <div className="aw-alert">{turn.error}</div>}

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
                              <div className="aw-deliverable-actions">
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
                              <span>📄</span>
                              <span>{src.title}</span>
                              {src.messages?.length ? <span>· #{src.messages[0]}</span> : null}
                            </button>
                          ))}
                        </div>
                      )}

                      {turn.usage && (turn.usage.prompt_tokens > 0 || turn.usage.completion_tokens > 0) && (
                        <div className="aw-turn-foot">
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
                      Local agent permission request · {job.runner_id || "companion"}
                    </div>
                    <div>
                      <strong>{job.pending_permission?.tool}</strong>{" "}
                      {job.pending_permission?.target && (
                        <code className="aw-inline-code">{job.pending_permission.target}</code>
                      )}
                    </div>
                    {job.pending_permission?.summary && (
                      <div style={{ fontSize: 12.5, color: "var(--aw-text-secondary)" }}>
                        {job.pending_permission.summary}
                      </div>
                    )}
                    <div className="aw-deliverable-actions">
                      <button
                        type="button"
                        className="aw-btn-primary"
                        onClick={() =>
                          job.pending_permission &&
                          void decideCompanionPermission(job.id, job.pending_permission.id, "allow")
                        }
                      >
                        Allow once
                      </button>
                      <button
                        type="button"
                        className="aw-btn-danger"
                        onClick={() =>
                          job.pending_permission &&
                          void decideCompanionPermission(job.id, job.pending_permission.id, "deny")
                        }
                      >
                        Deny
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Bottom Composer (only shown once conversation starts; Home state uses centered Hero Composer) */}
          {!isHomeState && <div className="aw-composer-shell">{renderComposer(false)}</div>}
        </div>

        {/* Slide-Open Right Canvas (CLOSED by default) */}
        {canvasOpen && (
          <aside className="aw-canvas" aria-label="Deliverable and source canvas">
            <div className="aw-canvas-head">
              <span className="aw-canvas-title">
                {canvasTab === "continuity"
                  ? "Idea Continuity · Cross-AI SEEDS"
                  : canvasTab === "source"
                    ? canvasSource?.title || "Source evidence"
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
              {(["preview", "edit", "diff", "source", "continuity"] as CanvasTab[]).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  role="tab"
                  aria-selected={canvasTab === tab}
                  className={`aw-canvas-tab ${canvasTab === tab ? "active" : ""}`}
                  onClick={() => {
                    setCanvasTab(tab);
                    if (tab === "continuity" && continuityClusters.length === 0) {
                      void loadContinuityClusters(continuityCrossOnly);
                    }
                  }}
                >
                  {tab === "preview"
                    ? "Preview"
                    : tab === "edit"
                      ? "Edit"
                      : tab === "diff"
                        ? "Diff"
                        : tab === "source"
                          ? "Source"
                          : "Continuity"}
                </button>
              ))}
            </div>

            <div className="aw-canvas-body">
              {canvasConflict && <div className="aw-alert" style={{ marginBottom: 10 }}>{canvasConflict}</div>}
              {canvasNotice && <div className="aw-alert info" style={{ marginBottom: 10 }}>{canvasNotice}</div>}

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
                  ) : canvasSource.messages.length ? (
                    canvasSource.messages.map((m) => {
                      const isCited = canvasSource.citedOrdinals.includes(m.ordinal);
                      return (
                        <div key={m.ordinal} className={`aw-source-msg ${isCited ? "cited" : ""}`}>
                          <div className="aw-source-msg-head">
                            <span>#{m.ordinal} · {m.role}</span>
                            {isCited && <span style={{ color: "var(--aw-cyan)" }}>Cited</span>}
                          </div>
                          <div style={{ fontSize: 13, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                            {m.content}
                          </div>
                        </div>
                      );
                    })
                  ) : (
                    <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                      Original messages could not be loaded for this conversation.
                    </div>
                  )
                ) : (
                  <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                    Click any cited source chip or imported conversation to inspect verbatim messages here.
                  </div>
                ))}

              {canvasTab === "continuity" && (
                <div className="aw-continuity-panel">
                  <div className="aw-continuity-toolbar">
                    <label className="aw-continuity-toggle">
                      <input
                        type="checkbox"
                        checked={continuityCrossOnly}
                        onChange={(e) => {
                          const next = e.target.checked;
                          setContinuityCrossOnly(next);
                          void loadContinuityClusters(next);
                        }}
                      />
                      <span>Cross-AI only (2+ platforms)</span>
                    </label>
                    <button
                      type="button"
                      className="aw-btn-ghost"
                      disabled={continuityLoading}
                      onClick={() => void loadContinuityClusters(continuityCrossOnly)}
                    >
                      {continuityLoading ? "Scanning…" : "Rescan"}
                    </button>
                  </div>

                  {continuityLoading ? (
                    <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                      Correlating conversations across platforms…
                    </div>
                  ) : continuityClusters.length === 0 ? (
                    <div style={{ color: "var(--aw-text-muted)", fontSize: 13, lineHeight: 1.5 }}>
                      No correlated clusters found yet. Import ChatGPT, Claude, Gemini, or Codex conversations to detect
                      continuing SEEDS and compare how each model understood them.
                    </div>
                  ) : (
                    <div className="aw-continuity-list">
                      {continuityClusters.map((cluster) => {
                        const expanded = selectedClusterId === cluster.cluster_id;
                        return (
                          <div
                            key={cluster.cluster_id}
                            className={`aw-continuity-card ${expanded ? "expanded" : ""}`}
                          >
                            <button
                              type="button"
                              className="aw-continuity-head"
                              onClick={() =>
                                setSelectedClusterId(expanded ? null : cluster.cluster_id)
                              }
                            >
                              <div className="aw-continuity-title">{cluster.topic}</div>
                              <div className="aw-continuity-badges">
                                {cluster.platform_labels.map((pl) => (
                                  <span key={pl} className="aw-continuity-badge">
                                    {pl}
                                  </span>
                                ))}
                                {cluster.handoffs.length > 0 && (
                                  <span className="aw-continuity-badge handoff">
                                    Handoff · {cluster.handoffs[0].gap_hours}h
                                  </span>
                                )}
                                <span className="aw-continuity-meta">
                                  {cluster.conversation_count} threads · {Math.round(cluster.similarity_score * 100)}%
                                </span>
                              </div>
                            </button>

                            {expanded && (
                              <div className="aw-continuity-body">
                                {cluster.shared_concepts.length > 0 && (
                                  <div className="aw-continuity-concepts">
                                    <strong>Shared concepts:</strong> {cluster.shared_concepts.slice(0, 6).join(", ")}
                                  </div>
                                )}

                                <div className="aw-continuity-perspectives">
                                  {cluster.perspectives.map((p) => (
                                    <div key={p.platform} className="aw-perspective-box">
                                      <div className="aw-perspective-head">
                                        <strong>{p.platform_label}</strong>
                                        <span>{p.conversation_count} thread(s)</span>
                                      </div>
                                      {p.highlights.slice(0, 2).map((h, i) => (
                                        <div key={i} className="aw-perspective-quote">
                                          <span className="aw-quote-ref">
                                            {h.title} #{h.ordinal}
                                          </span>
                                          <p>“{h.excerpt}”</p>
                                        </div>
                                      ))}
                                      {p.cautions.slice(0, 1).map((c, i) => (
                                        <div key={`c-${i}`} className="aw-perspective-caution">
                                          <strong>Caveat (#{c.ordinal}):</strong> “{c.excerpt}”
                                        </div>
                                      ))}
                                    </div>
                                  ))}
                                </div>

                                <div className="aw-deliverable-actions">
                                  <button
                                    type="button"
                                    className="aw-btn-ghost"
                                    onClick={() => compareClusterInWorkspace(cluster)}
                                  >
                                    Compare in Workspace
                                  </button>
                                  <button
                                    type="button"
                                    className="aw-btn-primary"
                                    disabled={confirmingClusterId === cluster.cluster_id}
                                    onClick={() => void confirmContinuityCluster(cluster)}
                                  >
                                    {confirmingClusterId === cluster.cluster_id
                                      ? "Confirming…"
                                      : "Confirm as Continuing Seed"}
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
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
                  <>
                    <span style={{ fontSize: 12, color: "var(--aw-text-muted)" }}>
                      {canvasArtifact.signature_state === "signed_valid"
                        ? "✓ Signed"
                        : canvasArtifact.signature_state === "signed_then_edited"
                          ? "Edited since signing"
                          : "Unsigned draft"}
                    </span>
                    <div className="aw-deliverable-actions">
                      <button type="button" className="aw-btn-ghost" onClick={exportCanvasMarkdown}>
                        Export MD
                      </button>
                      <button type="button" className="aw-btn-ghost" onClick={() => void signCanvasArtifact()}>
                        Sign
                      </button>
                    </div>
                  </>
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
    </div>
  );
};
