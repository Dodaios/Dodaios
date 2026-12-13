import type { AgentChatCatalog, AgentChatProvider, AgentChatSurface, AgentConnectionRow } from "@/lib/agentChatApi";

/**
 * Where the id of the lead's one conversation is kept between starts, so the
 * front page opens it at once instead of waiting for `/api/agent-chat/lead`,
 * which answers slowly while the backend is busy starting up (seen 1.1 s).
 * The route still answers and corrects a stale id.
 */
const LEAD_SESSION_KEY = "jarvis.agentChat.leadSession.v1";

export function readLeadSessionId(): string | null {
  try {
    return window.localStorage.getItem(LEAD_SESSION_KEY) || null;
  } catch {
    return null; // storage blocked: wait for the route
  }
}

export function writeLeadSessionId(sessionId: string): void {
  try {
    window.localStorage.setItem(LEAD_SESSION_KEY, sessionId);
  } catch {
    /* storage blocked: the next start waits for the route */
  }
}

/** Where the last catalog a surface read is kept between starts. */
function catalogCacheKey(surface: AgentChatSurface): string {
  return `jarvis.agentChat.catalog.${surface}.v1`;
}

interface CatalogSnapshot {
  catalog: AgentChatCatalog;
  connections: AgentConnectionRow[];
}

export function readCatalogSnapshot(surface: AgentChatSurface): CatalogSnapshot | null {
  try {
    const raw = window.localStorage.getItem(catalogCacheKey(surface));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<CatalogSnapshot>;
    if (!parsed.catalog || !Array.isArray(parsed.catalog.providers)) return null;
    return {
      catalog: parsed.catalog,
      connections: Array.isArray(parsed.connections) ? parsed.connections : [],
    };
  } catch {
    return null; // storage blocked or a damaged copy — wait for the route
  }
}

export function writeCatalogSnapshot(surface: AgentChatSurface, snapshot: CatalogSnapshot): void {
  try {
    window.localStorage.setItem(catalogCacheKey(surface), JSON.stringify(snapshot));
  } catch {
    /* storage blocked or full — the next start just waits for the route */
  }
}

/** Which `/api/jarvis-agent/status` row speaks for a catalog provider. */
export function connectionFor(
  provider: AgentChatProvider,
  rows: AgentConnectionRow[],
): AgentConnectionRow | undefined {
  return rows.find((r) => r.jarvis === provider.id);
}
