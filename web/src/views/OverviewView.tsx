import React, { useEffect, useState } from "react";
import { api, DecisionRecord, OverviewResponse, RunnerSpec } from "../lib/api";

interface OverviewViewProps {
  runners: RunnerSpec[];
}

export const OverviewView: React.FC<OverviewViewProps> = ({ runners }) => {
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [decisions, setDecisions] = useState<DecisionRecord[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    void Promise.all([api.getOverview(), api.listDecisions()])
      .then(([ov, dec]) => {
        setOverview(ov);
        setDecisions(dec.decisions);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load overview"));
  }, []);

  if (error) return <div className="banner-error">{error}</div>;
  if (!overview) return <div className="banner-info">Loading workspace coverage…</div>;

  return (
    <div className="stack">
      <div className="metrics-grid">
        <div className="card">
          <div className="metric-label">Conversations</div>
          <div className="metric-value">{overview.conversations}</div>
        </div>
        <div className="card">
          <div className="metric-label">Total Messages</div>
          <div className="metric-value">{overview.messages}</div>
        </div>
        <div className="card">
          <div className="metric-label">Unreadable Gaps</div>
          <div className="metric-value">{overview.unreadable_conversations}</div>
        </div>
        <div className="card">
          <div className="metric-label">Pending Review</div>
          <div className="metric-value">{overview.pending_candidates}</div>
        </div>
        <div className="card">
          <div className="metric-label">Accepted Findings</div>
          <div className="metric-value">{overview.accepted_candidates}</div>
        </div>
        <div className="card">
          <div className="metric-label">Confirmed Decisions</div>
          <div className="metric-value">{decisions.length}</div>
        </div>
      </div>

      <div className="split-grid">
        <div className="card stack">
          <div className="card-header">
            <h2 className="card-title">Dynamic Source Coverage</h2>
            <span className="metric-label">Derived live from archive</span>
          </div>
          {overview.source_coverage.length === 0 ? (
            <div className="banner-info">No sources imported yet.</div>
          ) : (
            <div className="stack">
              {overview.source_coverage.map((row) => (
                <div key={row.platform} className="list-btn" style={{ cursor: "default" }}>
                  <div className="row" style={{ justifyContent: "space-between", width: "100%" }}>
                    <strong>{row.platform}</strong>
                    {row.unreadable > 0 ? (
                      <span className="pill pill-amber">{row.unreadable} unreadable</span>
                    ) : (
                      <span className="pill pill-green">complete</span>
                    )}
                  </div>
                  <span className="metric-label mono">
                    {row.conversations} conversations · {row.messages} messages · {row.analyzed} analyzed
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="card stack">
          <div className="card-header">
            <h2 className="card-title">Confirmed Decisions Register</h2>
            <span className="nav-badge">{decisions.length}</span>
          </div>
          {decisions.length === 0 ? (
            <div className="banner-info">Accepted Workspace decisions appear here with attribution and rationale.</div>
          ) : (
            <div className="stack">
              {decisions.map((d) => (
                <div key={d.id} className="list-btn" style={{ cursor: "default" }}>
                  <strong>{d.statement}</strong>
                  {d.rationale && <span className="metric-label">{d.rationale}</span>}
                  <span className="metric-label mono">
                    {d.origin} · accepted by {d.accepted_by} · {d.accepted_at}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="card stack">
        <div className="card-header">
          <h2 className="card-title">Registered Pluggable Execution Runtimes</h2>
          <span className="metric-label">Model inference and tool execution remain strictly separated</span>
        </div>
        <div className="metrics-grid">
          {runners.map((r) => (
            <div key={r.id} className="list-btn" style={{ cursor: "default" }}>
              <div className="row" style={{ justifyContent: "space-between", width: "100%" }}>
                <strong>{r.display_name}</strong>
                <span className="pill">{r.license}</span>
              </div>
              <span className="metric-label">Location: {r.execution_location}</span>
              <span className="metric-label mono">Scopes: {r.allowed_scopes.join(", ")}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
