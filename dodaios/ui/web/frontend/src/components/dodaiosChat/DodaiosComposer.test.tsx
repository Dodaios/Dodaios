import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EMPTY_TIMELINE, type Timeline } from "@/components/agentchat/reduce";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { DodaiosComposer } from "./DodaiosComposer";

const RUNNING_TIMELINE: Timeline = {
  ...EMPTY_TIMELINE,
  items: [
    {
      type: "turn",
      id: "turn-live",
      provider: "google",
      model: "gemini-4-neon",
      effort: "medium",
      runner: "api",
      status: "running",
      startedMs: 1_000,
      durationMs: null,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [
        {
          kind: "tool",
          callId: "c-live",
          name: "search_files",
          input: {},
          output: null,
          isError: false,
          durationMs: null,
          approval: null,
          startedMs: 1_100,
        },
      ],
    },
  ],
};

const originalSend = useAgentChatStore.getState().send;
const originalLoadCatalog = useAgentChatStore.getState().loadCatalog;

function renderComposer() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <DodaiosComposer />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useEventStore.setState({ connected: true });
  useAgentChatStore.setState({
    activeSessionId: "s-dodaios",
    surface: "jarvis",
    catalog: {
      providers: [],
      default_provider: "google",
      default_model: "gemini-4-neon",
      default_effort: "medium",
      default_permission_mode: "ask",
    } as never,
    catalogStale: false,
    catalogError: null,
    connections: [],
    liveModels: {},
    timeline: EMPTY_TIMELINE,
    busy: false,
    lastError: null,
    locks: undefined,
    loadCatalog: vi.fn().mockResolvedValue(undefined),
    send: vi.fn().mockResolvedValue("sent"),
  });
});

afterEach(() => {
  cleanup();
  useAgentChatStore.setState({
    timeline: EMPTY_TIMELINE,
    busy: false,
    lastError: null,
    send: originalSend,
    loadCatalog: originalLoadCatalog,
  });
});

describe("DodaiosComposer", () => {
  it("keeps the bottom-right button as a disabled Send button while a turn is running and the input is empty", () => {
    useAgentChatStore.setState({
      timeline: RUNNING_TIMELINE,
      busy: true,
    });

    renderComposer();

    expect(screen.queryByTestId("dodaios-composer-stop")).toBeNull();
    const sendBtn = screen.getByTestId("dodaios-composer-send") as HTMLButtonElement;
    expect(sendBtn.disabled).toBe(true);
    expect(sendBtn.className).toContain("bg-secondary");
    expect(sendBtn.querySelector("svg")?.classList.contains("lucide-arrow-up")).toBe(true);
  });

  it("enables the Send button and sends a new message while a turn is already running", () => {
    const sendSpy = vi.fn().mockResolvedValue("sent");
    useAgentChatStore.setState({
      timeline: RUNNING_TIMELINE,
      busy: true,
      send: sendSpy,
    });

    renderComposer();

    const input = screen.getByTestId("dodaios-composer-input");
    fireEvent.change(input, { target: { value: "Follow-up while busy" } });

    expect(screen.queryByTestId("dodaios-composer-stop")).toBeNull();
    const sendBtn = screen.getByTestId("dodaios-composer-send") as HTMLButtonElement;
    expect(sendBtn.disabled).toBe(false);
    expect(sendBtn.className).toContain("bg-foreground");

    fireEvent.click(sendBtn);
    expect(sendSpy).toHaveBeenCalledWith("Follow-up while busy", []);
  });

  it("disables the Send button when disconnected even if text is entered", () => {
    useEventStore.setState({ connected: false });

    renderComposer();

    const input = screen.getByTestId("dodaios-composer-input");
    fireEvent.change(input, { target: { value: "Offline draft" } });

    const sendBtn = screen.getByTestId("dodaios-composer-send") as HTMLButtonElement;
    expect(sendBtn.disabled).toBe(true);
    expect(sendBtn.className).toContain("bg-secondary");
  });
});
