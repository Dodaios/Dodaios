import { useEffect } from "react";
import { useT } from "@/i18n";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import CanopyPlayer from "./CanopyPlayer";

async function returnToWorkspace() {
  if (hasEmbeddedDesktopBridge()) {
    // Also restore a minimized workspace when the player is on another display.
    void fetch("/api/window/focus", { method: "POST", keepalive: true })
      .catch(() => { /* Closing the child still works without focus support. */ });
    try {
      const response = await fetch("/api/window/reattach", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ view: "canopy" }),
        signal: AbortSignal.timeout(3000),
      });
      if (response.ok && (await response.json())?.ok === true) return;
    } catch {
      // A disconnected shell can still close a script-created window.
    }
  }
  window.close();
  // A directly opened tab can refuse window.close().
  window.setTimeout(() => { if (!window.closed) window.location.replace("/"); }, 250);
}

/** A separate tool window with native title-bar controls and its own media surface. */
export default function CanopyWindow() {
  const t = useT();
  const title = t("sidebar.canopy.title");
  useEffect(() => {
    const previous = document.title;
    document.title = title;
    return () => { document.title = previous; };
  }, [title]);
  return <CanopyPlayer detached onClose={returnToWorkspace} />;
}
