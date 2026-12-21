import { afterEach, describe, expect, it, vi } from "vitest";
import {
  isWindowActive,
  isWindowPaused,
  isWindowVisible,
  resetWindowActivityForTests,
  subscribeWindowActivity,
} from "./windowActivity";

function setDocumentHidden(hidden: boolean): void {
  Object.defineProperty(document, "hidden", {
    configurable: true,
    value: hidden,
  });
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: hidden ? "hidden" : "visible",
  });
}

afterEach(() => {
  vi.useRealTimers();
  setDocumentHidden(false);
  delete (window as unknown as { dodaiosDesktop?: unknown }).dodaiosDesktop;
  resetWindowActivityForTests();
});

describe("windowActivity", () => {
  it("toggles data-window-paused on document.hidden visibilitychange", () => {
    resetWindowActivityForTests();
    const seen: boolean[] = [];
    const unsubscribe = subscribeWindowActivity(() => seen.push(isWindowActive()));

    expect(isWindowActive()).toBe(true);
    expect(isWindowPaused()).toBe(false);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();

    setDocumentHidden(true);
    document.dispatchEvent(new Event("visibilitychange"));

    expect(isWindowActive()).toBe(false);
    expect(isWindowPaused()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBe("true");
    expect(isWindowVisible()).toBe(false);
    expect(seen).toEqual([false]);

    setDocumentHidden(false);
    document.dispatchEvent(new Event("visibilitychange"));

    expect(isWindowActive()).toBe(true);
    expect(isWindowPaused()).toBe(false);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();
    expect(seen).toEqual([false, true]);

    unsubscribe();
  });

  it("pauses after the blur grace period and resumes immediately on focus", () => {
    vi.useFakeTimers();
    resetWindowActivityForTests();
    const seen: boolean[] = [];
    const unsubscribe = subscribeWindowActivity(() => seen.push(isWindowActive()));

    window.dispatchEvent(new Event("blur"));
    expect(isWindowActive()).toBe(true);

    vi.advanceTimersByTime(2_100);
    expect(isWindowPaused()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBe("true");
    expect(seen).toEqual([false]);

    expect(isWindowVisible()).toBe(true);
    window.dispatchEvent(new Event("focus"));
    expect(isWindowActive()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();
    expect(seen).toEqual([false, true]);

    unsubscribe();
  });

  it("honors the Electron preload onWindowActivity bridge", () => {
    const holder: {
      listener: ((state: { active?: boolean; visible?: boolean; minimized?: boolean }) => void) | null;
    } = { listener: null };
    (window as unknown as {
      dodaiosDesktop?: {
        onWindowActivity?: (cb: (state: { active?: boolean; visible?: boolean; minimized?: boolean }) => void) => () => void;
      };
    }).dodaiosDesktop = {
      onWindowActivity: (cb) => {
        holder.listener = cb;
        return () => {
          holder.listener = null;
        };
      },
    };

    resetWindowActivityForTests();
    const seen: boolean[] = [];
    const unsubscribe = subscribeWindowActivity(() => seen.push(isWindowActive()));

    expect(holder.listener).not.toBeNull();
    holder.listener?.({ active: false, minimized: true });
    expect(isWindowPaused()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBe("true");

    holder.listener?.({ active: true, minimized: false });
    expect(isWindowActive()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();
    expect(seen).toEqual([false, true]);

    unsubscribe();
  });

  it("keeps spinners moving when the side browser blurs this renderer", () => {
    vi.useFakeTimers();
    const holder: { listener: ((state: { visible?: boolean; focused?: boolean }) => void) | null } = {
      listener: null,
    };
    (window as unknown as {
      dodaiosDesktop?: {
        onWindowActivity?: (cb: (state: { visible?: boolean; focused?: boolean }) => void) => () => void;
      };
    }).dodaiosDesktop = {
      onWindowActivity: (cb) => {
        holder.listener = cb;
        return () => {
          holder.listener = null;
        };
      },
    };

    resetWindowActivityForTests();
    const unsubscribe = subscribeWindowActivity(() => undefined);
    holder.listener?.({ visible: true, focused: true });

    window.dispatchEvent(new Event("blur"));
    vi.advanceTimersByTime(2_100);
    expect(isWindowPaused()).toBe(false);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();

    setDocumentHidden(true);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(isWindowPaused()).toBe(false);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();

    holder.listener?.({ visible: true, focused: false });
    expect(isWindowPaused()).toBe(false);
    vi.advanceTimersByTime(2_100);
    expect(isWindowPaused()).toBe(true);
    expect(document.documentElement.dataset.windowPaused).toBe("true");

    holder.listener?.({ visible: true, focused: true });
    expect(isWindowPaused()).toBe(false);
    expect(document.documentElement.dataset.windowPaused).toBeUndefined();

    unsubscribe();
  });
});
