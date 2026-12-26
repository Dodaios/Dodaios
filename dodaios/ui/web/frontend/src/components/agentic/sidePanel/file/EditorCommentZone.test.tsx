import { cleanup, render, screen } from "@testing-library/react";
import type { editor as Monaco } from "monaco-editor/editor/editor.api";
import { afterEach, expect, it, vi } from "vitest";
import { EditorCommentZone } from "./EditorCommentZone";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function mountComment(viewportHeight: number) {
  let resize!: () => void;
  const disconnect = vi.fn();
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resize = callback; }
    observe() {}
    disconnect = disconnect;
  });
  const height = vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(260);
  const accessor = {
    addZone: vi.fn((_zone: Monaco.IViewZone) => "comment"),
    removeZone: vi.fn(),
    layoutZone: vi.fn(),
  };
  const editor = {
    addOverlayWidget: (widget: Monaco.IOverlayWidget) => document.body.appendChild(widget.getDomNode()),
    removeOverlayWidget: (widget: Monaco.IOverlayWidget) => widget.getDomNode().remove(),
    changeViewZones: (apply: (zones: Monaco.IViewZoneChangeAccessor) => void) => apply(accessor),
    getBottomForLineNumber: (line: number) => line * 20,
    getLineHeightForPosition: () => 20,
    getLayoutInfo: () => ({ height: viewportHeight }),
    getScrollTop: () => 80,
    setScrollTop: vi.fn(),
    render: vi.fn(),
  };
  const { unmount } = render(
    <EditorCommentZone editor={editor as unknown as Monaco.ICodeEditor} afterLineNumber={24}>
      <textarea />
    </EditorCommentZone>,
  );
  const zone = accessor.addZone.mock.calls[0][0];
  return { accessor, zone, editor, height, resize, disconnect, unmount };
}

it("keeps the form aligned with the reserved space when scrolling and resizing, then releases it", () => {
  const { accessor, zone, editor, height, resize, disconnect, unmount } = mountComment(800);
  expect(zone.afterLineNumber).toBe(24);
  expect(zone.heightInPx).toBe(260);
  expect(editor.setScrollTop).not.toHaveBeenCalled();
  const host = screen.getByRole("textbox").parentElement!;
  zone.onDomNodeTop!(400);
  expect(host.style.top).toBe("400px");
  zone.onDomNodeTop!(-10);
  expect(host.style.top).toBe("-10px");
  height.mockReturnValue(340);
  resize();
  expect(zone.heightInPx).toBe(340);
  expect(accessor.layoutZone).toHaveBeenCalledWith("comment");
  unmount();
  expect(disconnect).toHaveBeenCalledOnce();
  expect(accessor.removeZone).toHaveBeenCalledWith("comment");
  expect(host.isConnected).toBe(false);
});

it.each([[550, 190], [180, 460]])("reveals the form without scrolling its line away in a %i px editor", (height, top) => {
  const { editor } = mountComment(height);
  expect(editor.setScrollTop).toHaveBeenCalledWith(top);
});
