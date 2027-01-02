import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

const motion = vi.hoisted(() => ({ reduced: false }));
vi.mock("@/lib/windowActivity", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/windowActivity")>()),
  usePrefersReducedMotion: () => motion.reduced,
}));

import { buildMotionTable, compactClips } from "@/components/pets/CreateMotionPetDialog";
import { PetFigure } from "@/components/pets/PetFigure";
import { PetMark } from "@/components/pets/PetMark";
import { petKeys } from "@/hooks/usePets";
import { PET_STATES, type PetState } from "@/lib/petStates";
import type { Pet, PetMotionClip, PetsState } from "@/lib/petsApi";
import { useEventStore } from "@/store/events";
import { usePresenceStore } from "@/store/presence";

function clip(url: string, from: string, extra: Partial<PetMotionClip> = {}): PetMotionClip {
  return { clip: url, url, loop: true, max_ms: null, from, focal: [0.5, 0.4], zoom: 1, ...extra };
}

/** A synthetic motion pet with every state resolved the way the backend sends it. */
function motionPet(id = "u0123456789abcdef"): Pet {
  const own: Partial<Record<PetState, PetMotionClip>> = {
    idle: clip(`/m/${id}/idle.mp4`, "idle"),
    working: clip(`/m/${id}/work.webm`, "working", { zoom: 1.6 }),
    success: clip(`/m/${id}/yay.mp4`, "success", { loop: false, max_ms: 1200 }),
  };
  const states = Object.fromEntries(
    PET_STATES.map((state) => [
      state,
      own[state] ?? (state === "searching" || state === "thinking" ? own.working : own.idle),
    ]),
  );
  return {
    id,
    name: "Face",
    description: "",
    builtin: false,
    kind: "motion",
    frame_size: 0,
    animations: {},
    sheet_url: "",
    motion: {
      poster_url: `/m/${id}/poster.png`,
      frame: "circle",
      min_motion_px: 32,
      focal: [0.5, 0.4],
      zoom: 1,
      states,
    },
  };
}

function spritePet(id: string): Pet {
  return {
    id,
    name: id,
    description: "",
    builtin: true,
    kind: "sprite",
    frame_size: 48,
    animations: { idle: { row: 0, frames: 1, fps: 1, loop: true } },
    sheet_url: `/api/pets/${id}/sheet.png`,
  };
}

