import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import type { AgentChatSession } from "@/lib/agentChatApi";

function isThread(row: AgentChatSession): boolean {
  return (row.surface === undefined || row.surface === "agent") &&
    typeof row.session_id === "string" && row.session_id.length > 0;
}

async function threadDigest(id: string): Promise<string | null> {
  try {
    const data = new TextEncoder().encode(`canopy/thread/${id}`);
    const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  } catch {
    // A WebView without working Web Crypto cannot safely offer a thread link.
    return null;
  }
}

type Selection = () => string | null;
const CHANNEL = "dodaios.canopy.selection.v1";

/** The owning workspace is the only window that looks up a private session. */
export function watchSelection(connected: () => boolean, notify: (selection: (() => Selection) | null) => void) {
  const hashes = new Map<string, Promise<string | null>>();
  let selected: string | null = null;
  let revision = 0;

  const refresh = () => {
    const current = ++revision;
    const digest = selected;
    notify(null);
    if (!digest || !connected()) {
      hashes.clear();
      return;
    }

    const sessions = useThreadChatStore.getState().sessions;
    const ids = new Set(sessions.filter(isThread).map((row) => row.session_id));
    for (const id of hashes.keys()) if (!ids.has(id)) hashes.delete(id);
    const candidates = Array.from(ids, async (id) => {
      if (!hashes.has(id)) hashes.set(id, threadDigest(id));
      return (await hashes.get(id)) === digest ? id : null;
    });
    void Promise.all(candidates).then((matches) => {
      if (revision !== current || !connected()) return;
      const found = matches.filter((id): id is string => id !== null);
      if (found.length !== 1) return;
      const [id] = found;
      // Check again on the actual click. A store update, frame reload or
      // selection change can precede React replacing the previous button.
      notify(() => () => {
        if (revision !== current || !connected()) return null;
        return useThreadChatStore.getState().sessions.some((row) => isThread(row) && row.session_id === id)
          ? id : null;
      });
    });
  };

  const unsubscribe = useThreadChatStore.subscribe((next, prev) => {
    if (!selected || next.sessions === prev.sessions) return;
    // Streaming title and progress changes should not steal button focus.
    if (next.sessions.length !== prev.sessions.length || next.sessions.some((row, i) =>
      row.session_id !== prev.sessions[i].session_id || row.surface !== prev.sessions[i].surface
    )) refresh();
  });
  return {
    select(digest: string | null) {
      if (digest === selected) return;
      selected = digest;
      refresh();
    },
    dispose() {
      ++revision;
      hashes.clear();
      unsubscribe();
    },
  };
}

function channel(): BroadcastChannel | null {
  try {
    return typeof BroadcastChannel === "function" ? new BroadcastChannel(CHANNEL) : null;
  } catch {
    // The local player also works on hosts that disable cross-window messaging.
    return null;
  }
}

function valid(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

let listening = false;

/** Only attach after an explicit launch. Never send IDs or session contents. */
export function listenForCanopy() {
  if (listening) return;
  const bus = channel();
  if (!bus) return;
  listening = true;
  let digest: string | null = null;
  let resolve: Selection | null = null;
  const current = watchSelection(() => listening, (factory) => {
    resolve = factory?.() ?? null;
    if (digest) bus.postMessage({ type: "available", digest, enabled: Boolean(resolve) });
  });
  bus.onmessage = ({ data }) => {
    if (data?.type === "selection" && (data.digest === null || valid(data.digest))) {
      if (digest === data.digest) {
        if (digest) bus.postMessage({ type: "available", digest, enabled: Boolean(resolve) });
        return;
      }
      digest = data.digest;
      current.select(digest);
    } else if (data?.type === "open" && valid(data.digest) && data.digest === digest) {
      const session = resolve?.();
      if (!session) return;
      void import("@/components/agentic/threads/openCodingThread").then(({ openCodingThread }) => {
        if (session !== resolve?.() || data.digest !== digest) return;
        openCodingThread(session);
        window.focus();
      });
    }
  };
  bus.postMessage({ type: "listening" });
  window.addEventListener("pagehide", () => {
    listening = false;
    current.dispose();
    bus.close();
  }, { once: true });
}

export function relaySelection(connected: () => boolean, offer: (action: (() => () => void) | null) => void) {
  const bus = channel();
  let selected: string | null = null;
  const advertise = () => bus?.postMessage({ type: "selection", digest: selected });
  if (bus) {
    bus.onmessage = ({ data }) => {
      if (!connected() || !selected) return;
      if (data?.type === "listening") return advertise();
      if (data?.type !== "available" || data.digest !== selected) return;
      const snapshot = selected;
      offer(data.enabled === true ? () => () => {
        if (connected() && snapshot === selected) bus.postMessage({ type: "open", digest: snapshot });
      } : null);
    };
  }
  return {
    select(digest: string | null) {
      if (digest === selected) return;
      offer(null);
      selected = digest;
      advertise();
    },
    dispose() {
      if (selected) bus?.postMessage({ type: "selection", digest: null });
      selected = null;
      bus?.close();
    },
  };
}
