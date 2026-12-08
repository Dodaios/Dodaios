/**
 * The test page of `run.mjs`: the app's real window zoom (`useAppZoom`, with
 * its keys, its wheel and its apply path) mounted on a page of its own, which
 * the real Electron shell loads in place of the app.
 *
 * Everything the driver needs is on `window.__zoomProbe`. The raw input
 * events are recorded too, so a run on a new OS shows exactly what that
 * engine reported for each gesture.
 */
import { createElement } from "react";
import { createRoot } from "react-dom/client";

import { useAppZoom, useAppZoomSupport } from "@/hooks/useAppZoom";
import { useAppZoomSettings } from "@/store/appZoomSettings";

interface Seen {
  type: string;
  button?: number;
  buttons?: number;
  deltaY?: number;
  deltaMode?: number;
  wheelDeltaY?: number;
  ctrlKey?: boolean;
  metaKey?: boolean;
  key?: string;
  code?: string;
}

const seen: Seen[] = [];

function record(event: Event): void {
  const entry: Seen = { type: event.type };
  if (event instanceof MouseEvent) {
    Object.assign(entry, {
      button: event.button,
      buttons: event.buttons,
      ctrlKey: event.ctrlKey,
      metaKey: event.metaKey,
    });
  }
  if (event instanceof WheelEvent) {
    const legacy = (event as WheelEvent & { wheelDeltaY?: number }).wheelDeltaY;
    Object.assign(entry, { deltaY: event.deltaY, deltaMode: event.deltaMode, wheelDeltaY: legacy });
  }
  if (event instanceof KeyboardEvent) {
    Object.assign(entry, { key: event.key, code: event.code, ctrlKey: event.ctrlKey, metaKey: event.metaKey });
  }
  seen.push(entry);
}

// Registered before the hook mounts, so these see every event first; passive,
// so they never change what the hook does with it.
for (const type of ["mousedown", "mouseup", "wheel", "keydown"]) {
  window.addEventListener(type, record, { capture: true, passive: true });
}

function Probe() {
  useAppZoom();
  return null;
}

declare global {
  interface Window {
    __zoomProbe?: unknown;
  }
}

window.__zoomProbe = {
  state: () => {
    const { level, start, enabled } = useAppZoomSettings.getState();
    return {
      level,
      start,
      enabled,
      support: useAppZoomSupport.getState().support,
      dpr: window.devicePixelRatio,
      scrollY: window.scrollY,
      screenX: window.screenX,
      screenY: window.screenY,
      outerWidth: window.outerWidth,
      outerHeight: window.outerHeight,
      userAgent: navigator.userAgent,
    };
  },
  takeSeen: () => seen.splice(0, seen.length),
  setLevel: (level: number) => useAppZoomSettings.getState().setLevel(level),
  setEnabled: (enabled: boolean) => useAppZoomSettings.getState().setEnabled(enabled),
  scrollTop: () => window.scrollTo(0, 0),
};

const mount = document.getElementById("probe");
if (mount) createRoot(mount).render(createElement(Probe));
