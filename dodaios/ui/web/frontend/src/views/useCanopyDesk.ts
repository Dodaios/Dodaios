import { useLayoutEffect, useRef, useState } from "react";
import { relaySelection, watchSelection } from "./canopyLink";

/** A desk can nominate a digest only from its own approved, current frame. */
export function useCanopyDesk(origin: string | null, url: string | null, detached = false) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [resolve, setResolve] = useState<(() => string | null) | null>(null);
  const [openInHost, setOpenInHost] = useState<(() => void) | null>(null);

  useLayoutEffect(() => {
    const element = frame.current;
    const source = element?.contentWindow;
    setResolve(null);
    setOpenInHost(null);
    if (!origin || !url || !element || !source || !globalThis.crypto?.subtle) return;
    const connected = () => element.isConnected && element === frame.current &&
      element.contentWindow === source && element.src === url;
    const host = detached ? relaySelection(connected, setOpenInHost) : watchSelection(connected, setResolve);
    const reset = () => host.select(null);
    const receive = (event: MessageEvent) => {
      if (event.origin !== origin || event.source !== source || !connected()) return;
      const data = event.data;
      if (!data || typeof data !== "object" || Array.isArray(data) || data.type !== "canopy:desk") return;
      const digest = data.digest;
      if (digest !== null && (typeof digest !== "string" || !/^[a-f0-9]{64}$/.test(digest))) return;
      host.select(digest);
    };
    window.addEventListener("message", receive);
    element.addEventListener("load", reset);
    return () => {
      host.dispose();
      window.removeEventListener("message", receive);
      element.removeEventListener("load", reset);
    };
  }, [origin, url, detached]);
  return { frame, resolve, openInHost };
}
