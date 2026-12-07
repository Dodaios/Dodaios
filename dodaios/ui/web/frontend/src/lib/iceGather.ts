/** Fast host-only ICE gathering for RTCPeerConnections with zero STUN/TURN servers. */

export const ICE_GATHER_TIMEOUT_MS = 250;
export const ICE_GATHER_SETTLE_MS = 40;

export async function waitForIceGathering(peer: RTCPeerConnection): Promise<void> {
  if (peer.iceGatheringState === "complete") return;
  await new Promise<void>((resolve) => {
    let settled = false;
    let settleTimer: ReturnType<typeof setTimeout> | null = null;
    const finish = () => {
      if (settled) return;
      settled = true;
      globalThis.clearTimeout(timeout);
      if (settleTimer !== null) globalThis.clearTimeout(settleTimer);
      peer.removeEventListener("icegatheringstatechange", onChange);
      peer.removeEventListener("icecandidate", onCandidate);
      resolve();
    };
    const onChange = () => {
      if (peer.iceGatheringState === "complete") finish();
    };
    const onCandidate = (event: Event) => {
      const candidate = (event as RTCPeerConnectionIceEvent).candidate;
      if (candidate === null) {
        finish();
        return;
      }
      // RTCPeerConnection here uses zero STUN/TURN servers (host candidates
      // only). Virtual NICs/VPN/mDNS can stall iceGatheringState="complete"
      // for >1 s after real LAN host candidates are already present.
      if (settleTimer === null) {
        settleTimer = globalThis.setTimeout(finish, ICE_GATHER_SETTLE_MS);
      }
    };
    const timeout = globalThis.setTimeout(finish, ICE_GATHER_TIMEOUT_MS);
    peer.addEventListener("icegatheringstatechange", onChange);
    peer.addEventListener("icecandidate", onCandidate);
  });
}
