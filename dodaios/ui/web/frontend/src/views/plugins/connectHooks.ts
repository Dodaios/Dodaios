import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { cachePluginStatus } from "@/views/plugins/pluginCatalog";

/** One in-flight connect per plugin, no matter what started it.
 *
 *  `/connect/start` (DCR registration) takes ~0.6s with no other feedback, so
 *  without a lock the user re-clicks and each click launches its OWN OAuth flow
 *  — a burst of browser tabs and stray client registrations. `busyRef` is the
 *  SYNCHRONOUS guard (React state is async and would let a fast double-click
 *  through before the re-render disables the button); `busy` drives the UI.
 *  A directory row owns one lock for its "+" and its menu's Reconnect, so the
 *  two can never race into two flows.
 */
export function useConnectLock(onConnect: () => void | Promise<void>) {
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);

  const run = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      await onConnect();
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  return { busy, run };
}

export function usePublishConnectedPlugin(
  pluginId: string,
  state: "pending" | "connected" | "error" | undefined,
  onSuccess: () => void,
): void {
  const qc = useQueryClient();
  const onSuccessRef = useRef(onSuccess);

  useEffect(() => {
    onSuccessRef.current = onSuccess;
  }, [onSuccess]);

  useEffect(() => {
    if (state !== "connected") return;
    cachePluginStatus(qc, pluginId, "connected");
    void qc.refetchQueries({ queryKey: ["marketplace-plugins"] });
    // Keep the success tick visible briefly, while the card behind the dialog
    // has already changed to Connected.
    const timer = window.setTimeout(() => onSuccessRef.current(), 800);
    return () => window.clearTimeout(timer);
  }, [pluginId, qc, state]);
}
