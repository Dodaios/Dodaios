import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EMPTY_TIMELINE, type TimelineItem, type TurnBlock, type TurnItem } from "@/components/agentchat/reduce";
import { DodaiosWorkingStatus } from "@/components/dodaiosChat/DodaiosWorkingStatus";
import { usePanelNow } from "@/components/home/PanelStatus";
import { PetMark } from "@/components/pets/PetMark";
import { petStateForTurn } from "@/components/pets/dodaiosPetState";
import { petKeys } from "@/hooks/usePets";
import type { Pet, PetsState } from "@/lib/petsApi";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";

const DODAIOS_PET: Pet = {
  id: "dodaios",
  name: "Dodaios",
  description: "",
  builtin: true,
  frame_size: 48,
  animations: {
    idle: { row: 0, frames: 8, fps: 6, loop: true },
    listening: { row: 1, frames: 6, fps: 8, loop: true },
    thinking: { row: 2, frames: 8, fps: 8, loop: true },
    talking: { row: 3, frames: 4, fps: 10, loop: true },
    success: { row: 4, frames: 8, fps: 10, loop: false },
    error: { row: 5, frames: 6, fps: 9, loop: false },
    sleeping: { row: 6, frames: 6, fps: 3, loop: true },
    working: { row: 7, frames: 8, fps: 8, loop: true },
    searching: { row: 8, frames: 8, fps: 8, loop: true },
    held: { row: 9, frames: 6, fps: 10, loop: true },
  },
  sheet_url: "/api/pets/dodaios/sheet.png",
};

const PETS_STATE: PetsState = { active: "dodaios", pets: [DODAIOS_PET] };

function makeTurn(
  status: TurnItem["status"],
  blocks: TurnBlock[] = [],
  extra: Partial<TurnItem> = {},
): TurnItem {
  return {
    type: "turn",
    id: "turn-sync",
    provider: "antigravity",
    model: "gemini-4-neon",
    effort: "medium",
    runner: "agy-cli",
    status,
    blocks,
    startedMs: 1_000,
    durationMs: null,
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
    ...extra,
  };
}

/** Minimal harness rendering both Pet placements side-by-side against the same store. */
function BothPetPlacements({ turn, showBottom = true }: { turn?: TurnItem; showBottom?: boolean }) {
  const now = usePanelNow("lead", false);
  return (
    <div>
      <div data-testid="side-panel-pet-host">
        <PetMark size={48} state={now.pet} />
      </div>
      {showBottom && (
        <div data-testid="bottom-status-pet-host">
          <DodaiosWorkingStatus blocks={turn?.blocks} turn={turn} />
        </div>
      )}
    </div>
  );
}

