import { requestConnect } from "./connectBudget";
import { mintWsTicket } from "./ws";

// One desktop window owns the next handoff. No SDP, microphone, socket or
// provider request is made here. The normal client still owns all four.
type Preparation = {
  ticket: Promise<string | null>;
  peer?: RTCPeerConnection;
  expires: number;
  timer: number;
};

let owner: { needsPeer: boolean } | null = null;
let pending: Preparation | null = null;

export function discardHandoff(): void {
  const entry = pending;
  pending = null;
  if (!entry) return;
  window.clearTimeout(entry.timer);
  entry.peer?.close();
}

export function registerHandoffOwner(needsPeer: boolean): () => void {
  const current = { needsPeer };
  owner = current;
  return () => {
    if (owner === current) {
      owner = null;
      discardHandoff();
    }
  };
}

/** Overlap local setup with the interval from host acceptance to media handoff. */
export function prepareHandoff(): void {
  if (!owner || pending) return;
  const entry: Preparation = {
    ticket: mintWsTicket(),
    expires: performance.now() + 10_000,
    timer: window.setTimeout(discardHandoff, 10_000),
  };
  pending = entry;
  if (owner.needsPeer && typeof RTCPeerConnection === "function") {
    try {
      entry.peer = new RTCPeerConnection();
    } catch {
      // The call retries normal construction and reports any persistent failure.
      console.debug("Voice peer preparation unavailable");
    }
  }
}

function takeHandoff(needsPeer: boolean): Preparation | null {
  const entry = pending;
  if (!entry) return null;
  if (performance.now() >= entry.expires) {
    discardHandoff();
    return null;
  }
  pending = null;
  window.clearTimeout(entry.timer);
  if (!needsPeer) {
    entry.peer?.close();
    entry.peer = undefined;
  }
  return entry;
}

export function prepareLocalConnection(
  browserAudio: boolean, needsPeer: boolean, signal: AbortSignal, markLocalStartup: (phase: string) => void,
) {
  const handoff = browserAudio ? takeHandoff(needsPeer) : null;
  if (handoff?.peer) {
    const peer = handoff.peer;
    signal.addEventListener("abort", () => {
      if (handoff.peer) peer.close();
    }, { once: true });
  }
  const ticketReady = (handoff?.ticket ?? mintWsTicket()).then(ticket => {
    markLocalStartup("ticket_ready");
    return ticket;
  });
  const turnReady = new Promise<void>((resolve) => {
    const cancelTurn = requestConnect(() => {
      markLocalStartup("connect_permit");
      resolve();
    });
    signal.addEventListener("abort", cancelTurn, { once: true });
  });
  return { handoff, ticketReady, turnReady };
}
