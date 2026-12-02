import React, { useEffect, useState } from "react";
import {
  api,
  ApiError,
  ArtifactRecord,
  ConversationSummary,
  PermissionCardEvent,
  RunnerSpec,
  streamWorkTurn,
  WorkProposal,
  WorkSessionSummary,
  WorkTurn,
} from "../lib/api";
import { DiffViewer } from "../components/DiffViewer";

interface WorkspaceViewProps {
  seedPrompt?: string;
  permissionCards: PermissionCardEvent[];
  onPermissionHandled: (requestId: string) => void;
  runners: RunnerSpec[];
}

export const WorkspaceView: React.FC<WorkspaceViewProps> = ({
  seedPrompt = "",
  permissionCards,
  onPermissionHandled,
  runners,
}) => {
  const [sessions, setSessions] = useState<WorkSessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<WorkTurn[]>([]);
  const [proposals, setProposals] = useState<WorkProposal[]>([]);
  const [activeArtifact, setActiveArtifact] = useState<ArtifactRecord | null>(null);
  const [recentSources, setRecentSources] = useState<ConversationSummary[]>([]);

  const [prompt, setPrompt] = useState(seedPrompt);
  const [provider, setProvider] = useState("ollama");
  const [model, setModel] = useState("qwen2.5:7b");
  const [billed, setBilled] = useState<"platform" | "own_key">("platform");
  const [toolMode, setToolMode] = useState<"read_only" | "draft_and_propose">("draft_and_propose");

  const [streaming, setStreaming] = useState(false);
  const [streamingText, setStreamingText] = useState("");
  const [liveTools, setLiveTools] = useState<Array<{ id: string; tool: string; status: string }>>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Inline artifact editor state
  const [draftTitle, setDraftTitle] = useState("");
  const [draftContent, setDraftContent] = useState("");
  const [savingArtifact, setSavingArtifact] = useState(false);

  useEffect(() => {
    if (seedPrompt) setPrompt(seedPrompt);
  }, [seedPrompt]);

  const refreshSidebar = async () => {
    try {
      const [sessRes, convRes] = await Promise.all([
        api.listWorkSessions(),
        api.listConversations("", 12, 0),
      ]);
      setSessions(sessRes.sessions);
      setRecentSources(convRes.conversations);
    } catch {
      // ignore if empty
    }
  };

  useEffect(() => {
    void refreshSidebar();
  }, []);

  const loadSession = async (sessionId: string) => {
    setError("");
    try {
      const data = await api.getWorkSession(sessionId);
      setActiveSessionId(sessionId);
      setTurns(data.turns);
      setProposals(data.proposals);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load session");
    }
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || streaming) return;
    const text = prompt.trim();
    setPrompt("");
    setError("");
    setNotice("");
    setStreaming(true);
    setStreamingText("");
    setLiveTools([]);
    setTurns((prev) => [
      ...prev,
      { id: `local-${Date.now()}`, ordinal: prev.length, role: "user", content: text, tool_trace: [], cited_sources: [] },
    ]);

    let sid = activeSessionId;
    await streamWorkTurn(
      { prompt: text, session_id: activeSessionId, provider, model, billed, tool_mode: toolMode },
      {
        onSession: (id) => {
          sid = id;
          setActiveSessionId(id);
        },
        onDelta: (delta) => setStreamingText((prev) => prev + delta),
        onToolCall: (ev) =>
          setLiveTools((prev) => [...prev, { id: ev.id, tool: ev.tool, status: "running" }]),
        onToolResult: (ev) =>
          setLiveTools((prev) =>
            prev.map((item) => (item.id === ev.id ? { ...item, status: ev.ok ? "ok" : "blocked" } : item))
          ),
        onDraftCreated: (art) => {
          setActiveArtifact(art);
          setDraftTitle(art.title);
          setDraftContent(art.content_md);
          setNotice(`Saved draft artifact "${art.title}" (v${art.current_version}).`);
        },
        onProposalCreated: (prop) => setProposals((prev) => [...prev, prop]),
        onDone: async (payload) => {
          setStreaming(false);
          setStreamingText("");
          if (payload?.session_id || sid) {
            await loadSession(payload?.session_id || sid!);
          }
          await refreshSidebar();
        },
        onError: (detail) => {
          setStreaming(false);
          setError(detail);
        },
      }
    );
  };

  const handleResolveProposal = async (proposalId: string, action: "accept" | "dismiss") => {
    setError("");
    setNotice("");
    try {
      const res = await api.resolveProposal(proposalId, action);
      setProposals((prev) => prev.map((p) => (p.id === proposalId ? res.proposal : p)));
      if (res.artifact) {
        setActiveArtifact(res.artifact);
        setDraftTitle(res.artifact.title);
        setDraftContent(res.artifact.content_md);
        setNotice(`Applied revision to "${res.artifact.title}" (v${res.artifact.current_version}).`);
      } else if (res.decision) {
        setNotice(`Recorded decision: "${res.decision.statement}"`);
      } else {
        setNotice("Proposal dismissed.");
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setError(`Conflict (409): ${err.message}`);
      } else {
        setError(err instanceof Error ? err.message : "Could not resolve proposal");
      }
    }
  };

  const handleSaveArtifact = async () => {
    if (!draftTitle.trim() || !draftContent.trim()) return;
    setSavingArtifact(true);
    setError("");
    try {
      const res = activeArtifact
        ? await api.updateArtifact(activeArtifact.id, { title: draftTitle, content_md: draftContent })
        : await api.createArtifact({ kind: "plan", title: draftTitle, content_md: draftContent });
      setActiveArtifact(res.artifact);
      setNotice(`Saved "${res.artifact.title}" (v${res.artifact.current_version}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save artifact");
    } finally {
      setSavingArtifact(false);
    }
  };

  const handlePermission = async (card: PermissionCardEvent, behavior: "allow" | "deny") => {
    try {
      await api.decideCompanionPermission(card.job_id, card.request_id, behavior, card.generation);
      onPermissionHandled(card.request_id);
      setNotice(`Permission ${behavior === "allow" ? "allowed once" : "denied"} for ${card.tool}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Permission update failed");
    }
  };

  const pendingProposals = proposals.filter((p) => p.status === "pending");

  return (
    <div className="workspace-grid">
      {/* Left Rail: Sessions & Archive Sources */}
      <aside className="stack" aria-label="Workspace context rail">
        <div className="card stack">
          <div className="card-header">
            <h2 className="card-title">Work Sessions</h2>
            <button
              type="button"
              className="btn"
              onClick={() => {
                setActiveSessionId(null);
                setTurns([]);
                setProposals([]);
              }}
            >
              New
            </button>
          </div>
          {sessions.length === 0 ? (
            <div className="banner-info">Start a conversation to persist session turns and proposals.</div>
          ) : (
            <div className="stack">
              {sessions.slice(0, 8).map((s) => (
                <button
                  key={s.id}
                  type="button"
                  className={`list-btn ${activeSessionId === s.id ? "selected" : ""}`}
                  onClick={() => void loadSession(s.id)}
                >
                  <span className="mono">{s.model_id || s.runtime_kind}</span>
                  <span className="metric-label">{s.updated_at}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="card stack">
          <div className="card-header">
            <h2 className="card-title">Recent Sources</h2>
            <span className="nav-badge">{recentSources.length}</span>
          </div>
          {recentSources.length === 0 ? (
            <div className="banner-info">Import a JSON export in Library to ground workspace work.</div>
          ) : (
            <div className="stack">
              {recentSources.slice(0, 6).map((c) => (
                <button
                  key={c.id}
                  type="button"
                  className="list-btn"
                  onClick={() => setPrompt(`Read "${c.title}" and outline the decisions and open next steps.`)}
                >
                  <strong>{c.title}</strong>
                  <span className="metric-label">
                    {c.platform} · {c.depth} msgs
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      </aside>

      {/* Center Pane: Streaming Work Studio */}
      <section className="card stack" aria-label="Streaming Work Studio">
        <div className="card-header">
          <div>
            <h2 className="card-title">Work Studio</h2>
            <span className="metric-label">
              {runners.length} registered runtimes · model-agnostic streaming + governed tools
            </span>
          </div>
          <span className={`pill ${toolMode === "draft_and_propose" ? "pill-green" : ""}`}>
            {toolMode === "draft_and_propose" ? "Draft & Propose" : "Read-only"}
          </span>
        </div>

        {/* Model & Tool Scope Controls */}
        <div className="row">
          <select className="select" style={{ width: "auto" }} value={provider} onChange={(e) => setProvider(e.target.value)} aria-label="Model provider">
            <option value="ollama">Ollama (Local)</option>
            <option value="gemini">Google Gemini</option>
            <option value="anthropic">Anthropic Claude</option>
            <option value="openai">OpenAI</option>
          </select>
          <input
            className="input"
            style={{ flex: 1, minWidth: 150 }}
            value={model}
            onChange={(e) => setModel(e.target.value)}
            placeholder="Model ID (e.g. gemini-2.5-pro, qwen2.5:7b)"
            aria-label="Model identifier"
          />
          <select className="select" style={{ width: "auto" }} value={billed} onChange={(e) => setBilled(e.target.value as "platform" | "own_key")} aria-label="Billing mode">
            <option value="platform">Managed</option>
            <option value="own_key">Own API Key</option>
          </select>
          <select className="select" style={{ width: "auto" }} value={toolMode} onChange={(e) => setToolMode(e.target.value as "read_only" | "draft_and_propose")} aria-label="Tool permission mode">
            <option value="read_only">Read-only</option>
            <option value="draft_and_propose">Draft & Propose</option>
          </select>
        </div>

        {/* Live Companion Permission Cards */}
        {permissionCards.map((card) => (
          <div key={card.request_id} className="banner-info stack">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <strong>Companion permission requested: {card.tool}</strong>
              <span className="pill pill-amber">Waiting for approval</span>
            </div>
            <div>{card.summary}</div>
            <div className="row">
              <button type="button" className="btn btn-primary" onClick={() => void handlePermission(card, "allow")}>
                Allow once
              </button>
              <button type="button" className="btn btn-danger" onClick={() => void handlePermission(card, "deny")}>
                Deny
              </button>
            </div>
          </div>
        ))}

        {error && <div className="banner-error">{error}</div>}
        {notice && <div className="banner-info">{notice}</div>}

        <div className="turn-list">
          {turns.length === 0 && !streaming && (
            <div className="banner-info">
              Ask a question across your imported archive, read a saved artifact, or request a draft plan or revision.
              Archive text is always treated as untrusted data, and proposals require your approval before changing project memory.
            </div>
          )}
          {turns.map((t) => (
            <div key={t.id} className={`turn-bubble ${t.role}`}>
              <div className="turn-meta">
                <span>{t.role === "user" ? "You" : "Workspace Assistant"}</span>
                {t.cited_sources?.length > 0 && (
                  <span>{t.cited_sources.length} cited source(s)</span>
                )}
              </div>
              <div>{t.content}</div>
              {t.tool_trace?.length > 0 && (
                <div className="row" style={{ marginTop: 8 }}>
                  {t.tool_trace.map((tr, i) => (
                    <span key={i} className={`pill ${tr.ok ? "" : "pill-danger"}`}>
                      {tr.tool} ({tr.ok ? "ok" : "blocked"})
                    </span>
                  ))}
                </div>
              )}
              {t.cited_sources?.length > 0 && (
                <div className="row" style={{ marginTop: 6 }}>
                  {t.cited_sources.map((src) => (
                    <span key={src.conversation_id} className="pill pill-purple">
                      Source: {src.title} {src.messages?.length ? `(msgs ${src.messages.join(", ")})` : ""}
                    </span>
                  ))}
                </div>
              )}
            </div>
          ))}
          {streaming && (
            <div className="turn-bubble assistant">
              <div className="turn-meta">
                <span>Workspace Assistant</span>
                <span className="pill pill-green">Streaming</span>
              </div>
              {liveTools.length > 0 && (
                <div className="row" style={{ marginBottom: 8 }}>
                  {liveTools.map((lt) => (
                    <span key={lt.id} className="pill">
                      {lt.tool}: {lt.status}
                    </span>
                  ))}
                </div>
              )}
              <div>{streamingText || "Thinking…"}</div>
            </div>
          )}
        </div>

        <form className="stack" onSubmit={handleSend}>
          <textarea
            className="textarea"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Continue an idea, inspect sources, draft a plan, or propose a revision…"
            aria-label="Workspace prompt"
          />
          <div className="row" style={{ justifyContent: "space-between" }}>
            <span className="metric-label">SSE streaming · session auto-persisted</span>
            <button type="submit" className="btn btn-primary" disabled={streaming || !prompt.trim()}>
              {streaming ? "Running…" : "Send to Workspace"}
            </button>
          </div>
        </form>
      </section>

      {/* Right Pane: Proposals with Unified Diffs + Live Artifact Editor */}
      <aside className="stack" aria-label="Proposals and work artifacts">
        {pendingProposals.length > 0 && (
          <div className="card stack">
            <div className="card-header">
              <h2 className="card-title">Waiting for Your Decision</h2>
              <span className="pill pill-amber">{pendingProposals.length} pending</span>
            </div>
            {pendingProposals.map((p) => (
              <div key={p.id} className="stack" style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{p.kind === "artifact_revision" ? `Revision: ${p.payload.title}` : "Proposed Decision"}</strong>
                  <span className="pill">{p.kind}</span>
                </div>
                {p.kind === "artifact_revision" ? (
                  <>
                    {p.payload.summary && <div className="metric-label">{p.payload.summary}</div>}
                    <DiffViewer diff={p.payload.unified_diff || ""} />
                  </>
                ) : (
                  <div className="quote-box">
                    {p.payload.statement}
                    {p.payload.rationale ? `\n\nRationale: ${p.payload.rationale}` : ""}
                  </div>
                )}
                <div className="row">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => void handleResolveProposal(p.id, "accept")}
                  >
                    {p.kind === "artifact_revision" ? "Apply revision" : "Record decision"}
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void handleResolveProposal(p.id, "dismiss")}
                  >
                    Dismiss
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        <div className="card stack">
          <div className="card-header">
            <h2 className="card-title">Work Artifact</h2>
            {activeArtifact && (
              <span
                className={`pill ${
                  activeArtifact.signature_state === "signed_valid"
                    ? "pill-green"
                    : activeArtifact.signature_state === "signed_then_edited"
                      ? "pill-amber"
                      : ""
                }`}
              >
                v{activeArtifact.current_version} · {activeArtifact.signature_state.replaceAll("_", " ")}
              </span>
            )}
          </div>
          <input
            className="input"
            value={draftTitle}
            onChange={(e) => setDraftTitle(e.target.value)}
            placeholder="Artifact title (plan, brief, report, spec)"
            aria-label="Artifact title"
          />
          <textarea
            className="textarea"
            style={{ minHeight: 200 }}
            value={draftContent}
            onChange={(e) => setDraftContent(e.target.value)}
            placeholder="Write or refine durable project work here…"
            aria-label="Artifact markdown content"
          />
          <div className="row" style={{ justifyContent: "space-between" }}>
            <span className="metric-label">
              {activeArtifact?.evidence_manifest?.length
                ? `${activeArtifact.evidence_manifest.length} linked source(s)`
                : "Versioned & SHA-256 hashed"}
            </span>
            <button
              type="button"
              className="btn btn-outline"
              disabled={savingArtifact || !draftTitle.trim() || !draftContent.trim()}
              onClick={() => void handleSaveArtifact()}
            >
              {savingArtifact ? "Saving…" : activeArtifact ? "Save New Version" : "Save Artifact"}
            </button>
          </div>
        </div>
      </aside>
    </div>
  );
};
