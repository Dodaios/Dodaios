import type { AgentChatSession, AgentChatSurface } from "@/lib/agentChatApi";
import { SUBSCRIPTION_CHANGED } from "@/lib/subscriptionEvents";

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
  /** The full backend took over from the boot server that declined sockets. */
  backendReady: () => void;
  /** A subscription was signed in or out: read again what can be picked. */
  credentialsChanged: () => void;
  refresh: () => void;
}

const storePeers = new Set<StorePeer>();
let wakeListening = false;

export function resumeOpeningChats(): void {
  for (const peer of storePeers) peer.backendReady();
}

function wakePeers(): void {
  if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
  for (const peer of [...storePeers]) peer.wake();
}

/** What a chat can start on changed: every store reads its catalog again. */
export function rereadCatalogs(): void {
  for (const peer of [...storePeers]) peer.credentialsChanged();
}

export function joinPeers(peer: StorePeer): void {
  storePeers.add(peer);
  if (wakeListening || typeof window === "undefined") return;
  wakeListening = true;
  window.addEventListener("focus", wakePeers);
  window.addEventListener("online", wakePeers);
  window.addEventListener(SUBSCRIPTION_CHANGED, rereadCatalogs);
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", wakePeers);
}

export function leavePeers(peer: StorePeer): void {
  storePeers.delete(peer);
}

export function tellPeers(from: StorePeer, act: (peer: StorePeer) => void): void {
  for (const peer of [...storePeers]) {
    if (peer !== from && peer.surface === from.surface) act(peer);
  }
}
