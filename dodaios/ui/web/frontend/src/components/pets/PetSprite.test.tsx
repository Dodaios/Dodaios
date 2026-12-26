import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PetSprite, integerScaleFor, spriteFrameAt } from "@/components/pets/PetSprite";
import { resolvePetAnimation, type PetAnimation } from "@/lib/petStates";

let reducedMotion = false;

function installMatchMedia() {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: vi.fn((query: string) => ({
      matches: query.includes("prefers-reduced-motion") ? reducedMotion : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

const ANIMATIONS: Record<string, PetAnimation> = {
  idle: { row: 0, frames: 4, fps: 4, loop: true },
  listening: { row: 1, frames: 2, fps: 8, loop: true },
  success: { row: 4, frames: 3, fps: 10, loop: false },
};

const PET = { sheet_url: "/api/pets/gigi/sheet.png", frame_size: 48, animations: ANIMATIONS };

function cell(): HTMLElement {
  return screen.getByTestId("pet-sprite-cell");
}

beforeEach(() => {
  reducedMotion = false;
  installMatchMedia();
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("resolvePetAnimation", () => {
  it("uses a state's own row when the manifest has one", () => {
    expect(resolvePetAnimation(ANIMATIONS, "listening")?.row).toBe(1);
  });

  it("walks the fallback chain for a missing state", () => {
    // thinking → listening; talking → listening; sleeping → idle.
    expect(resolvePetAnimation(ANIMATIONS, "thinking")?.row).toBe(1);
    expect(resolvePetAnimation(ANIMATIONS, "talking")?.row).toBe(1);
    expect(resolvePetAnimation(ANIMATIONS, "sleeping")?.row).toBe(0);
    expect(resolvePetAnimation({ idle: ANIMATIONS.idle }, "thinking")?.row).toBe(0);
  });

  it("draws nothing for a manifest without idle", () => {
    expect(resolvePetAnimation({}, "idle")).toBeNull();
  });
});

describe("PetSprite", () => {
  it("cuts one cell at source size and enlarges it by a whole factor", () => {
    render(<PetSprite pet={PET} state="listening" scale={2.6} label="Gigi" />);
    const box = screen.getByRole("img", { name: "Gigi" });
    expect(box.style.width).toBe("144px");
    expect(cell().style.transform).toBe("scale(3) translate3d(0px, 0px, 0)");
    expect(cell().style.backgroundPosition).toBe("0px -48px");
    expect(cell().style.backgroundImage).toContain("/api/pets/gigi/sheet.png");
  });

  it("steps a looping row at the manifest's fps and wraps via GPU transform", () => {
    render(<PetSprite pet={PET} state="idle" scale={1} />);
    expect(cell().style.transform).toBe("scale(1) translate3d(0px, 0px, 0)");
    act(() => vi.advanceTimersByTime(250));
    expect(cell().style.transform).toBe("scale(1) translate3d(-48px, 0px, 0)");
    act(() => vi.advanceTimersByTime(750));
    expect(cell().style.transform).toBe("scale(1) translate3d(0px, 0px, 0)");
  });

  it("holds the last frame of a one-shot row", () => {
    render(<PetSprite pet={PET} state="success" scale={1} />);
    act(() => vi.advanceTimersByTime(1000));
    expect(cell().style.backgroundPosition).toBe("0px -192px");
    expect(cell().style.transform).toBe("scale(1) translate3d(-96px, 0px, 0)");
  });

  it("shows frame 0 still under reduced motion", () => {
    reducedMotion = true;
    render(<PetSprite pet={PET} state="idle" scale={1} />);
    act(() => vi.advanceTimersByTime(1000));
    expect(cell().style.transform).toBe("scale(1) translate3d(0px, 0px, 0)");
  });

  it("synchronizes looping frames across sprites mounted at different times", () => {
    const { rerender } = render(<PetSprite pet={PET} state="idle" scale={1} />);
    expect(screen.getByTestId("pet-sprite-cell").style.transform).toBe(
      "scale(1) translate3d(0px, 0px, 0)",
    );

    // Advance by 2 frames (500ms at 4 fps) before mounting a second sprite.
    act(() => vi.advanceTimersByTime(500));
    expect(screen.getByTestId("pet-sprite-cell").style.transform).toBe(
      "scale(1) translate3d(-96px, 0px, 0)",
    );

    rerender(
      <>
        <PetSprite pet={PET} state="idle" scale={1} />
        <PetSprite pet={PET} state="idle" scale={1} />
      </>,
    );

    const cells = screen.getAllByTestId("pet-sprite-cell");
    expect(cells).toHaveLength(2);
    expect(cells[0].style.transform).toBe("scale(1) translate3d(-96px, 0px, 0)");
    expect(cells[1].style.transform).toBe("scale(1) translate3d(-96px, 0px, 0)");

    // Next tick moves both sprites to frame 3 in lockstep.
    act(() => vi.advanceTimersByTime(250));
    expect(cells[0].style.transform).toBe("scale(1) translate3d(-144px, 0px, 0)");
    expect(cells[1].style.transform).toBe("scale(1) translate3d(-144px, 0px, 0)");
  });

  it("is decorative without a label", () => {
    render(<PetSprite pet={PET} state="idle" scale={1} />);
    expect(screen.getByTestId("pet-sprite").getAttribute("aria-hidden")).toBe("true");
  });

  it("plays a one-shot act from acts_sheet_url and notifies onActComplete", () => {
    const onActComplete = vi.fn();
    const petWithActs = {
      ...PET,
      acts_sheet_url: "/api/pets/dodaios/acts.png",
      acts: {
        work_turbo: { row: 2, frames: 3, fps: 10, loop: false },
      },
    };
    render(<PetSprite pet={petWithActs} state="working" act="work_turbo" onActComplete={onActComplete} scale={1} />);
    expect(screen.getByTestId("pet-sprite").dataset.act).toBe("work_turbo");
    expect(cell().style.backgroundImage).toContain("/api/pets/dodaios/acts.png");
    expect(cell().style.backgroundPosition).toBe("0px -96px");

    act(() => vi.advanceTimersByTime(100));
    expect(cell().style.transform).toBe("scale(1) translate3d(-48px, 0px, 0)");
    expect(onActComplete).not.toHaveBeenCalled();

    act(() => vi.advanceTimersByTime(200));
    expect(onActComplete).toHaveBeenCalledTimes(1);
  });

  it("falls back cleanly to the base state sheet when act is unknown or acts_sheet_url is absent", () => {
    render(<PetSprite pet={PET} state="idle" act="work_turbo" scale={1} />);
    expect(screen.getByTestId("pet-sprite").dataset.act).toBeUndefined();
    expect(cell().style.backgroundImage).toContain("/api/pets/gigi/sheet.png");
  });
});

describe("integerScaleFor", () => {
  it("fits a frame into a box with a whole-number factor", () => {
    expect(integerScaleFor(48, 168)).toBe(3);
    expect(integerScaleFor(32, 96)).toBe(3);
    expect(integerScaleFor(64, 40)).toBe(1);
  });
});

describe("spriteFrameAt (the desktop's playback order)", () => {
  it("plays a blink accent once every few loops", () => {
    const seen = Array.from({ length: 23 }, (_, step) =>
      spriteFrameAt(step, 8, { accentFrames: 1, accentEvery: 3 }),
    );
    expect(seen.slice(0, 21)).toEqual([0, 1, 2, 3, 4, 5, 6, 0, 1, 2, 3, 4, 5, 6, 0, 1, 2, 3, 4, 5, 6]);
    expect(seen[21]).toBe(7);
    expect(seen[22]).toBe(0);
  });

  it("swings the talking row back and forth", () => {
    const seen = Array.from({ length: 8 }, (_, step) => spriteFrameAt(step, 4, { swing: true }));
    expect(seen).toEqual([0, 1, 2, 3, 2, 1, 0, 1]);
  });

  it("holds a one-shot on its last frame and wraps a plain loop", () => {
    expect(spriteFrameAt(9, 3, { loop: false })).toBe(2);
    expect(spriteFrameAt(5, 4)).toBe(1);
    expect(spriteFrameAt(3, 1)).toBe(0);
  });
});
