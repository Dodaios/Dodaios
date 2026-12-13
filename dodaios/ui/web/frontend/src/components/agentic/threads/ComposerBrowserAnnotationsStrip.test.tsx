import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BrowserAnnotationBundle } from "../sidePanel/browser/browserAnnotations";
import { ComposerBrowserAnnotationsStrip } from "./ComposerBrowserAnnotationsStrip";

const SAMPLE_PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";

function makeBundle(overrides: Partial<BrowserAnnotationBundle> = {}): BrowserAnnotationBundle {
  return {
    id: "live:browser",
    url: "https://github.com/Dodaios/Dodaios",
    pageTitle: "Dodaios",
    annotations: [
      {
        id: "ann-1",
        number: 1,
        kind: "region",
        url: "https://github.com/Dodaios/Dodaios",
        comment: "Tighten spacing here",
        rect: { x: 10, y: 20, width: 271, height: 191 },
        pageRect: { x: 10, y: 20, width: 271, height: 191 },
        viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0, dpr: 1 },
        createdAt: 1700000000000,
      },
    ],
    screenshotDataUrl: SAMPLE_PNG,
    screenshotFilename: "browser-annotations.png",
    createdAt: 1700000000000,
    ...overrides,
  };
}

afterEach(() => {
  cleanup();
});

describe("ComposerBrowserAnnotationsStrip", () => {
  it("renders a clickable Screenshot badge in the header that opens the lightbox without collapsing the card", () => {
    render(
      <ComposerBrowserAnnotationsStrip
        bundles={[makeBundle()]}
        onRemoveBundle={vi.fn()}
        onRemoveAnnotation={vi.fn()}
      />,
    );

    const badge = screen.getByTestId("composer-browser-annotation-screenshot");
    expect(badge.textContent).toBe("Screenshot");
    expect(screen.getByTestId("composer-browser-annotation-list")).toBeTruthy();

    fireEvent.click(badge);

    const viewer = screen.getByTestId("chat-media-viewer");
    const img = viewer.querySelector("img");
    expect(img).not.toBeNull();
    expect(img?.getAttribute("src")).toBe(SAMPLE_PNG);
    expect(screen.getByTestId("composer-browser-annotation-list")).toBeTruthy();
  });

  it("omits the Screenshot badge when a bundle has no screenshot and supports preview fallback", () => {
    const { rerender } = render(
      <ComposerBrowserAnnotationsStrip
        bundles={[makeBundle({ screenshotDataUrl: undefined, screenshotFilename: undefined })]}
        onRemoveBundle={vi.fn()}
        onRemoveAnnotation={vi.fn()}
      />,
    );
    expect(screen.queryByTestId("composer-browser-annotation-screenshot")).toBeNull();

    rerender(
      <ComposerBrowserAnnotationsStrip
        bundles={[makeBundle({ screenshotDataUrl: undefined, screenshotFilename: "browser-annotations.png" })]}
        screenshotPreviews={{ "browser-annotations.png": `blob:${window.location.origin}/shot-preview` }}
        onRemoveBundle={vi.fn()}
        onRemoveAnnotation={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByTestId("composer-browser-annotation-screenshot"));
    const img = screen.getByTestId("chat-media-viewer").querySelector("img");
    expect(img?.getAttribute("src")).toBe(`blob:${window.location.origin}/shot-preview`);
  });

  it("toggles collapse from both the header label and chevron button", () => {
    render(
      <ComposerBrowserAnnotationsStrip
        bundles={[makeBundle()]}
        onRemoveBundle={vi.fn()}
        onRemoveAnnotation={vi.fn()}
      />,
    );

    expect(screen.getByTestId("composer-browser-annotation-list")).toBeTruthy();
    fireEvent.click(screen.getByTestId("composer-browser-annotation-chevron"));
    expect(screen.queryByTestId("composer-browser-annotation-list")).toBeNull();
    fireEvent.click(screen.getByTestId("composer-browser-annotation-toggle"));
    expect(screen.getByTestId("composer-browser-annotation-list")).toBeTruthy();
  });
});
