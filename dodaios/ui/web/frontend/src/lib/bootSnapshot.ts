import { voiceModeEndpoint } from "@/lib/embeddedDesktop";

/**
 * The first-screen snapshot: one request instead of the first second's reads.
 *
 * `GET /api/ui/first-screen?read=<read>…` answers every named read that was
 * done in time on the backend, and names under `pending` those still running
 * (ADR-0049, item 8; `dodaios/ui/web/first_screen_snapshot.py`). It is sent
 * beside the shell's own `/api/ui/bootstrap`, never instead of it, so first
 * paint does not wait for it. The boot request gate (`bootRequestGate.ts`)
 * hands a covered read its snapshot copy instead of sending it, so every store
 * and cache is seeded without knowing about any of this: what the snapshot
 * holds IS the endpoint's answer.
 *
 * Correctness before savings:
 *
 * - A read the snapshot left out (failed, refused) goes to the network. One
 *   still running is collected from `/api/ui/first-screen/part`, so the same
 *   read is not started twice; if that finds nothing, the read is sent.
 * - A copy is handed out only for `FRESH_MS` after it arrived, and never after
 *   the socket delivered its first event (`dropBootSnapshot`): a read made
 *   because something changed must see the change.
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
    "/api/agent-chat/thread-groups",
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

export interface FirstScreenAnswer {
  snapshot: Record<string, unknown>;
  pending: string[];
}

type Fetch = typeof fetch;

export interface BootSnapshot {
  /** The snapshot (one request, shared); null when it could not be read. */
  load: () => Promise<FirstScreenAnswer | null>;
  /** Could this read be answered from the snapshot? Synchronous and cheap. */
  covers: (key: string) => boolean;
  /** The snapshot's copy of this read, or null: then the caller sends it itself. */
  answer: (key: string) => Promise<Response | null>;
  /** Stop handing out copies (the backend has news). */
  drop: () => void;
}

export function snapshotUrl(reads: readonly string[]): string {
  return `/api/ui/first-screen?${reads.map((read) => `read=${encodeURIComponent(read)}`).join("&")}`;
}

export function partUrl(read: string): string {
  return `/api/ui/first-screen/part?read=${encodeURIComponent(read)}`;
}

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

export function createBootSnapshot(
  native: Fetch,
  { now = () => Date.now(), wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)) } = {},
): BootSnapshot {
  let answer: Promise<FirstScreenAnswer | null> | null = null;
  let reads: Set<string> | null = null;
  // What arrived, and when: from the snapshot itself, or collected later.
  const parts = new Map<string, { body: unknown; at: number }>();
  let pending = new Set<string>();
  const collecting = new Map<string, Promise<boolean>>();
  let settled = false;
  let dropped = false;

  const load = () => {
    if (answer) return answer;
    const asked = firstScreenReads();
    reads = new Set(asked);
    answer = native(snapshotUrl(asked), { cache: "no-store", credentials: "same-origin" })
      .then(async (response) => {
        if (!response.ok) return null;
        const body = (await response.json()) as Partial<FirstScreenAnswer>;
        const at = now();
        const snapshot = body.snapshot && typeof body.snapshot === "object" ? body.snapshot : {};
        for (const [key, value] of Object.entries(snapshot)) parts.set(key, { body: value, at });
        pending = new Set(Array.isArray(body.pending) ? body.pending.filter((key) => typeof key === "string") : []);
        return { snapshot, pending: [...pending] };
      })
      .catch((error: unknown) => {
        console.warn("First-screen snapshot unavailable:", error);
        return null;
      })
      .finally(() => {
        settled = true;
      });
    return answer;
  };

  // A part still running on the backend when the snapshot answered: collected once, shared.
  const collect = (key: string) => {
    let joined = collecting.get(key);
    if (!joined) {
      joined = native(partUrl(key), { cache: "no-store", credentials: "same-origin" })
        .then(async (response) => {
          if (!response.ok) return false;
          parts.set(key, { body: await response.json(), at: now() });
          return true;
        })
        .catch((error: unknown) => {
          console.warn("First-screen part unavailable:", error);
          return false;
        });
      collecting.set(key, joined);
    }
    return joined;
  };

  const usable = (key: string) => {
    const part = parts.get(key);
    return !dropped && part !== undefined && now() - part.at <= FRESH_MS;
  };

  return {
    load,
    covers: (key) => {
      if (dropped) return false;
      if (settled) return usable(key) || pending.has(key);
      return (reads ?? new Set(firstScreenReads())).has(key);
    },
    answer: async (key) => {
      const arrived = await Promise.race([load(), wait(WAIT_MS).then(() => undefined)]);
      if (arrived === undefined || arrived === null) return null;
      if (!parts.has(key) && pending.has(key) && !dropped && !(await collect(key))) return null;
      return usable(key) ? json(parts.get(key)!.body) : null;
    },
    drop: () => {
      dropped = true;
    },
  };
}

let shared: BootSnapshot | null = null;

/** Install a snapshot that uses `native` (the gate passes the unwrapped `fetch`). */
export function installBootSnapshot(native: Fetch): BootSnapshot {
  shared = createBootSnapshot(native);
  return shared;
}

let bootstrap: Promise<Response> | null = null;

/**
 * Ask for the shell's `/api/ui/bootstrap` (theme, languages) before anything
 * else, at module load: first paint needs it, and in a window that otherwise
 * opens with the snapshot and twenty reads it must not wait behind them.
 */
export function prefetchBootstrap(native: Fetch): void {
  bootstrap = native("/api/ui/bootstrap", { cache: "no-store", credentials: "same-origin" });
  // Observed here so an unused prefetch (a window that never mounts the shell) is not an unhandled rejection.
  bootstrap.catch((error: unknown) => console.warn("Shell bootstrap prefetch failed:", error));
}

/** The prefetched bootstrap answer, handed out once; null when there is none (then fetch it). */
export async function takeBootstrap(): Promise<Response | null> {
  const pending = bootstrap;
  bootstrap = null;
  if (!pending) return null;
  try {
    const response = await pending;
    // Not OK (a window that had not signed in yet): the shell asks again itself.
    return response.ok ? response : null;
  } catch {
    // Already logged by prefetchBootstrap; the shell asks again itself.
    return null;
  }
}

/** The backend has news: hand out no more snapshot copies. */
export function dropBootSnapshot(): void {
  shared?.drop();
}

/** Test seam. */
export function resetBootSnapshot(): void {
  shared = null;
}
