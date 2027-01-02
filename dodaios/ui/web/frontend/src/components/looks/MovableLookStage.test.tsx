import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  DEFAULT_STAGE_LOOK_SIZE,
  MovableLookStage,
} from "@/components/looks/MovableLookStage";
import { ORB_LOOK_ID, type Look } from "@/lib/looksApi";
import { useLooksStore } from "@/store/looks";

const REACTOR: Look = {
  id: "reactor-v10",
  name: "Reactor V10",
  description: "",
  author: "Tester",
  version: "1.0.0",
  license: "Apache-2.0",
  attribution: "",
  homepage: "",
  builtin: false,
  preview_url: "/api/looks/reactor-v10/preview",
  frame_url: "/looks-frame/reactor-v10/index.html",
  settings: [
    {
      key: "ring_speed",
      type: "range",
      label: "Ring speed",
      group: "Rings",
      min: 0,
      max: 3,
      step: 0.5,
      default: 1,
    },
    {
      key: "pulsate",
      type: "boolean",
      label: "Pulsate",
      default: true,
    },
  ],
};

function firePointer(element: Element, type: string, init: MouseEventInit) {
  fireEvent(element, new MouseEvent(type, { bubbles: true, cancelable: true, ...init }));
}

describe("MovableLookStage", () => {
  beforeEach(() => {
    window.localStorage.clear();
    useLooksStore.setState({
      loaded: true,
      active: ORB_LOOK_ID,
      looks: [REACTOR],
      failed: {},
      settingOverrides: {},
    });
  });

  afterEach(() => {
    cleanup();
  });

  it("renders the fallback glow untouched when the built-in orb is active", () => {
    render(
      <MovableLookStage state="idle">
        <div data-testid="default-glow" />
      </MovableLookStage>,
    );
    expect(screen.getByTestId("default-glow")).toBeTruthy();
    expect(screen.queryByTestId("movable-look-stage")).toBeNull();
  });

  it("supports host-managed drag, mouse-wheel resize, persistence and reset", () => {
    useLooksStore.setState({ active: REACTOR.id });
    const { unmount } = render(
      <div style={{ width: 1000, height: 800 }}>
        <MovableLookStage state="idle">
          <div data-testid="default-glow" />
        </MovableLookStage>
      </div>,
    );

    const stage = screen.getByTestId("movable-look-stage");
    expect(stage.style.width).toBe(`${DEFAULT_STAGE_LOOK_SIZE}px`);

    // Resize larger with wheel up.
    fireEvent.wheel(stage, { deltaY: -100 });
    expect(stage.style.width).toBe(`${DEFAULT_STAGE_LOOK_SIZE + 16}px`);

    // Drag to a new spot.
    firePointer(stage, "pointerdown", { button: 0, clientX: 200, clientY: 200 });
    firePointer(stage, "pointermove", { clientX: 260, clientY: 150 });
    firePointer(stage, "pointerup", { clientX: 260, clientY: 150 });

    const movedLeft = stage.style.left;
    const movedTop = stage.style.top;
    expect(movedLeft).not.toBe("50%");

    // Remount: size and position persist via localStorage.
    unmount();
    render(
      <div style={{ width: 1000, height: 800 }}>
        <MovableLookStage state="idle">
          <div data-testid="default-glow" />
        </MovableLookStage>
      </div>,
    );
    const restored = screen.getByTestId("movable-look-stage");
    expect(restored.style.width).toBe(`${DEFAULT_STAGE_LOOK_SIZE + 16}px`);
    expect(restored.style.left).toBe(movedLeft);
    expect(restored.style.top).toBe(movedTop);

    // Reset restores defaults.
    fireEvent.click(screen.getByTestId("look-stage-reset"));
    expect(restored.style.width).toBe(`${DEFAULT_STAGE_LOOK_SIZE}px`);
    expect(restored.style.left).toBe("50%");
  });

  it("opens declarative look settings popover and persists changes", () => {
    useLooksStore.setState({ active: REACTOR.id });
    render(
      <MovableLookStage state="idle">
        <div />
      </MovableLookStage>,
    );

    fireEvent.click(screen.getByTestId("look-settings-toggle"));
    expect(screen.getByTestId("look-settings-panel")).toBeTruthy();

    const range = screen.getByTestId("look-setting-ring_speed") as HTMLInputElement;
    fireEvent.change(range, { target: { value: "2.5" } });
    expect(useLooksStore.getState().settingOverrides[REACTOR.id]?.ring_speed).toBe(2.5);

    fireEvent.click(screen.getByTestId("look-reset-defaults"));
    expect(useLooksStore.getState().settingOverrides[REACTOR.id]).toBeUndefined();
  });
});
