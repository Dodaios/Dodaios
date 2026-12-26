import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EMPTY_TIMELINE } from "@/components/agentchat/reduce";
import { PetMark, petStateForVoice } from "@/components/pets/PetMark";
import { WORK_ACT_INTERVAL_MS } from "@/components/pets/petWorking";
import { petKeys, pickActivePet } from "@/hooks/usePets";
import type { Pet, PetsState } from "@/lib/petsApi";
import { NO_PET_ID } from "@/lib/petStates";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";

function pet(id: string): Pet {
  return {
    id,
    name: id,
    description: "",
    builtin: true,
    frame_size: 48,
    animations: {
      idle: { row: 0, frames: 1, fps: 1, loop: true },
      thinking: { row: 2, frames: 1, fps: 1, loop: true },
      talking: { row: 3, frames: 1, fps: 1, loop: true },
    },
    sheet_url: `/api/pets/${id}/sheet.png`,
  };
}

function pets(active: string): PetsState {
  return { active, pets: [pet("dodaios"), pet("gigi"), pet("bolt")] };
}

/** A client already holding the pets answer, so nothing is fetched. */
function renderWith(state: PetsState, ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(petKeys.all, state);
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  useEventStore.setState({ voiceState: "idle" });
  useAgentChatStore.setState({ timeline: EMPTY_TIMELINE, activeSession: null, busy: false });
});

describe("pickActivePet", () => {
  it("always prefers the official dodaios pet even if a legacy active id is reported", () => {
    expect(pickActivePet(pets("bolt"))?.id).toBe("dodaios");
    expect(pickActivePet(pets(NO_PET_ID))?.id).toBe("dodaios");
    expect(pickActivePet(pets("gone"))?.id).toBe("dodaios");
  });

  it("falls back to active or first available when dodaios is absent", () => {
    expect(pickActivePet({ active: "bolt", pets: [pet("gigi"), pet("bolt")] })?.id).toBe("bolt");
    expect(pickActivePet({ active: "", pets: [pet("gigi")] })?.id).toBe("gigi");
  });

  it("has no pet before the answer arrives", () => {
    expect(pickActivePet(undefined)).toBeNull();
    expect(pickActivePet({ active: "bolt", pets: [] })).toBeNull();
  });
});

describe("PetMark", () => {
  it("draws the official dodaios pet at the exact size, smoothly when shrunk", () => {
    renderWith(pets("bolt"), <PetMark size={20} />);
    expect(screen.getByTestId("pet-mark").dataset.pet).toBe("dodaios");
    const sprite = screen.getByTestId("pet-sprite");
    expect(sprite.style.width).toBe("20px");
    const cell = screen.getByTestId("pet-sprite-cell");
    expect(cell.style.backgroundImage).toContain("/api/pets/dodaios/sheet.png");
    expect(cell.className).not.toContain("pixelated");
  });

  it("stays pixel-crisp at a whole-number size", () => {
    renderWith(pets("gigi"), <PetMark size={96} />);
    expect(screen.getByTestId("pet-sprite-cell").className).toContain("pixelated");
  });

  it("shows dodaios when the user chose no pet", () => {
    renderWith(pets(NO_PET_ID), <PetMark size={32} />);
    expect(screen.getByTestId("pet-mark").dataset.pet).toBe("dodaios");
  });

  it("plays the given state, or follows the voice when reactive", () => {
    renderWith(pets("gigi"), <><PetMark size={32} state="thinking" /><PetMark size={32} reactive /></>);
    const [fixed, reactive] = screen.getAllByTestId("pet-sprite");
    expect(fixed.dataset.state).toBe("thinking");
    expect(reactive.dataset.state).toBe("idle");
  });

  it("keeps an empty box of the final size outside a query client", () => {
    render(<PetMark size={40} />);
    const box = screen.getByTestId("pet-mark");
    expect(box.style.width).toBe("40px");
    expect(screen.queryByTestId("pet-sprite")).toBeNull();
  });

  it("switches reactive marks to working animations while Dodaios chat is busy and flashes success when done", () => {
    vi.useFakeTimers();
    const withWork: Pet = {
      ...pet("dodaios"),
      animations: {
        ...pet("dodaios").animations,
        working: { row: 7, frames: 8, fps: 10, loop: true },
        searching: { row: 8, frames: 8, fps: 9, loop: true },
        success: { row: 4, frames: 8, fps: 10, loop: false },
      },
      acts_sheet_url: "/api/pets/dodaios/acts.png",
      acts: {
        work_turbo: { row: 5, frames: 4, fps: 10, loop: false },
        work_build: { row: 6, frames: 4, fps: 10, loop: false },
      },
    };
    const state: PetsState = { active: "dodaios", pets: [withWork] };
    useAgentChatStore.setState({
      timeline: {
        ...EMPTY_TIMELINE,
        items: [
          {
            type: "turn",
            id: "turn-1",
            provider: "google",
            model: "gemini",
            effort: "high",
            runner: "api",
            status: "running",
            startedMs: 1000,
            durationMs: null,
            usage: null,
            liveUsage: null,
            costUsd: null,
            error: null,
            blocks: [
              {
                kind: "tool",
                callId: "c1",
                name: "edit_file",
                input: { path: "app.tsx" },
                output: null,
                isError: false,
                durationMs: null,
                approval: null,
                startedMs: 1000,
              },
            ],
          },
        ],
      },
      activeSession: null,
      busy: false,
    });

    renderWith(state, <PetMark size={48} reactive />);
    const sprite = screen.getByTestId("pet-sprite");
    expect(sprite.dataset.state).toBe("working");

    // Periodic working flourish triggers during sustained work.
    act(() => vi.advanceTimersByTime(WORK_ACT_INTERVAL_MS));
    expect(screen.getByTestId("pet-sprite").dataset.act).toBe("work_build");

    // Completing the turn triggers a brief success hop, then returns smoothly to idle.
    act(() => {
      useAgentChatStore.setState({
        timeline: {
          ...EMPTY_TIMELINE,
          items: [
            {
              type: "turn",
              id: "turn-1",
              provider: "google",
              model: "gemini",
              effort: "high",
              runner: "api",
              status: "done",
              startedMs: 1000,
              durationMs: 4000,
              usage: null,
              liveUsage: null,
              costUsd: null,
              error: null,
              blocks: [],
            },
          ],
        },
      });
    });
    expect(screen.getByTestId("pet-sprite").dataset.state).toBe("success");
    expect(screen.getByTestId("pet-sprite").dataset.act).toBeUndefined();

    act(() => vi.advanceTimersByTime(1600));
    expect(screen.getByTestId("pet-sprite").dataset.state).toBe("idle");
  });
});

describe("petStateForVoice", () => {
  it("maps the voice to the pet's rows", () => {
    expect(petStateForVoice("listening")).toBe("listening");
    expect(petStateForVoice("thinking")).toBe("working");
    expect(petStateForVoice("connecting")).toBe("working");
    expect(petStateForVoice("speaking")).toBe("talking");
    expect(petStateForVoice("error")).toBe("error");
    expect(petStateForVoice("idle")).toBe("idle");
  });
});
