import { createRef } from "react";
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  getElectronBrowserBridge,
  hasElectronBrowserBridge,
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
});
