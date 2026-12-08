import type { AgentChatSession, AgentChatSurface } from "@/lib/agentChatApi";
import { SUBSCRIPTION_CHANGED } from "@/lib/providerFamilies";

/**
 * What one store tells the other stores of its surface. The IDE's thread list
 * reads the main thread store, while a side column runs its own store and
 * socket; without this the list kept a finished side thread's spinner until
 * its next poll.
 */
export interface StorePeer {
  surface: AgentChatSurface;
  /** Another store saw this session's turn start or end. */
  patchRunning: (sessionId: string, running: boolean) => void;
  /** Another store's list read: a report on the session this store has open. */
  noteRows: (rows: AgentChatSession[]) => void;
  /** The window came back (focus, visible, online): resync the open session now. */
  wake: () => void;
  /** Disconnect and remove this peer during test teardown. */
  disconnect?: () => void;
  /** A subscription was signed in or out: read again what can be picked. */
  credentialsChanged: () => void;
  refresh: () => void;
}

const storePeers = new Set<StorePeer>();
let wakeListening = false;

function wakePeers(): void {
  if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
  for (const peer of [...storePeers]) peer.wake();
}

function onSubscriptionChanged(): void {
  for (const peer of [...storePeers]) peer.credentialsChanged();
}

export function joinPeers(peer: StorePeer): void {
  storePeers.add(peer);
  if (wakeListening || typeof window === "undefined") return;
  wakeListening = true;
  window.addEventListener("focus", wakePeers);
  window.addEventListener("online", wakePeers);
  window.addEventListener(SUBSCRIPTION_CHANGED, onSubscriptionChanged);
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", wakePeers);
}

export function leavePeers(peer: StorePeer): void {
  storePeers.delete(peer);
  if (storePeers.size > 0 || !wakeListening || typeof window === "undefined") return;
  wakeListening = false;
  window.removeEventListener("focus", wakePeers);
  window.removeEventListener("online", wakePeers);
  window.removeEventListener(SUBSCRIPTION_CHANGED, onSubscriptionChanged);
  if (typeof document !== "undefined") document.removeEventListener("visibilitychange", wakePeers);
}

export function tellPeers(from: StorePeer, act: (peer: StorePeer) => void): void {
  for (const peer of [...storePeers]) {
    if (peer !== from && peer.surface === from.surface) act(peer);
  }
}

/** Disconnect every lingering store peer and detach global listeners between test files. */
export function resetAgentChatPeersForTests(): void {
  for (const peer of [...storePeers]) {
    peer.disconnect?.();
    storePeers.delete(peer);
  }
  if (!wakeListening || typeof window === "undefined") return;
  wakeListening = false;
  window.removeEventListener("focus", wakePeers);
  window.removeEventListener("online", wakePeers);
  window.removeEventListener(SUBSCRIPTION_CHANGED, onSubscriptionChanged);
  if (typeof document !== "undefined") document.removeEventListener("visibilitychange", wakePeers);
}