function renderWith(state: PetsState, ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(petKeys.all, state);
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

const ACTIVE_MOTION: PetsState = { active: "u0123456789abcdef", pets: [spritePet("gigi"), motionPet()] };

afterEach(() => {
  cleanup();
  motion.reduced = false;
  vi.useRealTimers();
  useEventStore.setState({ voiceState: "idle" });
  usePresenceStore.getState().reset();
});

describe("PetMark with a motion pet", () => {
  it("draws the poster first and the state's clip over it", () => {
    renderWith(ACTIVE_MOTION, <PetMark size={48} state="working" label="Jarvis" />);
    const box = screen.getByTestId("pet-motion");
    expect(box.getAttribute("role")).toBe("img");
    expect(box.getAttribute("aria-label")).toBe("Jarvis");
    expect(box.dataset.plan).toBe("clip");
    expect(screen.getByTestId("pet-motion-poster").getAttribute("src")).toBe(
      "/m/u0123456789abcdef/poster.png",
    );
    const video = screen.getByTestId("pet-motion-clip") as HTMLVideoElement;
    expect(video.getAttribute("src")).toBe("/m/u0123456789abcdef/work.webm");
    expect(video.muted).toBe(true);
    expect(video.loop).toBe(true);
    expect(video.style.transform).toBe("scale(1.6)");
  });

  it("follows the presence when reactive (listening borrows idle, thinking plays working)", () => {
    renderWith(ACTIVE_MOTION, <PetMark size={48} reactive />);
    act(() => usePresenceStore.getState().setSignals({ voice: "thinking" }));
    expect(screen.getByTestId("pet-motion").dataset.state).toBe("thinking");
    expect(screen.getByTestId("pet-motion-clip").getAttribute("src")).toContain("work.webm");
    act(() => usePresenceStore.getState().setSignals({ voice: "listening" }));
    expect(screen.getByTestId("pet-motion-clip").getAttribute("src")).toContain("idle.mp4");
  });

  it("never starts a clip under reduced motion", () => {
    motion.reduced = true;
    renderWith(ACTIVE_MOTION, <PetMark size={96} state="working" />);
    expect(screen.getByTestId("pet-motion").dataset.reason).toBe("reduced-motion");
    expect(screen.queryByTestId("pet-motion-clip")).toBeNull();
    expect(screen.getByTestId("pet-motion-poster")).toBeTruthy();
  });

  it("keeps small marks still", () => {
    renderWith(ACTIVE_MOTION, <PetMark size={20} reactive />);
    expect(screen.getByTestId("pet-motion").dataset.reason).toBe("compact");
    expect(screen.queryByTestId("pet-motion-clip")).toBeNull();
  });

  it("falls back to the poster when a clip fails, without retrying it", () => {
    renderWith(ACTIVE_MOTION, <PetMark size={48} state="working" />);
    fireEvent.error(screen.getByTestId("pet-motion-clip"));
    expect(screen.getByTestId("pet-motion").dataset.reason).toBe("failed");
    expect(screen.queryByTestId("pet-motion-clip")).toBeNull();
  });

  it("shows the initial, never a broken image, when the poster fails", () => {
    renderWith(ACTIVE_MOTION, <PetMark size={20} />);
    fireEvent.error(screen.getByTestId("pet-motion-poster"));
    expect(screen.queryByTestId("pet-motion-poster")).toBeNull();
    expect(screen.getByTestId("pet-motion-initial").textContent).toBe("F");
  });
});

describe("PetMotion one-shots", () => {
  it("hands over to idle at the clip's end and replays on the next visit", () => {
    const pet = motionPet();
    const { rerender } = render(<PetFigure pet={pet} state="success" size={48} />);
    const first = screen.getByTestId("pet-motion-clip");
    expect(first.getAttribute("src")).toContain("yay.mp4");
    expect((first as HTMLVideoElement).loop).toBe(false);
    fireEvent.ended(first);
    expect(screen.getByTestId("pet-motion-clip").getAttribute("src")).toContain("idle.mp4");

    rerender(<PetFigure pet={pet} state="idle" size={48} />);
    rerender(<PetFigure pet={pet} state="success" size={48} />);
    expect(screen.getByTestId("pet-motion-clip").getAttribute("src")).toContain("yay.mp4");
  });

  it("cuts a one-shot at its declared maximum even if it never ends", () => {
    vi.useFakeTimers();
    render(<PetFigure pet={motionPet()} state="success" size={48} />);
    expect(screen.getByTestId("pet-motion-clip").getAttribute("src")).toContain("yay.mp4");
    act(() => {
      vi.advanceTimersByTime(1250);
    });
    expect(screen.getByTestId("pet-motion-clip").getAttribute("src")).toContain("idle.mp4");
  });

  it("a newer state replaces a stale clip at once", () => {
    const pet = motionPet();
    const { rerender } = render(<PetFigure pet={pet} state="success" size={48} />);
    rerender(<PetFigure pet={pet} state="working" size={48} />);
    const clips = screen.getAllByTestId("pet-motion-clip");
    expect(clips).toHaveLength(1);
    expect(clips[0].getAttribute("src")).toContain("work.webm");
  });
});

describe("PetFigure", () => {
  it("draws a sprite pet from its sheet, unchanged", () => {
    render(<PetFigure pet={spritePet("gigi")} state="idle" size={96} crisp />);
    expect(screen.getByTestId("pet-sprite")).toBeTruthy();
    expect(screen.queryByTestId("pet-motion")).toBeNull();
  });

  it("treats a pet without a kind (an older backend) as a sprite", () => {
    const old = { ...spritePet("bolt"), kind: undefined };
    render(<PetFigure pet={old} state="idle" size={32} />);
    expect(screen.getByTestId("pet-sprite")).toBeTruthy();
  });
});

describe("Create from video helpers", () => {
  const framings = [
    { framing: { focal: [0.5, 0.3] as [number, number], zoom: 1 }, label: "blink.mp4" },
    { framing: { focal: [0.35, 0.3] as [number, number], zoom: 1.6 }, label: "  " },
    { framing: { focal: [0.5, 0.5] as [number, number], zoom: 1 } },
  ];

  it("names each chosen state's clip with that clip's framing and leaves the rest to borrow", () => {
    const table = buildMotionTable({ idle: 0, working: 1, talking: null }, framings);
    expect(table).toEqual({
      idle: { clip: 0, focal: [0.5, 0.3], zoom: 1, label: "blink.mp4" },
      working: { clip: 1, focal: [0.35, 0.3], zoom: 1.6 },
    });
  });

  it("sends only the clips a state uses, re-indexed", () => {
    const table = buildMotionTable({ idle: 2, success: 0 }, framings);
    const { clips, table: sent } = compactClips(["a", "b", "c"], table);
    expect(clips).toEqual(["a", "c"]);
    expect(sent.idle?.clip).toBe(1);
    expect(sent.success?.clip).toBe(0);
  });
});
