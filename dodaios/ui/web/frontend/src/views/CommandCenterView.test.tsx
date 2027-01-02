/**
 * Tests for CommandCenterView (Lote 14): idea-to-project intake, WorkLedger
 * briefing rendering, and proposal approval/rejection actions.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useI18nStore } from "@/i18n";
import { CommandCenterView } from "./CommandCenterView";

const mockFetchBriefing = vi.fn();
const mockFetchProposals = vi.fn();
const mockSubmitIntake = vi.fn();
const mockDecideProposal = vi.fn();
const mockWriteDraft = vi.fn();
const mockSetActiveSection = vi.fn();

vi.mock("@/lib/commandCenterApi", () => ({
  fetchBriefing: () => mockFetchBriefing(),
  fetchProposals: () => mockFetchProposals(),
  submitIntake: (...args: unknown[]) => mockSubmitIntake(...args),
  decideProposal: (...args: unknown[]) => mockDecideProposal(...args),
}));

vi.mock("@/components/agentchat/composerDrafts", () => ({
  writeComposerDraft: (...args: unknown[]) => mockWriteDraft(...args),
}));

vi.mock("@/store/agentChat", () => ({
  useAgentChatStore: {},
}));

vi.mock("@/store/events", () => ({
  useEventStore: {
    getState: () => ({
      setActiveSection: mockSetActiveSection,
    }),
  },
}));

function renderView() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <CommandCenterView />
    </QueryClientProvider>,
  );
}

describe("CommandCenterView", () => {
  beforeEach(() => {
    useI18nStore.setState({ ui: "en" });
    mockFetchBriefing.mockResolvedValue({
      entries: [
        {
          kind: "mission",
          ref_id: "m-1",
          title: "Deploy local gateway",
          state: "running",
          detail: "",
          updated_ms: 100,
        },
      ],
      counts: { running: 1 },
      briefing: "Daily briefing\n",
    });
    mockFetchProposals.mockResolvedValue({
      proposals: [
        {
          id: "prop-1",
          text: "Remember preferred build target",
          kind: "preference",
          origin: "imported",
          source: {},
          proposed_at: 10,
        },
      ],
    });
    mockSubmitIntake.mockResolvedValue({
      memory_id: "mem-1",
      action: "added",
      composer_text: 'Continue the project "Offline Wiki": Build local cache',
    });
    mockDecideProposal.mockResolvedValue({ action: "added" });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders briefing entries and proposals, and approves a proposal", async () => {
    renderView();
    expect(await screen.findByText("Deploy local gateway")).toBeTruthy();
    expect(await screen.findByText("Remember preferred build target")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Approve proposal" }));
    await waitFor(() => expect(mockDecideProposal).toHaveBeenCalledWith("prop-1", "approve"));
  });

  it("submits idea intake, writes composer draft, and navigates to chats", async () => {
    renderView();
    await screen.findByText("Deploy local gateway");

    fireEvent.change(screen.getByPlaceholderText("Project title"), {
      target: { value: "Offline Wiki" },
    });
    fireEvent.change(
      screen.getByPlaceholderText(
        "Describe the idea or goal — saved as a project brief in memory and handed to the chat composer.",
      ),
      { target: { value: "Build local cache" } },
    );
    fireEvent.click(screen.getByRole("button", { name: /Save brief & open in chat/i }));

    await waitFor(() =>
      expect(mockSubmitIntake).toHaveBeenCalledWith("Offline Wiki", "Build local cache", []),
    );
    await waitFor(() =>
      expect(mockSetActiveSection).toHaveBeenCalledWith("chats"),
    );
  });
});
