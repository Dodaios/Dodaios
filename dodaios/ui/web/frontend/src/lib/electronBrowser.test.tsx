import { createRef } from "react";
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  getElectronBrowserBridge,
  hasElectronBrowserBridge,
  hideAllNativeBrowserSurfaces,
  isMainDesktopWindow,
  useBrowserOcclusion,
  type ElectronBrowserBridge,
} from "./electronBrowser";

function OcclusionProbe({ enabled }: { enabled: boolean }) {
  const ref = createRef<HTMLDivElement>();
  const occluded = useBrowserOcclusion(ref, enabled);
  return (
    <div
      ref={ref}
      data-testid="stage"
      data-occluded={String(occluded)}
    />
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("electronBrowser bridge detection", () => {
  it("returns false when window.dodaiosBrowser is absent", () => {
    expect(hasElectronBrowserBridge()).toBe(false);
    expect(getElectronBrowserBridge()).toBeNull();
  });

  it("returns bridge when window.dodaiosBrowser is exposed by preload", () => {
    const fakeBridge = {
      ensureSurface: vi.fn(),
    } as unknown as ElectronBrowserBridge;
    vi.stubGlobal("dodaiosBrowser", fakeBridge);
    expect(hasElectronBrowserBridge()).toBe(true);
    expect(getElectronBrowserBridge()).toBe(fakeBridge);
  });
});

describe("useBrowserOcclusion", () => {
  it("detects when a visible [role='dialog'] overlaps the browser stage", async () => {
    const { getByTestId } = render(<OcclusionProbe enabled />);
    const stage = getByTestId("stage");
    vi.spyOn(stage, "getBoundingClientRect").mockReturnValue({
      left: 400,
      top: 50,
      right: 1200,
      bottom: 800,
      width: 800,
      height: 750,
      x: 400,
      y: 50,
      toJSON: () => ({}),
    } as DOMRect);

    expect(stage.dataset.occluded).toBe("false");

    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    vi.spyOn(dialog, "getBoundingClientRect").mockReturnValue({
      left: 300,
      top: 100,
      right: 700,
      bottom: 400,
      width: 400,
      height: 300,
      x: 300,
      y: 100,
      toJSON: () => ({}),
    } as DOMRect);

    await act(async () => {
      document.body.appendChild(dialog);
      await Promise.resolve();
    });
    expect(stage.dataset.occluded).toBe("true");

    await act(async () => {
      dialog.remove();
      await Promise.resolve();
    });
    expect(stage.dataset.occluded).toBe("false");
  });

  it("occludes immediately on frame 0 when a dialog animates in from opacity 0", async () => {
    const { getByTestId } = render(<OcclusionProbe enabled />);
    const stage = getByTestId("stage");
    vi.spyOn(stage, "getBoundingClientRect").mockReturnValue({
      left: 400,
      top: 50,
      right: 1200,
      bottom: 800,
      width: 800,
      height: 750,
      x: 400,
      y: 50,
      toJSON: () => ({}),
    } as DOMRect);

    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    dialog.style.opacity = "0";
    dialog.style.animationName = "enter";
    vi.spyOn(dialog, "getBoundingClientRect").mockReturnValue({
      left: 300,
      top: 100,
      right: 700,
      bottom: 400,
      width: 400,
      height: 300,
      x: 300,
      y: 100,
      toJSON: () => ({}),
    } as DOMRect);

    await act(async () => {
      document.body.appendChild(dialog);
      await Promise.resolve();
    });
    expect(stage.dataset.occluded).toBe("true");

    // Static opacity-0 element with no animation is still treated as hidden.
    await act(async () => {
      dialog.style.animationName = "none";
      await Promise.resolve();
    });
    expect(stage.dataset.occluded).toBe("false");
  });

  it("detects overlapping combobox/listbox popovers", async () => {
    const { getByTestId } = render(<OcclusionProbe enabled />);
    const stage = getByTestId("stage");
    vi.spyOn(stage, "getBoundingClientRect").mockReturnValue({
      left: 400,
      top: 50,
      right: 1200,
      bottom: 800,
      width: 800,
      height: 750,
      x: 400,
      y: 50,
      toJSON: () => ({}),
    } as DOMRect);

    const listbox = document.createElement("div");
    listbox.setAttribute("role", "listbox");
    vi.spyOn(listbox, "getBoundingClientRect").mockReturnValue({
      left: 500,
      top: 100,
      right: 720,
      bottom: 300,
      width: 220,
      height: 200,
      x: 500,
      y: 100,
      toJSON: () => ({}),
    } as DOMRect);

    await act(async () => {
      document.body.appendChild(listbox);
      await Promise.resolve();
    });
    expect(stage.dataset.occluded).toBe("true");
  });

  it("skips stage layout measurement on ordinary mutations when no occluder exists", async () => {
    const { getByTestId } = render(<OcclusionProbe enabled />);
    const stage = getByTestId("stage");
    const measure = vi.spyOn(stage, "getBoundingClientRect");

    const ordinary = document.createElement("div");
    ordinary.className = "thread-row";
    await act(async () => {
      document.body.appendChild(ordinary);
      ordinary.className = "thread-row bg-muted";
      await Promise.resolve();
    });

    expect(measure).not.toHaveBeenCalled();
    expect(stage.dataset.occluded).toBe("false");
  });
});

describe("hideAllNativeBrowserSurfaces", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "/");
  });

  it("uses bridge.hideAll when exposed by preload", async () => {
    const hideAll = vi.fn().mockResolvedValue({ ok: true });
    const setVisible = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("dodaiosBrowser", {
      ensureSurface: vi.fn(),
      setVisible,
      hideAll,
    } as unknown as ElectronBrowserBridge);

    await hideAllNativeBrowserSurfaces();
    expect(hideAll).toHaveBeenCalledTimes(1);
    expect(setVisible).not.toHaveBeenCalled();
  });

  it("falls back to setVisible('ide-browser', false) on older Electron bridges without hideAll", async () => {
    const setVisible = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("dodaiosBrowser", {
      ensureSurface: vi.fn(),
      setVisible,
    } as unknown as ElectronBrowserBridge);

    await hideAllNativeBrowserSurfaces();
    expect(setVisible).toHaveBeenCalledWith("ide-browser", false);
  });

  it("does not hide the main window's surfaces from detached solo or tool windows", async () => {
    const hideAll = vi.fn().mockResolvedValue({ ok: true });
    const setVisible = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("dodaiosBrowser", {
      ensureSurface: vi.fn(),
      setVisible,
      hideAll,
    } as unknown as ElectronBrowserBridge);

    window.history.replaceState(null, "", "/?view=chats&solo=1");
    expect(isMainDesktopWindow()).toBe(false);
    await hideAllNativeBrowserSurfaces();
    expect(hideAll).not.toHaveBeenCalled();
    expect(setVisible).not.toHaveBeenCalled();

    window.history.replaceState(null, "", "/?view=appshot-editor");
    expect(isMainDesktopWindow()).toBe(false);
    await hideAllNativeBrowserSurfaces();
    expect(hideAll).not.toHaveBeenCalled();
    expect(setVisible).not.toHaveBeenCalled();
  });
});
