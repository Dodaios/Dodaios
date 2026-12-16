import { voiceModeEndpoint } from "@/lib/embeddedDesktop";

/**
 * The first-screen snapshot: one request instead of the first second's reads.
 *
 * `GET /api/ui/bootstrap?snapshot=<read>…` answers the shell's own bootstrap
 * and, under `snapshot`, every named read that answered in time on the backend
 * (ADR-0049, item 8; `dodaios/ui/web/first_screen_snapshot.py`). The boot
 * request gate (`bootRequestGate.ts`) hands a covered read its snapshot copy
 * instead of sending it, so every store and cache is seeded without knowing
 * about any of this: what the snapshot holds IS the endpoint's answer.
 *
 * Correctness before savings:
 *
 * - A read the snapshot left out (slow, failed, refused) goes to the network.
 * - A copy is handed out only for `FRESH_MS` after the snapshot arrived, and
 *   never after the socket delivered its first event (`dropBootSnapshot`): a
 *   read made because something changed must see the change.
 * - A read waits for the snapshot at most `WAIT_MS`, then asks for itself.
 */

/** Reads the first screen sends, spelled exactly as their callers spell them. */
export function firstScreenReads(): string[] {
  return [
    "/api/health",
    "/api/brain/status",
    "/api/voice/status",
    "/api/settings/appearance",
    "/api/settings/assistant-name",
    voiceModeEndpoint(),
    "/api/onboarding/state",
    "/api/jarvis-agent/status",
    "/api/agentic-ide/projects",
    "/api/agentic-ide/workspaces",
    "/api/agent-chat/lead",
    "/api/agent-chat/attention",
    "/api/agent-chat/catalog?surface=jarvis",
    "/api/agent-chat/catalog?surface=agent",
    "/api/agent-chat/sessions?limit=500&surface=jarvis",
    "/api/agent-chat/sessions?limit=500&surface=agent",
    "/api/team-threads",
  ];
}

/** How long a covered read waits for the snapshot before it asks for itself. */
export const WAIT_MS = 2_500;
/** How long after it arrived a snapshot copy may still be handed out. */
export const FRESH_MS = 3_000;

export type BootstrapPayload = Record<string, unknown> & { snapshot?: Record<string, unknown> };

type Fetch = typeof fetch;

export interface BootSnapshot {
  /** The bootstrap payload (one request, shared); null when it could not be read. */
  load: () => Promise<BootstrapPayload | null>;
  /** Could this read be answered from the snapshot? Synchronous and cheap. */
  covers: (key: string) => boolean;
  /** The snapshot's copy of this read, or null: then the caller sends it itself. */
  answer: (key: string) => Promise<Response | null>;
  /** Stop handing out copies (the backend has news). */
  drop: () => void;
}

export function bootstrapUrl(reads: readonly string[]): string {
  const query = reads.map((read) => `snapshot=${encodeURIComponent(read)}`).join("&");
  return `/api/ui/bootstrap?${query}`;
}

export function createBootSnapshot(
  native: Fetch,
  { now = () => Date.now(), wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)) } = {},
): BootSnapshot {
  let payload: Promise<BootstrapPayload | null> | null = null;
  let reads: Set<string> | null = null;
  let parts: Record<string, unknown> | null = null;
  let arrivedAt = 0;
  let dropped = false;

  const load = () => {
    if (payload) return payload;
    const asked = firstScreenReads();
    reads = new Set(asked);
    payload = native(bootstrapUrl(asked), { cache: "no-store", credentials: "same-origin" })
      .then(async (response) => {
        if (!response.ok) return null;
        const body = (await response.json()) as BootstrapPayload;
        arrivedAt = now();
        parts = body.snapshot && typeof body.snapshot === "object" ? body.snapshot : {};
        return body;
      })
      .catch((error: unknown) => {
        console.warn("First-screen snapshot unavailable:", error);
        return null;
      });
    return payload;
  };

  const usable = (key: string) => {
    if (dropped || !parts || !Object.prototype.hasOwnProperty.call(parts, key)) return false;
    return now() - arrivedAt <= FRESH_MS;
  };

  return {
    load,
    covers: (key) => {
      if (dropped) return false;
      if (parts) return usable(key);
      return (reads ?? new Set(firstScreenReads())).has(key);
    },
    answer: async (key) => {
      const arrived = await Promise.race([load(), wait(WAIT_MS).then(() => undefined)]);
      if (arrived === undefined || arrived === null || !usable(key)) return null;
      return new Response(JSON.stringify(parts![key]), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
    drop: () => {
      dropped = true;
    },
  };
}

let shared: BootSnapshot | null = null;

/** The window's snapshot; without the gate, made on first use with the window's `fetch`. */
export function bootSnapshot(): BootSnapshot {
  shared ??= createBootSnapshot((input, init) => window.fetch(input, init));
  return shared;
}

/** Install a snapshot that uses `native` (the gate passes the unwrapped `fetch`). */
export function installBootSnapshot(native: Fetch): BootSnapshot {
  shared = createBootSnapshot(native);
  return shared;
}

/** The backend has news: hand out no more snapshot copies. */
export function dropBootSnapshot(): void {
  shared?.drop();
}

/** Test seam. */
export function resetBootSnapshot(): void {
  shared = null;
}
