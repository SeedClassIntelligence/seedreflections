import React, { useCallback, useEffect, useState } from "react";
import { api, CandidateRecord, ReviewEventRecord } from "../lib/api";

export const ReviewInboxView: React.FC = () => {
  const [status, setStatus] = useState("pending");
  const [items, setItems] = useState<CandidateRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [history, setHistory] = useState<ReviewEventRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async (st = status) => {
    setError("");
    try {
      const res = await api.listCandidates(st, 100, 0);
      setItems(res.candidates);
      setTotal(res.total);
      setSelectedIndex(0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load candidates");
    }
  }, [status]);

  useEffect(() => {
    void load(status);
  }, [status, load]);

  const active = items[selectedIndex] || null;

  useEffect(() => {
    if (!active) {
      setHistory([]);
      return;
    }
    void api.candidateHistory(active.id).then((res) => setHistory(res.events)).catch(() => setHistory([]));
  }, [active]);

  const act = useCallback(
    async (action: "accept" | "defer" | "dismiss") => {
      if (!active || busy) return;
      setBusy(true);
      setError("");
      try {
        await api.reviewCandidate(active.id, action);
        setNotice(`Marked "${active.title}" as ${action}.`);
        await load(status);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Review update failed");
      } finally {
        setBusy(false);
      }
    },
    [active, busy, load, status]
  );

  // Keyboard-first triage: j/k navigate, a accept, d defer, x dismiss
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "j") setSelectedIndex((i) => Math.min(i + 1, Math.max(0, items.length - 1)));
      else if (e.key === "k") setSelectedIndex((i) => Math.max(i - 1, 0));
      else if (e.key === "a") void act("accept");
      else if (e.key === "d") void act("defer");
      else if (e.key === "x") void act("dismiss");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [items.length, act]);

  const runAnalysis = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await api.analyzeArchive();
      setNotice(
        `Analyzed ${res.processed} conversation(s): ${res.pass1_created} rule matches, ${res.links_created} cross-conversation links.`
      );
      await load("pending");
      setStatus("pending");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Analysis failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack">
      <div className="card row" style={{ justifyContent: "space-between" }}>
        <div className="row">
          {(["pending", "deferred", "accepted", "dismissed"] as const).map((st) => (
            <button
              key={st}
              type="button"
              className={`btn ${status === st ? "btn-outline" : ""}`}
              onClick={() => setStatus(st)}
            >
              {st[0].toUpperCase() + st.slice(1)}
            </button>
          ))}
          <span className="metric-label">Showing {items.length} of {total}</span>
        </div>
        <div className="row">
          <span className="metric-label">
            Keys: <span className="kbd">j</span>/<span className="kbd">k</span> move · <span className="kbd">a</span> accept ·{" "}
            <span className="kbd">d</span> defer · <span className="kbd">x</span> dismiss
          </span>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void runAnalysis()}>
            Analyze Archive
          </button>
        </div>
      </div>

      {notice && <div className="banner-info">{notice}</div>}
      {error && <div className="banner-error">{error}</div>}

      <div className="split-grid">
        <div className="card stack">
          <div className="card-header">
            <h2 className="card-title">Candidates ({status})</h2>
            <span className="nav-badge">{total}</span>
          </div>
          {items.length === 0 ? (
            <div className="banner-info">No {status} candidates. Import conversations and run Analyze Archive.</div>
          ) : (
            <div className="stack">
              {items.map((item, idx) => (
                <button
                  key={item.id}
                  type="button"
                  className={`list-btn ${idx === selectedIndex ? "selected" : ""}`}
                  onClick={() => setSelectedIndex(idx)}
                >
                  <div className="row" style={{ justifyContent: "space-between", width: "100%" }}>
                    <strong>{item.title}</strong>
                    <span className="pill">{item.kind}</span>
                  </div>
                  <span className="metric-label">
                    {item.conversation_title || "Conversation"} · msg #{item.message_ordinal ?? 0}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="card stack">
          {!active ? (
            <div className="banner-info">Select a candidate to inspect its exact source passage and decide its status.</div>
          ) : (
            <>
              <div className="card-header">
                <div>
                  <h2 className="card-title">{active.title}</h2>
                  <span className="metric-label">
                    Method: {active.extraction_method === "evidence_rules_v1" ? "Transparent phrase rule match" : "Span-verified AI extraction"}
                  </span>
                </div>
                <span className="pill">{active.status}</span>
              </div>
              <div>{active.interpretation}</div>
              <div>
                <div className="metric-label" style={{ marginBottom: 6 }}>
                  Exact Source Passage ({active.conversation_title} · msg #{active.message_ordinal ?? 0})
                </div>
                <div className="quote-box">{active.excerpt}</div>
              </div>
              {active.status !== "accepted" && (
                <div className="row">
                  <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void act("accept")}>
                    Accept into Memory (a)
                  </button>
                  <button type="button" className="btn" disabled={busy} onClick={() => void act("defer")}>
                    Defer (d)
                  </button>
                  <button type="button" className="btn btn-danger" disabled={busy} onClick={() => void act("dismiss")}>
                    Dismiss (x)
                  </button>
                </div>
              )}
              {history.length > 0 && (
                <div className="stack" style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
                  <span className="metric-label">Immutable Review Ledger</span>
                  {history.map((ev) => (
                    <div key={ev.id} className="metric-label mono">
                      {ev.created_at} · {ev.actor_id}: {ev.previous_status} → {ev.new_status} ({ev.action})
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
