import React, { useEffect, useState } from "react";
import { api, PermissionCardEvent, RunnerSpec, SessionBootstrap } from "./lib/api";
import { WorkspaceView } from "./views/WorkspaceView";
import { LibraryView } from "./views/LibraryView";
import { ReviewInboxView } from "./views/ReviewInboxView";
import { OverviewView } from "./views/OverviewView";
import { PromptEngineView } from "./views/PromptEngineView";

type TabId = "workspace" | "review" | "library" | "overview" | "prompts";

const NAV_ITEMS: Array<{ id: TabId; label: string }> = [
  { id: "workspace", label: "Workspace" },
  { id: "review", label: "Review Inbox" },
  { id: "library", label: "Library & Intake" },
  { id: "overview", label: "Overview" },
  { id: "prompts", label: "Prompt Engine" },
];

export const App: React.FC = () => {
  const [bootstrap, setBootstrap] = useState<SessionBootstrap | null>(null);
  const [bootError, setBootError] = useState("");
  const [activeTab, setActiveTab] = useState<TabId>("workspace");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [runners, setRunners] = useState<RunnerSpec[]>([]);
  const [seedPrompt, setSeedPrompt] = useState("");
  const [permissionCards, setPermissionCards] = useState<PermissionCardEvent[]>([]);
  const [sseConnected, setSseConnected] = useState(false);

  // Single unauthenticated-safe bootstrap call — zero 401 burst on initial load.
  useEffect(() => {
    void api
      .bootstrapSession()
      .then((res) => setBootstrap(res))
      .catch((err) => setBootError(err instanceof Error ? err.message : "Could not reach SeedReflections API"));
  }, []);

  useEffect(() => {
    if (!bootstrap?.session.authenticated) return;
    void api.listRunners().then((r) => setRunners(r.runners)).catch(() => setRunners([]));

    const source = new EventSource("/api/v2/events");
    source.addEventListener("connected", () => setSseConnected(true));
    source.addEventListener("companion.permission_requested", (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data);
        const card = parsed.payload as PermissionCardEvent;
        if (card?.request_id) {
          setPermissionCards((prev) =>
            prev.some((p) => p.request_id === card.request_id) ? prev : [...prev, card]
          );
        }
      } catch {
        // ignore malformed event
      }
    });
    source.onerror = () => setSseConnected(false);
    return () => source.close();
  }, [bootstrap?.session.authenticated]);

  if (bootError) {
    return (
      <main className="view-body" style={{ maxWidth: 620, margin: "64px auto" }}>
        <div className="card stack">
          <h1 className="view-title">SeedReflections Unavailable</h1>
          <div className="banner-error">{bootError}</div>
        </div>
      </main>
    );
  }

  if (!bootstrap) {
    return (
      <main className="view-body" style={{ maxWidth: 620, margin: "64px auto" }}>
        <div className="card">Connecting to SeedReflections…</div>
      </main>
    );
  }

  if (!bootstrap.session.authenticated) {
    return (
      <main className="view-body" style={{ maxWidth: 520, margin: "80px auto" }}>
        <div className="card stack">
          <div className="brand-mark">
            <span className="seed">Seed</span>Reflections
          </div>
          <h1 className="view-title">Sign in to open your Workspace</h1>
          <p className="metric-label">
            This hosted deployment requires authentication before accessing workspace archives, review items, or artifacts.
          </p>
          <div className="row">
            <a className="btn btn-primary" href="/auth.html?mode=login">
              Sign In
            </a>
            <a className="btn btn-outline" href="/auth.html?mode=signup&plan=free">
              Create Free Account
            </a>
          </div>
        </div>
      </main>
    );
  }

  const currentLabel = NAV_ITEMS.find((n) => n.id === activeTab)?.label || "Workspace";

  return (
    <div className="app-shell">
      <div
        className={`drawer-backdrop ${drawerOpen ? "open" : ""}`}
        onClick={() => setDrawerOpen(false)}
        aria-hidden="true"
      />

      <nav className={`nav-rail ${drawerOpen ? "open" : ""}`} aria-label="Primary navigation">
        <div className="brand-row">
          <span className="brand-mark">
            <span className="seed">Seed</span>Reflections
          </span>
          <span className="pill">{bootstrap.session.plan_tier}</span>
        </div>

        <div className="nav-section-label">Operating Surface</div>
        {NAV_ITEMS.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`nav-item ${activeTab === item.id ? "active" : ""}`}
            onClick={() => {
              setActiveTab(item.id);
              setDrawerOpen(false);
            }}
          >
            <span>{item.label}</span>
            {item.id === "workspace" && permissionCards.length > 0 && (
              <span className="nav-badge">{permissionCards.length}</span>
            )}
          </button>
        ))}

        <div className="nav-footer">
          <div>
            <span className="status-dot" />
            {sseConnected ? "Live SSE connected" : "Connecting events…"}
          </div>
          <div className="mono">mode: {bootstrap.session.mode}</div>
          <div className="mono">workspace: {bootstrap.session.workspace_id}</div>
        </div>
      </nav>

      <div className="main-column">
        <header className="top-bar">
          <div className="top-bar-left">
            <button
              type="button"
              className="mobile-menu-btn"
              onClick={() => setDrawerOpen((v) => !v)}
              aria-label="Toggle navigation menu"
            >
              Menu
            </button>
            <h1 className="view-title">{currentLabel}</h1>
          </div>
          <div className="row">
            <span className="pill">{bootstrap.session.role || "owner"}</span>
            <span className="pill pill-green">{bootstrap.capabilities.runtime}</span>
          </div>
        </header>

        <main className="view-body">
          {activeTab === "workspace" && (
            <WorkspaceView
              seedPrompt={seedPrompt}
              permissionCards={permissionCards}
              onPermissionHandled={(reqId) =>
                setPermissionCards((prev) => prev.filter((c) => c.request_id !== reqId))
              }
              runners={runners}
            />
          )}
          {activeTab === "library" && (
            <LibraryView
              onContinueConversation={(title) => {
                setSeedPrompt(`Read "${title}" from my archive and help me continue this work with next steps.`);
                setActiveTab("workspace");
              }}
            />
          )}
          {activeTab === "review" && <ReviewInboxView />}
          {activeTab === "overview" && <OverviewView runners={runners} />}
          {activeTab === "prompts" && <PromptEngineView />}
        </main>
      </div>
    </div>
  );
};
