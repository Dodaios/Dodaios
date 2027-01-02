import { useRef } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { computeToolbarPosition, SelectionActionBar } from "./SelectionActionBar";

function Host({
  onQuote,
  onAskSideChat,
  hidden = false,
}: {
  onQuote?: (text: string) => void;
  onAskSideChat?: (text: string) => void;
  hidden?: boolean;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  return (
    <div>
      <p data-testid="outside">Outside passage</p>
      <div ref={ref} hidden={hidden} data-testid="scope">
        <p data-testid="inside">Reasoning trace finding</p>
        <pre data-testid="code">const retryCap = 9;</pre>
        <textarea data-testid="input" defaultValue="Editable field" />
      </div>
      <SelectionActionBar containerRef={ref} onQuote={onQuote} onAskSideChat={onAskSideChat} />
    </div>
  );
}

function selectNodeText(element: HTMLElement, text?: string) {
  const node = element.firstChild ?? element;
  const range = document.createRange();
  range.selectNodeContents(node);
  const selection = window.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
  if (text !== undefined && selection) {
    vi.spyOn(selection, "toString").mockReturnValue(text);
  }
  act(() => {
    document.dispatchEvent(new Event("selectionchange"));
  });
}

afterEach(() => {
  window.getSelection()?.removeAllRanges();
  vi.restoreAllMocks();
  cleanup();
});

describe("SelectionActionBar", () => {
  it("shows Ask in side chat and Quote for selected text inside the container and invokes handlers", () => {
    const onQuote = vi.fn();
    const onAskSideChat = vi.fn();
    render(<Host onQuote={onQuote} onAskSideChat={onAskSideChat} />);

    selectNodeText(screen.getByTestId("inside"));
    expect(screen.getByTestId("selection-action-bar")).toBeTruthy();
    expect(screen.getByTestId("selection-ask-side-chat").textContent).toBe("Ask in side chat");
    expect(screen.getByTestId("selection-quote").textContent).toBe("Quote");

    fireEvent.click(screen.getByTestId("selection-quote"));
    expect(onQuote).toHaveBeenCalledWith("Reasoning trace finding");
    expect(screen.queryByTestId("selection-action-bar")).toBeNull();

    selectNodeText(screen.getByTestId("code"));
    fireEvent.click(screen.getByTestId("selection-ask-side-chat"));
    expect(onAskSideChat).toHaveBeenCalledWith("const retryCap = 9;");
    expect(screen.queryByTestId("selection-action-bar")).toBeNull();
  });

  it("ignores selections outside the container, in hidden containers, or inside text inputs", () => {
    const onQuote = vi.fn();
    const { rerender } = render(<Host onQuote={onQuote} />);

    selectNodeText(screen.getByTestId("outside"));
    expect(screen.queryByTestId("selection-action-bar")).toBeNull();

    selectNodeText(screen.getByTestId("input"));
    expect(screen.queryByTestId("selection-action-bar")).toBeNull();

    rerender(<Host onQuote={onQuote} hidden />);
    selectNodeText(screen.getByTestId("inside"));
    expect(screen.queryByTestId("selection-action-bar")).toBeNull();
  });

  it("dismisses on Escape, contextmenu, and active pointer drag", () => {
    render(<Host onQuote={vi.fn()} onAskSideChat={vi.fn()} />);

    selectNodeText(screen.getByTestId("inside"));
    expect(screen.getByTestId("selection-action-bar")).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("selection-action-bar")).toBeNull();

    selectNodeText(screen.getByTestId("inside"));
    expect(screen.getByTestId("selection-action-bar")).toBeTruthy();
    fireEvent.pointerDown(document, { button: 2 });
    fireEvent.contextMenu(document);
    fireEvent.pointerUp(window, { button: 2 });
    expect(screen.queryByTestId("selection-action-bar")).toBeNull();
  });

  it("omits buttons whose handler is not provided", () => {
    render(<Host onQuote={vi.fn()} />);
    selectNodeText(screen.getByTestId("inside"));
    expect(screen.queryByTestId("selection-ask-side-chat")).toBeNull();
    expect(screen.getByTestId("selection-quote")).toBeTruthy();
  });

  it("anchors above the selection and flips below when near the top edge", () => {
    const container = { top: 40, bottom: 700, left: 0, width: 800, height: 660 };
    const above = computeToolbarPosition(
      { top: 200, bottom: 224, left: 300, width: 200, height: 24 },
      container,
      200,
      36,
      { width: 1000, height: 800 },
    );
    expect(above).toEqual({ left: 300, top: 156 });

    const flipped = computeToolbarPosition(
      { top: 50, bottom: 74, left: 10, width: 80, height: 24 },
      container,
      200,
      36,
      { width: 1000, height: 800 },
    );
    expect(flipped).toEqual({ left: 8, top: 82 });
  });
});
