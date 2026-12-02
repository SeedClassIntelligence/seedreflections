/** Bounded OpenMausBot local companion contract for SeedReflections.
 *
 * This module is deliberately not a product HTTP route. It can only address
 * loopback OpenMausBot and exposes no general file, shell, or browser tool.
 */

export const SOURCE_TOOLS = Object.freeze([
  "search_archive", "read_conversation", "list_findings", "list_ideas",
]);

export function sourceReaderProfile(model, botName = "SeedReflections Reader", selectedOnly = false) {
  if (typeof model !== "string" || !/^[^/\s]+\/[^/\s]+$/.test(model)) {
    throw new TypeError("Model must be an OpenMausBot instance/model selection");
  }
  return {
    version: 1,
    bots: [{
      name: botName, model, approval: "ask", computer: "off",
      // In the OpenAI-compatible driver, restricting the catalog disables
      // the find_tool bridge. list_models is a harmless one-turn heartbeat
      // while an optional MCP server finishes joining the session.
      tools: { allow: ["native:ask_user", "mcp:agents:list_models",
        ...(selectedOnly ? ["read_conversation"] : SOURCE_TOOLS)
          .map((name) => `mcp:seedreflections:${name}`)] },
    }],
  };
}

export class LocalCompanion {
  constructor(baseUrl, fetcher = fetch) {
    const parsed = new URL(baseUrl);
    if (parsed.protocol !== "http:" || parsed.hostname !== "127.0.0.1" ||
        parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== "/") {
      throw new TypeError("Local companion must use a plain 127.0.0.1 HTTP origin");
    }
    this.baseUrl = parsed.origin;
    this.fetcher = fetcher;
  }

  async messages(threadId) {
    if (!/^[a-zA-Z0-9-]{1,100}$/.test(threadId)) throw new TypeError("Invalid runner thread ID");
    const response = await this.fetcher(`${this.baseUrl}/api/threads/${threadId}/messages?limit=100`);
    if (!response.ok) throw new Error(`Runner messages unavailable: HTTP ${response.status}`);
    const page = await response.json();
    if (!Array.isArray(page.messages)) throw new Error("Runner returned no message list");
    return page.messages;
  }

  async pendingRequest(threadId) {
    const messages = await this.messages(threadId);
    const cardMessage = messages.findLast((message) => message.kind === "options" &&
      message.card?.requestId && !message.card?.answered);
    if (!cardMessage) return null;
    const { requestId, requestType, title, subtitle, options } = cardMessage.card;
    if (!/^[a-zA-Z0-9_-]{16,80}$/.test(requestId)) throw new Error("Invalid runner request ID");
    return { requestId, requestType, title, subtitle, options, messageId: cardMessage.id };
  }

  async respond(threadId, requestId, behavior) {
    if (behavior !== "allow" && behavior !== "deny") throw new TypeError("Only Allow and Deny are supported here");
    const current = await this.pendingRequest(threadId);
    if (!current || current.requestId !== requestId || current.requestType !== "permission") {
      throw new Error("This permission request is no longer pending");
    }
    const response = await this.fetcher(`${this.baseUrl}/api/threads/${threadId}/respond`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ requestId, behavior }),
    });
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(`Runner refused the response: HTTP ${response.status}`);
    return result;
  }

  async sourceActivity(threadId) {
    const messages = await this.messages(threadId);
    return messages.filter((message) => message.kind === "activity" && message.tool?.ok &&
      SOURCE_TOOLS.some((name) => message.tool.name === `seedreflections_${name}`));
  }
}
