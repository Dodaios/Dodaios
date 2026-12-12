import { useCallback, useEffect, useRef, type DependencyList, type RefObject } from "react";
import type { ElectronBrowserBridge } from "@/lib/electronBrowser";
import { useNativeBrowserArea } from "./nativeBrowserArea";

interface BoundsSyncState {
  visible: boolean;
  occluded: boolean;
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Syncs a DOM stage element's bounding rect to the native Electron
 * WebContentsView and ToastLayer avoidance store, coalescing resize/scroll/
 * transition bursts into a single animation frame and skipping duplicate IPC
 * calls when rounded coordinates and occlusion state have not changed.
 */
export function useNativeBrowserBoundsSync({
  bridge,
  surfaceId,
  stageRef,
  showingNative,
  occluded,
  layoutDeps,
}: {
  bridge: ElectronBrowserBridge | null;
  surfaceId: string;
  stageRef: RefObject<HTMLDivElement | null>;
  showingNative: boolean;
  occluded: boolean;
  layoutDeps: DependencyList;
}): void {
  const lastSyncRef = useRef<BoundsSyncState | null>(null);

  const syncBounds = useCallback(() => {
    if (!bridge) return;
    const el = stageRef.current;
    if (!el || !showingNative) {
      if (lastSyncRef.current?.visible !== false) {
        lastSyncRef.current = { visible: false, occluded: false, x: 0, y: 0, width: 0, height: 0 };
        void bridge.setVisible(surfaceId, false);
        useNativeBrowserArea.getState().setArea(surfaceId, null);
      }
      return;
    }
    const rect = el.getBoundingClientRect();
    const offViewport =
      rect.right <= 0 ||
      rect.bottom <= 0 ||
      rect.left >= window.innerWidth ||
      rect.top >= window.innerHeight;
    if (rect.width < 2 || rect.height < 2 || offViewport) {
      if (lastSyncRef.current?.visible !== false) {
        lastSyncRef.current = { visible: false, occluded: false, x: 0, y: 0, width: 0, height: 0 };
        void bridge.setVisible(surfaceId, false);
        useNativeBrowserArea.getState().setArea(surfaceId, null);
      }
      return;
    }
    const x = Math.round(rect.left);
    const y = Math.round(rect.top);
    const width = Math.round(rect.width);
    const height = Math.round(rect.height);
    const prev = lastSyncRef.current;
    if (
      prev &&
      prev.visible &&
      prev.occluded === occluded &&
      prev.x === x &&
      prev.y === y &&
      prev.width === width &&
      prev.height === height
    ) {
      return;
    }
    lastSyncRef.current = { visible: true, occluded, x, y, width, height };
    void bridge.setBounds(
      surfaceId,
      { x: rect.left, y: rect.top, width: rect.width, height: rect.height },
      { visible: true, occluded },
    );
    useNativeBrowserArea.getState().setArea(
      surfaceId,
      occluded
        ? null
        : { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom },
    );
  }, [bridge, surfaceId, stageRef, showingNative, occluded]);

  useEffect(() => {
    lastSyncRef.current = null;
    syncBounds();
    let pendingRaf = window.requestAnimationFrame(() => {
      pendingRaf = 0;
      syncBounds();
    });
    const scheduleSync = () => {
      if (pendingRaf !== 0) return;
      pendingRaf = window.requestAnimationFrame(() => {
        pendingRaf = 0;
        syncBounds();
      });
    };
    const el = stageRef.current;
    if (!el) {
      return () => {
        if (pendingRaf !== 0) window.cancelAnimationFrame(pendingRaf);
      };
    }
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(scheduleSync) : null;
    ro?.observe(el);
    window.addEventListener("resize", scheduleSync);
    window.addEventListener("scroll", scheduleSync, true);
    window.addEventListener("transitionend", scheduleSync, true);
    return () => {
      if (pendingRaf !== 0) window.cancelAnimationFrame(pendingRaf);
      ro?.disconnect();
      window.removeEventListener("resize", scheduleSync);
      window.removeEventListener("scroll", scheduleSync, true);
      window.removeEventListener("transitionend", scheduleSync, true);
    };
  }, [syncBounds, stageRef, ...layoutDeps]);
}
