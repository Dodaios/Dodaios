import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DictationBar, DictationButton, formatElapsed } from "@/components/agentchat/DictationButton";
import { clearVoiceInputLevel, setVoiceInputLevel } from "@/lib/voiceInputLevel";

function mockCanvas2d() {
  const fillRects: Array<{ x: number; y: number; w: number; h: number }> = [];
  const ctx = {
    save: vi.fn(),
    restore: vi.fn(),
    scale: vi.fn(),
    clearRect: vi.fn(),
    beginPath: vi.fn(),
    fill: vi.fn(),
    rect: vi.fn((x: number, y: number, w: number, h: number) => {
      fillRects.push({ x, y, w, h });
    }),
    roundRect: vi.fn((x: number, y: number, w: number, h: number) => {
      fillRects.push({ x, y, w, h });
    }),
    fillStyle: "",
    globalAlpha: 1,
  };
  const spy = vi
    .spyOn(HTMLCanvasElement.prototype, "getContext")
    .mockReturnValue(ctx as unknown as CanvasRenderingContext2D);
  return { ctx, fillRects, restore: () => spy.mockRestore() };
}

describe("DictationButton", () => {
  afterEach(() => {
    clearVoiceInputLevel();
    vi.restoreAllMocks();
  });

  it("formats elapsed dictation durations cleanly", () => {
    expect(formatElapsed(0)).toBe("0:00");
    expect(formatElapsed(7_000)).toBe("0:07");
    expect(formatElapsed(65_000)).toBe("1:05");
  });

  it("renders a microphone button when idle and toggles on click", () => {
    const onToggle = vi.fn();
    render(
      <DictationButton
        dictating={false}
        onToggle={onToggle}
        startLabel="Dictate"
        stopLabel="Stop dictation"
      />,
    );
    const button = screen.getByTestId("dictation-button");
    expect(button.getAttribute("aria-label")).toBe("Dictate");
    fireEvent.click(button);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it("shows live waveform, cancel, and stop controls while dictating", () => {
    const canvasMock = mockCanvas2d();
    const onToggle = vi.fn();
    const onCancel = vi.fn();
    try {
      render(
        <DictationButton
          dictating
          onToggle={onToggle}
          onCancel={onCancel}
          startLabel="Dictate"
          stopLabel="Stop dictation"
        />,
      );
      const status = screen.getByTestId("dictation-status");
      expect(status.getAttribute("role")).toBe("status");
      expect(screen.getByTestId("dictation-waveform")).toBeTruthy();

      fireEvent.click(screen.getByTestId("dictation-cancel"));
      expect(onCancel).toHaveBeenCalledTimes(1);

      fireEvent.click(screen.getByTestId("dictation-stop"));
      expect(onToggle).toHaveBeenCalledTimes(1);
    } finally {
      canvasMock.restore();
    }
  });

  it("shows a transcribing status pill after Stop until the text lands", () => {
    const { rerender } = render(
      <DictationButton
        dictating={false}
        transcribing
        onToggle={vi.fn()}
        startLabel="Dictate"
        stopLabel="Stop dictation"
      />,
    );
    expect(screen.getByTestId("dictation-transcribing")).toBeTruthy();
    expect(screen.queryByTestId("dictation-stop")).toBeNull();

    rerender(
      <DictationButton
        dictating={false}
        transcribing
        sendQueued
        onToggle={vi.fn()}
        startLabel="Dictate"
        stopLabel="Stop dictation"
      />,
    );
    expect(screen.getByTestId("dictation-transcribing").textContent).toBeTruthy();
  });
});

describe("DictationBar", () => {
  afterEach(() => {
    clearVoiceInputLevel();
    vi.restoreAllMocks();
  });

  it("renders full-width cancel, scrolling waveform, and stop controls", () => {
    const canvasMock = mockCanvas2d();
    const onStop = vi.fn();
    const onCancel = vi.fn();
    try {
      render(
        <DictationBar
          dictating
          onStop={onStop}
          onCancel={onCancel}
          stopLabel="Stop dictation"
        />,
      );
      expect(screen.getByTestId("dictation-status")).toBeTruthy();
      expect(screen.getByTestId("dictation-waveform")).toBeTruthy();

      fireEvent.click(screen.getByTestId("dictation-cancel"));
      expect(onCancel).toHaveBeenCalledTimes(1);

      fireEvent.click(screen.getByTestId("dictation-stop"));
      expect(onStop).toHaveBeenCalledTimes(1);
    } finally {
      canvasMock.restore();
    }
  });

  it("draws taller waveform bars as live voice level rises", () => {
    vi.useFakeTimers();
    const canvasMock = mockCanvas2d();
    let rafCallback: FrameRequestCallback | null = null;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      rafCallback = cb;
      return 1;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    try {
      render(
        <DictationBar
          dictating
          onStop={vi.fn()}
          onCancel={vi.fn()}
          stopLabel="Stop dictation"
        />,
      );
      canvasMock.fillRects.length = 0;
      const now = performance.now();
      setVoiceInputLevel(0.92, "native", now + 50);
      act(() => {
        rafCallback?.(now + 50);
        rafCallback?.(now + 100);
      });
      const maxHeight = Math.max(...canvasMock.fillRects.map((r) => r.h));
      expect(maxHeight).toBeGreaterThan(8);
    } finally {
      canvasMock.restore();
      vi.useRealTimers();
    }
  });

  it("shows transcribing status when recording ended and text is finishing", () => {
    render(
      <DictationBar
        dictating={false}
        transcribing
        onStop={vi.fn()}
        onCancel={vi.fn()}
        stopLabel="Stop dictation"
      />,
    );
    expect(screen.getByTestId("dictation-transcribing")).toBeTruthy();
    expect(screen.queryByTestId("dictation-waveform")).toBeNull();
  });
});
