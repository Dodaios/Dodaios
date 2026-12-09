import { beforeEach, describe, expect, it } from "vitest";
import type { BrowserAnnotation } from "@/lib/electronBrowser";
import {
  browserAnnotationScreenshotNames,
  dataUrlToPngFile,
  formatBrowserAnnotationsForPrompt,
  LIVE_ANNOTATION_SCREENSHOT_NAME,
  shortAnnotationTarget,
  shortBrowserPageLabel,
  useBrowserAnnotationsStore,
} from "./browserAnnotations";
import { computeFloatingPosition, scaleRectToContainer } from "./BrowserAnnotationComposer";

function makeAnnotation(overrides: Partial<BrowserAnnotation> = {}): BrowserAnnotation {
  return {
    id: "ann_1",
    number: 1,
    kind: "element",
    url: "http://localhost:5173/dashboard",
    pageTitle: "Dashboard",
    comment: "Make the CTA button larger",
    rect: { x: 100, y: 20, width: 120, height: 36 },
    pageRect: { x: 100, y: 140, width: 120, height: 36 },
    viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 120, dpr: 2 },
    element: {
      tagName: "button",
      className: "cta-primary",
      selector: "header.top-nav > button.cta-primary",
      dataTestId: "upgrade-btn",
      text: "Upgrade",
      reactComponent: "Header > UpgradeButton",
      sourceHint: "src/components/Header.tsx:42",
      outerHtmlSnippet: '<button class="cta-primary" data-testid="upgrade-btn">',
      styles: {
        fontSize: "13px",
        color: "rgb(255, 255, 255)",
        backgroundColor: "rgb(30, 41, 59)",
        padding: "6px 12px",
      },
    },
    createdAt: 1700000000000,
    ...overrides,
  };
}

beforeEach(() => {
  useBrowserAnnotationsStore.setState({
    byTarget: {},
    pendingScreenshots: {},
    removedScreenshots: {},
    focusNonce: {},
  });
});

