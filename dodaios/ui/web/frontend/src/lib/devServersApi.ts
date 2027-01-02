/** The web servers running out of a thread's folder (`dodaios/agentic_ide/dev_servers.py`). */

export interface DevServer {
  /** The handle a stop takes; it names this one process on this port. */
  id: string;
  port: number;
  url: string;
  /** What runs: `vite`, `npm run dev`. */
  name: string;
  since_ms: number;
}

export interface DevServers {
  /** False for a thread on another computer: its servers run there. */
  available: boolean;
  /** False when the app is looked at from another device: a `localhost` address leads nowhere there. */
  local: boolean;
  servers: DevServer[];
}

const BASE = "/api/agentic-ide/resources/servers";

/** `null` on a backend without the feature, or for a thread it does not know. */
export async function fetchDevServers(sessionId: string, signal?: AbortSignal): Promise<DevServers | null> {
  const response = await fetch(`${BASE}?session_id=${encodeURIComponent(sessionId)}`, { cache: "no-store", signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`dev-servers: ${response.status}`);
  return (await response.json()) as DevServers;
}

/** Whether it is gone afterwards. */
export async function stopDevServer(id: string): Promise<boolean> {
  const response = await fetch(`${BASE}/stop`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  // Not listed any more: it ended between the last look and the click.
  if (response.status === 404) return true;
  if (!response.ok) throw new Error(`dev-server-stop: ${response.status}`);
  return ((await response.json()) as { stopped: boolean }).stopped;
}
