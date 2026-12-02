import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MarkdownView } from "../components/MarkdownView";

export interface WorkspaceHostCallbacks {
  onOpenSources?: (tab?: string) => void;
  onArtifactSaved?: () => void;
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
  bytes: number;
  preview: string;
  text: string;
}

interface AttachedConversation {
  conversation_id: string;
  title: string;
  platform?: string;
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

type PopoverKind = null | "sessions" | "sources" | "runtime" | "model" | "scope";
type CanvasTab = "preview" | "edit" | "diff" | "source";

const MODEL_PRESETS: Record<string, { label: string; defaultModel: string; models: string[] }> = {
  ollama: {
    label: "Ollama (Local)",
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

const STARTERS = [
  {
    title: "Surface abandoned ideas",
    desc: "Search my archive for high-value ideas and unfinished threads I stopped working on.",
    prompt: "Search my imported archive and highlight promising ideas or unfinished threads I abandoned, citing the original conversations.",
  },
  {
    title: "Draft a structured plan",
    desc: "Synthesize my recent conversations into a concrete, source-backed action plan artifact.",
    prompt: "Search my recent conversations and draft a concise, structured execution plan artifact grounded in what I've already explored.",
  },
  {
    title: "Summarize key decisions",
    desc: "Review decisions across my imported sources and flag contradictions or open questions.",
    prompt: "Review my imported conversations and list the key decisions made so far along with any unresolved questions or contradictions.",
  },
  {
    title: "Inspect archive & next steps",
    desc: "Give me a grounded overview of what is in my workspace and recommend the highest-leverage next step.",
    prompt: "Inspect what conversations and findings are currently in my workspace and suggest the highest-leverage next step.",
  },
];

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

  // Archive source catalog for @-picker
  const [archiveSources, setArchiveSources] = useState<AttachedConversation[]>([]);
  const [sourceQuery, setSourceQuery] = useState("");

  // Compact composer controls (hidden inside sleek popovers)
  const [openPopover, setOpenPopover] = useState<PopoverKind>(null);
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

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);

  // Load initial catalog: sessions, runners, capabilities, archive conversations
  const loadSources = useCallback(async () => {
    try {
      const data = await apiJson<{ conversations?: Array<{ id?: string; conversation_id?: string; title?: string; platform?: string; source_provider?: string }> }>(
        "/api/v2/conversations?limit=80"
      );
      const list = (data.conversations || []).map((c) => ({
        conversation_id: c.conversation_id || c.id || "",
        title: c.title || "Untitled conversation",
        platform: c.platform || c.source_provider || "archive",
      })).filter((c) => Boolean(c.conversation_id));
      setArchiveSources(list);
    } catch {
      // Ignore if unauthenticated yet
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
      // companion disabled or unauthenticated
    }
  }, []);

  useEffect(() => {
    loadSources();
    loadSessions();
    loadCompanionState();
    apiJson<{ runners?: RunnerSpec[] }>("/api/v2/runners")
      .then((d) => setRunners(d.runners || []))
      .catch(() => {});
  }, [loadSources, loadSessions, loadCompanionState]);

  // SSE live events subscription
  useEffect(() => {
    let es: EventSource | null = null;
    try {
      es = new EventSource("/api/v2/events");
      es.addEventListener("connected", () => setSseConnected(true));
      es.addEventListener("proposal.resolved", () => {
        setCanvasConflict(null);
      });
      es.addEventListener("companion.permission_requested", () => {
        loadCompanionState();
      });
      es.addEventListener("companion.job_completed", () => {
        loadCompanionState();
      });
      es.onerror = () => setSseConnected(false);
    } catch {
      setSseConnected(false);
    }
    return () => {
      es?.close();
    };
  }, [loadCompanionState]);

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

  // Auto-scroll on turn updates
  useEffect(() => {
    const el = scrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [turns, companionJobs]);

  // Open an artifact in the Right Canvas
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
        // ignore if artifact missing
      }
    }
  }, []);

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

  // Register imperative bridge for consumer-dashboard.html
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
        void loadSources();
      },
    });
  }, [onRegisterBridge, openArtifactInCanvas, startNewSession, loadSources]);

  // File drop / + upload handler
  const handleFilesSelected = async (files: FileList | File[]) => {
    const arr = Array.from(files).slice(0, 4);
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

  // Dispatch to Local Companion (OpenCode / Goose) OR Built-in SSE Stream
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

    // If OpenCode or Goose selected, dispatch via Companion Job API when paired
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
              `Click the **${runnerId === "opencode" ? "OpenCode" : "Goose"}** pill below to generate a one-time pairing code and connect your local machine, or switch back to **Built-in** to stream immediately.`,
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
          attached_files: currentFiles.map((f) => ({ filename: f.filename, text: f.text, preview: f.preview })),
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

  // Resolve diff / decision proposal with 409 conflict handling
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
      if (canvasProposal?.id === proposalId) {
        setCanvasProposal(resp.proposal);
      }
      if (resp.artifact) {
        setCanvasArtifact(resp.artifact);
        setCanvasEditDraft(resp.artifact.content_md || resp.artifact.content || "");
        callbacks?.onArtifactSaved?.();
      }
      setCanvasNotice(action === "accept" ? "Proposal applied." : "Proposal dismissed.");
    } catch (err) {
      const e = err as Error & { status?: number };
      if (e.status === 409) {
        setCanvasConflict(
          "Conflict (409): This artifact was edited after the proposal was created. Inspect the current version in Preview/Edit before applying."
        );
      } else {
        setCanvasNotice(e.message);
      }
    }
  };

  // Save edits from Right Canvas
  const saveCanvasArtifact = async () => {
    if (!canvasArtifact) return;
    const aid = canvasArtifact.artifact_id || canvasArtifact.id || "";
    if (!aid) return;
    setSavingCanvas(true);
    setCanvasNotice(null);
    try {
      const resp = await apiJson<{ artifact: ArtifactRecord }>(`/api/v2/artifacts/${encodeURIComponent(aid)}`, {
        method: "PUT",
        body: JSON.stringify({
          title: canvasArtifact.title,
          content_md: canvasEditDraft,
        }),
      });
      setCanvasArtifact(resp.artifact);
      setCanvasTab("preview");
      setCanvasNotice(`Saved version ${resp.artifact.current_version || 1}.`);
      callbacks?.onArtifactSaved?.();
    } catch (err) {
      setCanvasNotice((err as Error).message);
    } finally {
      setSavingCanvas(false);
    }
  };

  // Export Markdown from Right Canvas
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

  // Sign artifact via Phase 5 Seed Signature server-side digest bridge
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

  // Request one-time companion pairing code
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

  // Approve / deny companion permission card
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

  const hasCanvasContent = Boolean(canvasArtifact || canvasProposal || canvasSource);
  const pendingPermissionJobs = companionJobs.filter((j) => Boolean(j.pending_permission));

  const runtimeLabel =
    runnerId === "builtin" ? "Built-in" : runnerId === "opencode" ? "OpenCode" : "Goose";
  const scopeLabel =
    scope === "read_only"
      ? "Read-only"
      : scope === "draft_and_propose"
        ? "Draft & Propose"
        : "Project Sandbox";
  const shortModelLabel = `${MODEL_PRESETS[provider]?.label.split(" ")[0] || provider} · ${model}`;

  return (
    <div
      className="aw-root"
      ref={rootRef}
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
      {/* Minimal Single Top Bar */}
      <div className="aw-topbar">
        <div className="aw-topbar-left">
          <div className="aw-session-wrap">
            <button
              type="button"
              className="aw-pill-btn"
              data-aw-pop-trigger="sessions"
              onClick={() => setOpenPopover((p) => (p === "sessions" ? null : "sessions"))}
            >
              <span>{sessionId ? `Session ${sessionId.slice(0, 6)}` : "New session"}</span>
              <span style={{ opacity: 0.6 }}>▾</span>
            </button>
            {openPopover === "sessions" && (
              <div className="aw-popover aw-popover-down">
                <div className="aw-popover-title">Workspace sessions</div>
                <button type="button" className="aw-pop-option" onClick={startNewSession}>
                  <strong>+ Start fresh session</strong>
                  <small>Begin a clean thread without clearing saved artifacts</small>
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

      {/* Main Split: Spacious Full-Height Thread + Slide-Open Right Canvas */}
      <div className="aw-body">
        <div className="aw-stage">
          <div className="aw-thread-scroll" ref={scrollRef}>
            {turns.length === 0 && pendingPermissionJobs.length === 0 ? (
              <div className="aw-empty">
                <div className="aw-empty-mark">SR</div>
                <h2 className="aw-empty-title">Work with your archive.</h2>
                <p className="aw-empty-sub">
                  Ask across imported conversations, attach files or <code>@</code> sources, draft deliverables with diff review, or dispatch OpenCode / Goose locally.
                </p>
                <div className="aw-starter-grid">
                  {STARTERS.map((item) => (
                    <button
                      key={item.title}
                      type="button"
                      className="aw-starter-card"
                      onClick={() => void sendMessage(item.prompt)}
                    >
                      <span className="aw-starter-title">{item.title}</span>
                      <span className="aw-starter-desc">{item.desc}</span>
                    </button>
                  ))}
                </div>
                <div className="aw-quick-links">
                  <button
                    type="button"
                    className="aw-quick-link"
                    onClick={() => callbacks?.onOpenSources?.("upload")}
                  >
                    Upload export
                  </button>
                  <button
                    type="button"
                    className="aw-quick-link"
                    onClick={() => callbacks?.onOpenSources?.("connectors")}
                  >
                    Connect local history (SeedBridge)
                  </button>
                  <button
                    type="button"
                    className="aw-quick-link"
                    onClick={() => callbacks?.onOpenSources?.("web")}
                  >
                    Add web page
                  </button>
                </div>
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
                              <span>📎 {f.filename}</span>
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

                      {/* Clickable Draft Artifact Cards */}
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

                      {/* Clickable Diff & Decision Proposal Cards */}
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

                      {/* Cited Source Evidence Chips */}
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

                {/* Live Companion Permission Cards */}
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

          {/* Sleek Single Bottom Composer */}
          <div className="aw-composer-shell">
            <div className={`aw-composer ${draggingOver ? "dragging" : ""}`}>
              {(attachedConvs.length > 0 || attachedFiles.length > 0) && (
                <div className="aw-attached-row">
                  {attachedConvs.map((c) => (
                    <span key={c.conversation_id} className="aw-attached-chip">
                      <span>@{c.title}</span>
                      <button
                        type="button"
                        aria-label={`Remove ${c.title}`}
                        onClick={() =>
                          setAttachedConvs((prev) =>
                            prev.filter((x) => x.conversation_id !== c.conversation_id)
                          )
                        }
                      >
                        ×
                      </button>
                    </span>
                  ))}
                  {attachedFiles.map((f, idx) => (
                    <span key={`${f.filename}-${idx}`} className="aw-attached-chip">
                      <span>📎 {f.filename}</span>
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
                rows={1}
                value={prompt}
                placeholder={
                  draggingOver
                    ? "Drop files here to attach to this turn…"
                    : "Ask anything across your archive, use @ to cite a source, or drop a file…"
                }
                aria-label="Workspace prompt"
                onChange={(e) => {
                  setPrompt(e.target.value);
                  e.target.style.height = "auto";
                  e.target.style.height = `${Math.min(e.target.scrollHeight, 180)}px`;
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void sendMessage();
                  }
                }}
              />

              <div className="aw-composer-foot">
                <div className="aw-composer-controls">
                  {/* + Attach File */}
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    accept=".json,.pdf,.docx,.xlsx,.html,.txt,.md,.rtf,.csv,.zip,.png,.jpg,.jpeg,.webp"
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
                    title="Attach files (JSON, PDF, DOCX, TXT, MD, images)"
                    disabled={uploadingFile}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    {uploadingFile ? "…" : "+"}
                  </button>

                  {/* @ Mention Archive / SeedBridge Source */}
                  <button
                    type="button"
                    className={`aw-icon-btn ${openPopover === "sources" ? "open" : ""}`}
                    title="Attach an imported conversation or SeedBridge source"
                    data-aw-pop-trigger="sources"
                    onClick={() => {
                      void loadSources();
                      setOpenPopover((p) => (p === "sources" ? null : "sources"));
                    }}
                  >
                    @
                  </button>

                  {/* Runtime Pill (Built-in / OpenCode / Goose) */}
                  <button
                    type="button"
                    className={`aw-ctrl-pill ${openPopover === "runtime" ? "open" : ""}`}
                    data-aw-pop-trigger="runtime"
                    onClick={() => setOpenPopover((p) => (p === "runtime" ? null : "runtime"))}
                  >
                    <span>{runtimeLabel}</span>
                    <span style={{ opacity: 0.6 }}>▾</span>
                  </button>

                  {/* Model Pill */}
                  <button
                    type="button"
                    className={`aw-ctrl-pill ${openPopover === "model" ? "open" : ""}`}
                    data-aw-pop-trigger="model"
                    onClick={() => setOpenPopover((p) => (p === "model" ? null : "model"))}
                  >
                    <span>{shortModelLabel}</span>
                    <span style={{ opacity: 0.6 }}>▾</span>
                  </button>

                  {/* Scope Pill */}
                  <button
                    type="button"
                    className={`aw-ctrl-pill ${openPopover === "scope" ? "open" : ""}`}
                    data-aw-pop-trigger="scope"
                    onClick={() => setOpenPopover((p) => (p === "scope" ? null : "scope"))}
                  >
                    <span>{scopeLabel}</span>
                    <span style={{ opacity: 0.6 }}>▾</span>
                  </button>

                  {/* @-Source Picker Popover */}
                  {openPopover === "sources" && (
                    <div className="aw-popover">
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
                            No imported conversations yet. Use SeedBridge or Upload export to bring in history.
                          </div>
                        )}
                      </div>
                    </div>
                  )}

                  {/* Runtime Popover (Built-in / OpenCode / Goose) */}
                  {openPopover === "runtime" && (
                    <div className="aw-popover">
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
                          desc: "Pluggable local coding agent with permission cards and project sandbox.",
                        },
                        {
                          id: "goose" as const,
                          name: "Goose (Apache-2.0 · Local Companion)",
                          desc: "Pluggable local automation & MCP agent with explicit approval gates.",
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
                          {runners.length} server-registered runtimes available
                        </div>
                      )}
                    </div>
                  )}

                  {/* Model Popover */}
                  {openPopover === "model" && (
                    <div className="aw-popover">
                      <div className="aw-popover-title">Model & billing</div>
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
                          {Object.entries(MODEL_PRESETS).map(([k, v]) => (
                            <option key={k} value={k}>
                              {v.label}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="aw-pop-field">
                        <label>Model ID</label>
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
                      <div className="aw-pop-field">
                        <label>Key mode</label>
                        <select
                          className="aw-pop-select"
                          value={billed}
                          onChange={(e) => setBilled(e.target.value as "platform" | "own_key")}
                        >
                          <option value="platform">Managed / Local</option>
                          <option value="own_key">Own API Key (encrypted)</option>
                        </select>
                      </div>
                    </div>
                  )}

                  {/* Scope Popover */}
                  {openPopover === "scope" && (
                    <div className="aw-popover">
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
                          desc: "Draft new artifacts and propose line diffs or decisions for your review.",
                        },
                        {
                          id: "project_sandbox" as const,
                          name: "Project Sandbox (Local Companion)",
                          desc: "Allow OpenCode / Goose to work in an authorized local folder with permission cards.",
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

                {/* Send / Stop button */}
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
        </div>

        {/* Slide-Open Right Canvas (CLOSED by default; opens on Artifact / Diff / Source click) */}
        {canvasOpen && (
          <aside className="aw-canvas" aria-label="Deliverable and source canvas">
            <div className="aw-canvas-head">
              <span className="aw-canvas-title">
                {canvasTab === "source"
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
              {(["preview", "edit", "diff", "source"] as CanvasTab[]).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  role="tab"
                  aria-selected={canvasTab === tab}
                  className={`aw-canvas-tab ${canvasTab === tab ? "active" : ""}`}
                  onClick={() => setCanvasTab(tab)}
                >
                  {tab === "preview"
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

              {canvasTab === "preview" && (
                canvasArtifact ? (
                  <MarkdownView content={canvasArtifact.content_md || canvasArtifact.content || ""} />
                ) : (
                  <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                    Click any draft or artifact card in the thread to preview it here.
                  </div>
                )
              )}

              {canvasTab === "edit" && (
                canvasArtifact ? (
                  <textarea
                    className="aw-canvas-editor"
                    value={canvasEditDraft}
                    onChange={(e) => setCanvasEditDraft(e.target.value)}
                    aria-label="Edit artifact markdown"
                  />
                ) : (
                  <div style={{ color: "var(--aw-text-muted)", fontSize: 13 }}>
                    No artifact loaded to edit yet.
                  </div>
                )
              )}

              {canvasTab === "diff" && (
                canvasProposal?.diff_text ? (
                  <div className="aw-diff">
                    {canvasProposal.diff_text.split("\n").map((line, i) => {
                      const cls = line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")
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
                )
              )}

              {canvasTab === "source" && (
                canvasSource ? (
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
                    Click any source citation chip in the thread to inspect the verbatim archived conversation here.
                  </div>
                )
              )}
            </div>

            {/* Contextual Canvas Footer */}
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
    </div>
  );
};