describe("browserAnnotations store and formatter", () => {
  it("formats multiple numbered element and region annotations with rich DOM context", () => {
    const a1 = makeAnnotation();
    const a2 = makeAnnotation({
      id: "ann_2",
      number: 2,
      kind: "region",
      comment: "Increase gap between these stat cards",
      rect: { x: 24, y: 180, width: 760, height: 140 },
      pageRect: { x: 24, y: 300, width: 760, height: 140 },
      element: undefined,
      regionElements: [
        { tagName: "div", selector: "div.stat-card:nth-of-type(1)", text: "Revenue $12,400" },
        { tagName: "div", selector: "div.stat-card:nth-of-type(2)", text: "Active Users 842" },
      ],
    });
    const a3 = makeAnnotation({
      id: "ann_3",
      number: 3,
      comment: "Align icon with label",
      element: { tagName: "span", selector: "nav > span.label", text: "Settings" },
    });

    const formatted = formatBrowserAnnotationsForPrompt(
      [
        {
          id: "ba-1",
          url: "http://localhost:5173/dashboard",
          pageTitle: "Dashboard",
          annotations: [a1, a2, a3],
          screenshotDataUrl: "data:image/png;base64,iVBORw0KGgo=",
          createdAt: 1700000000000,
        },
      ],
      "Please apply all three fixes.",
    );

    expect(formatted).toContain("[In-App Browser Annotations]");
    expect(formatted).toContain('Page: http://localhost:5173/dashboard ("Dashboard")');
    expect(formatted).toContain("Numbered pins (#1, #2, ...) match the markers in the attached annotated screenshot.");
    expect(formatted).toContain("1. [Element] Make the CTA button larger");
    expect(formatted).toContain("Component: Header > UpgradeButton (src/components/Header.tsx:42)");
    expect(formatted).toContain("Selector: `header.top-nav > button.cta-primary`");
    expect(formatted).toContain('data-testid="upgrade-btn"');
    expect(formatted).toContain("2. [Region] Increase gap between these stat cards");
    expect(formatted).toContain("`div.stat-card:nth-of-type(1)`");
    expect(formatted).toContain("3. [Element] Align icon with label");
    expect(formatted.endsWith("Please apply all three fixes.")).toBe(true);
  });

  it("stages bundles, queues screenshots, renumbers on single removal, and supports take/restore", () => {
    const store = useBrowserAnnotationsStore.getState();
    const bundleId = store.attachBundle("session-1", {
      url: "http://localhost:5173/",
      annotations: [
        makeAnnotation({ id: "a1", number: 1, comment: "First" }),
        makeAnnotation({ id: "a2", number: 2, comment: "Second" }),
      ],
      screenshotDataUrl: "data:image/png;base64,iVBORw0KGgo=",
    });

    expect(bundleId).toBeTruthy();
    expect(useBrowserAnnotationsStore.getState().byTarget["session-1"]).toHaveLength(1);
    expect(useBrowserAnnotationsStore.getState().focusNonce["session-1"]).toBe(1);

    const shots = useBrowserAnnotationsStore.getState().consumePendingScreenshots("session-1");
    expect(shots).toHaveLength(1);
    expect(shots[0].filename).toMatch(/^browser-annotations-.*\.png$/);
    expect(useBrowserAnnotationsStore.getState().consumePendingScreenshots("session-1")).toHaveLength(0);

    // Removing #1 renumbers #2 -> #1
    useBrowserAnnotationsStore.getState().removeAnnotation("session-1", bundleId!, "a1");
    const afterRemove = useBrowserAnnotationsStore.getState().byTarget["session-1"][0].annotations;
    expect(afterRemove).toHaveLength(1);
    expect(afterRemove[0].id).toBe("a2");
    expect(afterRemove[0].number).toBe(1);

    // Take and restore for Escape recall / send failure
    const taken = useBrowserAnnotationsStore.getState().takeBundles("session-1");
    expect(taken).toHaveLength(1);
    expect(useBrowserAnnotationsStore.getState().byTarget["session-1"]).toBeUndefined();
    useBrowserAnnotationsStore.getState().restoreBundles("session-1", taken);
    expect(useBrowserAnnotationsStore.getState().byTarget["session-1"]).toHaveLength(1);

    // Removing the last annotation drops the empty bundle
    useBrowserAnnotationsStore.getState().removeAnnotation("session-1", bundleId!, "a2");
    expect(useBrowserAnnotationsStore.getState().byTarget["session-1"]).toBeUndefined();
  });

  it("converts a PNG data URL to a File and builds readable short labels", () => {
    const file = dataUrlToPngFile("data:image/png;base64,iVBORw0KGgo=", "shot.png");
    expect(file).not.toBeNull();
    expect(file?.name).toBe("shot.png");
    expect(file?.type).toBe("image/png");
    expect(file?.size).toBeGreaterThan(0);

    expect(shortBrowserPageLabel("http://localhost:5173/settings")).toBe("localhost:5173/settings");
    expect(shortAnnotationTarget(makeAnnotation())).toBe("UpgradeButton <button>");
  });

  it("positions the floating composer on the right side, flips left near right edge, and clamps corners", () => {
    // Left-side selection -> places on the right side
    const rightPos = computeFloatingPosition({ x: 40, y: 100, width: 120, height: 60 }, 800, 600);
    expect(rightPos).toEqual({ left: 170, top: 100 });

    // Right-edge selection -> flips to the left side
    const leftPos = computeFloatingPosition({ x: 640, y: 100, width: 120, height: 60 }, 800, 600);
    expect(leftPos).toEqual({ left: 350, top: 100 });

    // Bottom-right corner -> flips left and clamps vertically inside the stage
    const cornerPos = computeFloatingPosition({ x: 660, y: 540, width: 120, height: 50 }, 800, 600);
    expect(cornerPos.left).toBe(370);
    expect(cornerPos.top).toBeLessThanOrEqual(600 - 128 - 10);
    expect(cornerPos.top).toBeGreaterThanOrEqual(10);

    // Scales webpage viewport rect accurately into zoomed host stage coordinates
    const scaled = scaleRectToContainer(
      { x: 100, y: 50, width: 400, height: 200 },
      { width: 1000, height: 800, scrollX: 0, scrollY: 0, dpr: 1 },
      800,
      640,
    );
    expect(scaled).toEqual({ x: 80, y: 40, width: 320, height: 160 });
  });

  it("tracks screenshot filenames per bundle, preserves live screenshots during text-only updates, and cleans them on removal", () => {
    const store = useBrowserAnnotationsStore.getState();
    const png = "data:image/png;base64,iVBORw0KGgo=";

    // Live bundle capture records LIVE_ANNOTATION_SCREENSHOT_NAME
    store.upsertLiveBundle("session-2", {
      id: "live:1",
      url: "http://localhost:5173/",
      annotations: [makeAnnotation({ id: "a1", number: 1, comment: "First" })],
      screenshotDataUrl: png,
    });
    const firstState = useBrowserAnnotationsStore.getState();
    expect(firstState.byTarget["session-2"][0].screenshotFilename).toBe(LIVE_ANNOTATION_SCREENSHOT_NAME);
    expect(firstState.consumePendingScreenshots("session-2")).toHaveLength(1);

    // Phase-1 update without screenshotDataUrl preserves the existing screenshot without duplicating uploads
    store.upsertLiveBundle("session-2", {
      id: "live:1",
      url: "http://localhost:5173/",
      annotations: [
        makeAnnotation({ id: "a1", number: 1, comment: "First" }),
        makeAnnotation({ id: "a2", number: 2, comment: "Second" }),
      ],
    });
    const secondState = useBrowserAnnotationsStore.getState();
    expect(secondState.byTarget["session-2"][0].screenshotDataUrl).toBe(png);
    expect(secondState.byTarget["session-2"][0].screenshotFilename).toBe(LIVE_ANNOTATION_SCREENSHOT_NAME);
    expect(secondState.consumePendingScreenshots("session-2")).toHaveLength(0);

    // Attaching a second timestamped bundle adds its own filename to browserAnnotationScreenshotNames
    const extraId = store.attachBundle("session-2", {
      url: "http://localhost:5173/settings",
      annotations: [makeAnnotation({ id: "a3", number: 1, comment: "Extra" })],
      screenshotDataUrl: png,
      createdAt: 1700000000000,
    });
    const bundles = useBrowserAnnotationsStore.getState().byTarget["session-2"];
    const extraFilename = bundles.find((b) => b.id === extraId)?.screenshotFilename;
    expect(extraFilename).toMatch(/^browser-annotations-.*\.png$/);

    const hidden = browserAnnotationScreenshotNames(bundles);
    expect(hidden.has(LIVE_ANNOTATION_SCREENSHOT_NAME)).toBe(true);
    expect(hidden.has(extraFilename!)).toBe(true);

    // Removing the extra bundle queues its specific screenshot filename and drops its unconsumed pending shot
    store.removeBundle("session-2", extraId!);
    expect(useBrowserAnnotationsStore.getState().consumePendingScreenshots("session-2")).toHaveLength(0);
    expect(useBrowserAnnotationsStore.getState().consumeRemovedScreenshots("session-2")).toEqual([extraFilename]);
    expect(browserAnnotationScreenshotNames([])).toEqual(new Set());
  });
});
