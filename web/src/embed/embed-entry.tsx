import React from "react";
import { createRoot, type Root } from "react-dom/client";
import { AgentWorkspace, type WorkspaceBridgeHandle, type WorkspaceHostCallbacks } from "./AgentWorkspace";
import "./agent-workspace.css";

interface GlobalWorkspaceApi {
  mount: (container: HTMLElement, callbacks?: WorkspaceHostCallbacks) => void;
  unmount: () => void;
  setFocusSeed: (seed: { seed_id: string; title: string } | null) => void;
  attachConversation: (conv: { conversation_id: string; title: string; platform?: string }) => void;
  openArtifact: (artifactId: string) => void;
  clearSession: () => void;
  reloadSources: () => void;
  searchLibrary: (query: string) => void;
  setActiveProject: (project: { project_id: string; name: string; description?: string } | null) => void;
}

let mountedRoot: Root | null = null;
let activeHandle: WorkspaceBridgeHandle | null = null;

const api: GlobalWorkspaceApi = {
  mount(container: HTMLElement, callbacks?: WorkspaceHostCallbacks) {
    if (mountedRoot) {
      mountedRoot.unmount();
      mountedRoot = null;
    }
    mountedRoot = createRoot(container);
    mountedRoot.render(
      <React.StrictMode>
        <AgentWorkspace
          callbacks={callbacks}
          onRegisterBridge={(handle) => {
            activeHandle = handle;
          }}
        />
      </React.StrictMode>
    );
  },
  unmount() {
    if (mountedRoot) {
      mountedRoot.unmount();
      mountedRoot = null;
      activeHandle = null;
    }
  },
  setFocusSeed(seed) {
    activeHandle?.setFocusSeed(seed);
  },
  attachConversation(conv) {
    activeHandle?.attachConversation(conv);
  },
  openArtifact(artifactId) {
    activeHandle?.openArtifact(artifactId);
  },
  clearSession() {
    activeHandle?.clearSession();
  },
  reloadSources() {
    activeHandle?.reloadSources();
  },
  searchLibrary(query) {
    activeHandle?.searchLibrary(query);
  },
  setActiveProject(project) {
    activeHandle?.setActiveProject(project);
  },
};

(window as unknown as { SeedAgentWorkspace?: GlobalWorkspaceApi }).SeedAgentWorkspace = api;