function renderBoth(items: TimelineItem[], turn?: TurnItem, showBottom = true) {
  useAgentChatStore.setState({
    activeSessionId: "lead",
    timeline: { ...EMPTY_TIMELINE, items },
    sessions: [],
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(petKeys.all, PETS_STATE);
  return render(
    <QueryClientProvider client={client}>
      <BothPetPlacements turn={turn} showBottom={showBottom} />
    </QueryClientProvider>,
  );
}

function petSpriteState(hostTestId: string): string | null {
  return (
    screen
      .getByTestId(hostTestId)
      .querySelector('[data-testid="pet-sprite"]')
      ?.getAttribute("data-state") ?? null
  );
}

function petSpriteTransform(hostTestId: string): string {
  const cell = screen
    .getByTestId(hostTestId)
    .querySelector<HTMLElement>('[data-testid="pet-sprite-cell"]');
  return cell?.style.transform ?? "";
}

beforeEach(() => {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: vi.fn(() => ({
      matches: false,
      media: "",
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
  useEventStore.setState({ connected: true, wsWarming: false, voiceState: "idle" });
  useAgentChatStore.setState({ activeSessionId: "lead", timeline: EMPTY_TIMELINE, sessions: [] });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Dodaios Pet synchronization between bottom working status and side-panel header", () => {
  it("renders identical 'working' state when Dodaios is waiting for background agents", () => {
    const waitingTurn = makeTurn(
      "running",
      [
        {
          kind: "text",
          id: "t-1",
          text: "Spawned the agent.",
        },
        {
          kind: "reasoning",
          id: "r-1",
          text: "Waiting for agents (1): Dodaios Pet Working Animations",
          durationMs: null,
          live: true,
          startedMs: 1_100,
        },
      ],
      { waitingOn: ["Dodaios Pet Working Animations"] },
    );

    renderBoth([waitingTurn], waitingTurn);

    expect(petSpriteState("side-panel-pet-host")).toBe("working");
    expect(petSpriteState("bottom-status-pet-host")).toBe("working");
  });

  it("synchronizes active states and leaves the idle pet only in the side panel", () => {
    const cases: Array<{ label: string; turn: TurnItem; expected: string }> = [
      {
        label: "thinking",
        turn: makeTurn("running", []),
        expected: "thinking",
      },
      {
        label: "searching",
        turn: makeTurn("running", [
          {
            kind: "tool",
            callId: "c-search",
            name: "search_workspace",
            input: { query: "PetMark" },
            output: null,
            isError: false,
            durationMs: null,
            approval: null,
            startedMs: 1_100,
          },
        ]),
        expected: "searching",
      },
      {
        label: "working",
        turn: makeTurn("running", [
          {
            kind: "tool",
            callId: "c-run",
            name: "run_command",
            input: { command: "npm test" },
            output: null,
            isError: false,
            durationMs: null,
            approval: null,
            startedMs: 1_100,
          },
        ]),
        expected: "working",
      },
      {
        label: "talking",
        turn: makeTurn("running", [
          {
            kind: "text",
            id: "x-stream",
            text: "Putting the answer together",
          },
        ]),
        expected: "talking",
      },
      {
        label: "idle",
        turn: makeTurn("done", [
          {
            kind: "text",
            id: "x-done",
            text: "Done.",
          },
        ]),
        expected: "idle",
      },
    ];

    for (const testCase of cases) {
      renderBoth([testCase.turn], testCase.turn);
      expect(petStateForTurn(testCase.turn), testCase.label).toBe(testCase.expected);
      expect(petSpriteState("side-panel-pet-host"), `${testCase.label} side-panel`).toBe(
        testCase.expected,
      );
      expect(petSpriteState("bottom-status-pet-host"), `${testCase.label} bottom-status`).toBe(
        testCase.turn.status === "running" ? testCase.expected : null,
      );
      cleanup();
    }
  });

  it("keeps both Pet sprites on the exact same animation frame even when the bottom status mounts later", () => {
    vi.useFakeTimers();
    const workingTurn = makeTurn(
      "running",
      [
        {
          kind: "reasoning",
          id: "r-bg",
          text: "Waiting for agents (2): Sync pets",
          durationMs: null,
          live: true,
          startedMs: 1_000,
        },
      ],
      { waitingOn: ["Sync pets", "Other agent"] },
    );

    const { rerender } = renderBoth([workingTurn], workingTurn, false);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(petKeys.all, PETS_STATE);

    // Advance 3 frames at 8 fps (375ms) while only the side-panel pet is mounted.
    act(() => vi.advanceTimersByTime(375));

    // Mount the bottom working-status pet while the side-panel pet is already animating.
    rerender(
      <QueryClientProvider client={client}>
        <BothPetPlacements turn={workingTurn} showBottom />
      </QueryClientProvider>,
    );

    const extractFrameX = (transform: string) => /translate3d\(([^,]+),/.exec(transform)?.[1];
    expect(extractFrameX(petSpriteTransform("side-panel-pet-host"))).toBe("-144px");
    expect(extractFrameX(petSpriteTransform("bottom-status-pet-host"))).toBe("-144px");

    // Advance one more frame (125ms) and verify both step to frame 4 together.
    act(() => vi.advanceTimersByTime(125));
    expect(extractFrameX(petSpriteTransform("side-panel-pet-host"))).toBe("-192px");
    expect(extractFrameX(petSpriteTransform("bottom-status-pet-host"))).toBe("-192px");
  });
});
