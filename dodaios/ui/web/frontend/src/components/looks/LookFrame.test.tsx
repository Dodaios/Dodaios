import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LookFrame, READY_TIMEOUT_MS } from "@/components/looks/LookFrame";
import { setUiLanguage } from "@/i18n";
import type { Look } from "@/lib/looksApi";
import { useLooksStore } from "@/store/looks";

const LOOK: Look = {
  id: "pulse-ring",
  name: "Pulse Ring",
  description: "",
  author: "Dodaios",
  version: "1.0.0",
  license: "Apache-2.0",
  attribution: "",
  homepage: "",
  builtin: true,
  preview_url: "/api/looks/pulse-ring/preview",
  frame_url: "/looks-frame/pulse-ring/index.html",
  settings: [
    {
      key: "ring_speed",
      type: "range",
      label: "Ring speed",
      min: 0,
      max: 3,
      step: 0.1,
      default: 1,
    },
    {
      key: "core_color",
      type: "color",
      label: "Core color",
      default: "#38bdf8",
    },
  ],
};

function frameOf(container: HTMLElement): HTMLIFrameElement {
  return container.querySelector("iframe") as HTMLIFrameElement;
}

describe("LookFrame", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    window.localStorage.clear();
    setUiLanguage("en");
    useLooksStore.setState({
      loaded: true,
      active: LOOK.id,
      looks: [LOOK],
      failed: {},
      settingOverrides: {},
    });
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    setUiLanguage("en");
  });

  it("sandboxes the look: scripts only, no same-origin, no pointer input", () => {
    const { container } = render(<LookFrame look={LOOK} state="idle" onFail={() => {}} />);
    const frame = frameOf(container);
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(frame.getAttribute("src")).toBe(LOOK.frame_url);
    expect(frame.className).toContain("pointer-events-none");
  });

  it("falls back when the look never says ready", () => {
    const onFail = vi.fn();
    render(<LookFrame look={LOOK} state="idle" onFail={onFail} />);
    act(() => {
      vi.advanceTimersByTime(READY_TIMEOUT_MS + 10);
    });
    expect(onFail).toHaveBeenCalledOnce();
  });

  it("answers ready with init (including locale and settings) and forwards updates", () => {
    const onFail = vi.fn();
    const { container, rerender } = render(
      <LookFrame look={LOOK} state="idle" onFail={onFail} />,
    );
    const target = frameOf(container).contentWindow as Window;
    const posted = vi.spyOn(target, "postMessage");

    act(() => {
      window.dispatchEvent(
        new MessageEvent("message", { data: { type: "look:ready" }, source: target }),
      );
    });
    expect(posted).toHaveBeenCalledWith(
      expect.objectContaining({
        type: "look:init",
        state: "idle",
        locale: "en",
        settings: { ring_speed: 1, core_color: "#38bdf8" },
      }),
      "*",
    );

    rerender(<LookFrame look={LOOK} state="listening" onFail={onFail} />);
    expect(posted).toHaveBeenCalledWith({ type: "look:state", state: "listening" }, "*");

    act(() => {
      useLooksStore.getState().setLookSetting(LOOK.id, "ring_speed", 2.5);
    });
    expect(posted).toHaveBeenCalledWith(
      { type: "look:settings", settings: { ring_speed: 2.5, core_color: "#38bdf8" } },
      "*",
    );

    act(() => {
      setUiLanguage("de");
    });
    expect(posted).toHaveBeenCalledWith({ type: "look:locale", locale: "de" }, "*");

    act(() => {
      vi.advanceTimersByTime(READY_TIMEOUT_MS + 10);
    });
    expect(onFail).not.toHaveBeenCalled();
  });

  it("ignores ready messages from anywhere but its own frame", () => {
    const onFail = vi.fn();
    render(<LookFrame look={LOOK} state="idle" onFail={onFail} />);
    act(() => {
      window.dispatchEvent(
        new MessageEvent("message", { data: { type: "look:ready" }, source: window }),
      );
      vi.advanceTimersByTime(READY_TIMEOUT_MS + 10);
    });
    expect(onFail).toHaveBeenCalledOnce();
  });
});
