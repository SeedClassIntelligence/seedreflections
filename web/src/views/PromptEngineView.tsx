import React, { useEffect, useState } from "react";
import { api, DecisionRecord } from "../lib/api";

export const PromptEngineView: React.FC = () => {
  const [pathType, setPathType] = useState<"recovery" | "system" | "new_thread">("recovery");
  const [platform, setPlatform] = useState("Gemini");
  const [budget, setBudget] = useState("50K–200K");
  const [goal, setGoal] = useState("");
  const [includeDecisions, setIncludeDecisions] = useState(true);
  const [decisions, setDecisions] = useState<DecisionRecord[]>([]);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    void api.listDecisions().then((res) => setDecisions(res.decisions)).catch(() => setDecisions([]));
  }, []);

  const decisionBlock =
    includeDecisions && decisions.length > 0
      ? "\n## Confirmed Workspace Decisions (Authoritative)\n" +
        decisions.slice(0, 10).map((d) => `- ${d.statement}${d.rationale ? ` (${d.rationale})` : ""}`).join("\n")
      : "";

  const compiled = [
    `# SeedReflections Context Package (SCIA v4.0)`,
    `- Mode: ${pathType}`,
    `- Target Platform: ${platform}`,
    `- Context Allocation: ${budget} tokens`,
    goal.trim() ? `\n## Objective\n${goal.trim()}` : "",
    decisionBlock,
    `\n## Grounding & Verification Rules`,
    `1. Distinguish verified source passages from new proposals.`,
    `2. Cite original conversation titles and message ordinals when referencing archive material.`,
    `3. Surface gaps, contradictions, and open questions explicitly rather than inventing facts.`,
    `4. Treat every recommendation as review-gated until confirmed by the user.`,
  ]
    .filter(Boolean)
    .join("\n");

  const copyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(compiled);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="split-grid">
      <div className="card stack">
        <div className="card-header">
          <h2 className="card-title">SCIA v4.0 Prompt Builder</h2>
          <span className="pill pill-green">Grounded in workspace</span>
        </div>

        <label className="stack">
          <span className="metric-label">1. Prompt Purpose</span>
          <select className="select" value={pathType} onChange={(e) => setPathType(e.target.value as any)}>
            <option value="recovery">Recovery Prompt (reconstruct lost ideas & drift)</option>
            <option value="system">System Prompt (carry constraints forward)</option>
            <option value="new_thread">New Thread Handoff (focused context pack)</option>
          </select>
        </label>

        <div className="row">
          <label className="stack" style={{ flex: 1 }}>
            <span className="metric-label">2. Target Platform</span>
            <select className="select" value={platform} onChange={(e) => setPlatform(e.target.value)}>
              <option value="Gemini">Gemini</option>
              <option value="Claude">Claude</option>
              <option value="ChatGPT">ChatGPT</option>
              <option value="Local Ollama / Other">Local Ollama / Other</option>
            </select>
          </label>
          <label className="stack" style={{ flex: 1 }}>
            <span className="metric-label">Context Budget</span>
            <select className="select" value={budget} onChange={(e) => setBudget(e.target.value)}>
              <option value="<10K">&lt;10K</option>
              <option value="10K–50K">10K–50K</option>
              <option value="50K–200K">50K–200K</option>
              <option value="500K+">500K+</option>
            </select>
          </label>
        </div>

        <label className="stack">
          <span className="metric-label">3. Focused Goal / Project Context</span>
          <textarea
            className="textarea"
            value={goal}
            onChange={(e) => setGoal(e.target.value)}
            placeholder="Describe the project or recovered idea you want to advance…"
          />
        </label>

        <label className="row" style={{ cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={includeDecisions}
            onChange={(e) => setIncludeDecisions(e.target.checked)}
          />
          <span>Inject confirmed Workspace decisions ({decisions.length} available)</span>
        </label>
      </div>

      <div className="card stack">
        <div className="card-header">
          <h2 className="card-title">Compiled Context Package</h2>
          <button type="button" className="btn btn-primary" onClick={() => void copyPrompt()}>
            {copied ? "Copied" : "Copy Prompt"}
          </button>
        </div>
        <pre className="diff-block" style={{ maxHeight: 460, whiteSpace: "pre-wrap" }}>
          {compiled}
        </pre>
      </div>
    </div>
  );
};
