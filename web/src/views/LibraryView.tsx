import React, { useEffect, useState } from "react";
import { api, ConversationSummary, MessageRecord } from "../lib/api";

interface LibraryViewProps {
  onContinueConversation: (title: string) => void;
}

export const LibraryView: React.FC<LibraryViewProps> = ({ onContinueConversation }) => {
  const [query, setQuery] = useState("");
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<{ conversation: ConversationSummary; messages: MessageRecord[] } | null>(null);
  const [uploadStatus, setUploadStatus] = useState("");
  const [error, setError] = useState("");

  const fetchList = async (q = query) => {
    setError("");
    try {
      const res = await api.listConversations(q, 100, 0);
      setConversations(res.conversations);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed");
    }
  };

  useEffect(() => {
    void fetchList("");
  }, []);

  const openConversation = async (id: string) => {
    try {
      const data = await api.getConversation(id);
      setSelected(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load conversation");
    }
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setError("");
    setUploadStatus(`Uploading ${file.name}…`);
    try {
      const { job_id } = await api.uploadJsonExport(file);
      for (let i = 0; i < 60; i++) {
        const job = await api.getImportJob(job_id);
        setUploadStatus(`${job.filename}: ${job.stage} (${job.progress}%)`);
        if (job.status === "completed") {
          const cov = job.result?.coverage;
          setUploadStatus(
            `Imported ${cov?.processed ?? 0} of ${cov?.detected ?? 0} conversations (${cov?.status ?? "complete"}${
              cov?.unreadable_count ? `, ${cov.unreadable_count} unreadable` : ""
            }).`
          );
          await fetchList(query);
          return;
        }
        if (job.status === "failed") {
          setError(job.error || "Import failed");
          setUploadStatus("");
          return;
        }
        await new Promise((r) => setTimeout(r, 250));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
      setUploadStatus("");
    }
  };

  return (
    <div className="stack">
      <div className="card row" style={{ justifyContent: "space-between" }}>
        <form
          className="row"
          style={{ flex: 1 }}
          onSubmit={(e) => {
            e.preventDefault();
            void fetchList(query);
          }}
        >
          <input
            className="input"
            style={{ maxWidth: 420 }}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Full-text search conversations (FTS5 punctuation-safe)…"
            aria-label="Search conversations"
          />
          <button type="submit" className="btn">
            Search
          </button>
          <span className="metric-label">{total} matching</span>
        </form>
        <label className="btn btn-primary" style={{ cursor: "pointer" }}>
          Upload JSON Export
          <input type="file" accept=".json,application/json" style={{ display: "none" }} onChange={handleUpload} />
        </label>
      </div>

      {uploadStatus && <div className="banner-info">{uploadStatus}</div>}
      {error && <div className="banner-error">{error}</div>}

      <div className="split-grid">
        <div className="card stack">
          <div className="card-header">
            <h2 className="card-title">Conversations</h2>
            <span className="nav-badge">{conversations.length}</span>
          </div>
          {conversations.length === 0 ? (
            <div className="banner-info">No conversations found. Upload a ChatGPT, Claude, or Gemini JSON export above.</div>
          ) : (
            <div className="stack">
              {conversations.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  className={`list-btn ${selected?.conversation.id === c.id ? "selected" : ""}`}
                  onClick={() => void openConversation(c.id)}
                >
                  <div className="row" style={{ justifyContent: "space-between", width: "100%" }}>
                    <strong>{c.title}</strong>
                    {c.coverage_status !== "complete" && <span className="pill pill-amber">{c.coverage_status}</span>}
                  </div>
                  <span className="metric-label">
                    {c.platform} · {c.depth} messages
                  </span>
                  {c.snippet && <span className="metric-label">{c.snippet}</span>}
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="card stack">
          {!selected ? (
            <div className="banner-info">Select a conversation to read its normalized transcript and source ordinals.</div>
          ) : (
            <>
              <div className="card-header">
                <div>
                  <h2 className="card-title">{selected.conversation.title}</h2>
                  <span className="metric-label">
                    {selected.conversation.platform} · {selected.messages.length} messages
                  </span>
                </div>
                <button
                  type="button"
                  className="btn btn-outline"
                  onClick={() => onContinueConversation(selected.conversation.title)}
                >
                  Continue in Workspace
                </button>
              </div>
              {selected.messages.length === 0 ? (
                <div className="banner-info">No readable messages were recovered from this conversation (gap preserved transparently).</div>
              ) : (
                <div className="stack">
                  {selected.messages.map((m) => (
                    <div key={m.id} className={`turn-bubble ${m.role === "user" ? "user" : ""}`}>
                      <div className="turn-meta">
                        <span>{m.role}</span>
                        <span className="mono">msg #{m.ordinal}</span>
                      </div>
                      <div>{m.content}</div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
