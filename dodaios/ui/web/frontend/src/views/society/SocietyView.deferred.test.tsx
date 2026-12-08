import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

let SocietyView: typeof import("./SocietyView").SocietyView;

const quick = { create: vi.fn(async () => ({ agentId: "lead" })) };
beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key, useLocaleChunk: () => true }));
  vi.doMock("@/components/society/chat/useModelMenuData", () => ({ useModelMenuData: () => undefined }));
  vi.doMock("@/lib/societyChatGroups", async (importOriginal) => ({ ...(await importOriginal<typeof import("@/lib/societyChatGroups")>()), useSocietyChatGroups: () => ({ data: [], isSuccess: true, isError: false, failureCount: 0 }) }));
  vi.doMock("@/components/society/chat/ChatGroupPanel", () => ({ ChatGroupPanel: () => null }));
  vi.doMock("@/components/society/chat/AgentChatPanel", () => ({ useSocietyChatStore: { getState: () => ({ disconnect: () => undefined }) } }));
  vi.doMock("@/components/society/data", () => ({ useQuickCreateAgent: () => quick.create,
    useSocietyRoster: () => ({ data: { sample: false,
    agents: [{ agentId: "lead", name: "Lead", tier: "lead", state: "idle" }] }, isLoading: false }) }));
  vi.doMock("@/components/society/roster/RosterRail", () => ({ RosterRail: () => null }));
  vi.doMock("@/components/society/roster/useRosterActivity", () => ({ useRosterActivity: () => new Map() }));
  vi.doMock("@/components/society/card/AgentCardOverlay", () => ({ AgentCardOverlay: ({ onCreate }: { onCreate: () => void }) => (
    <><input aria-label="Existing chat draft" /><button onClick={onCreate}>Create agent</button></>
  ) }));
  ({ SocietyView } = await import("./SocietyView"));
}, 30_000);
afterEach(cleanup);
afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.doUnmock("@/components/society/chat/useModelMenuData");
  vi.doUnmock("@/lib/societyChatGroups");
  vi.doUnmock("@/components/society/chat/ChatGroupPanel");
  vi.doUnmock("@/components/society/chat/AgentChatPanel");
  vi.doUnmock("@/components/society/data");
  vi.doUnmock("@/components/society/roster/RosterRail");
  vi.doUnmock("@/components/society/roster/useRosterActivity");
  vi.doUnmock("@/components/society/card/AgentCardOverlay");
  vi.resetModules();
});

it("creates agents without a dialog and keeps the open draft", async () => {
  const client = new QueryClient();
  render(<QueryClientProvider client={client}><SocietyView /></QueryClientProvider>);
  const draft = screen.getByLabelText("Existing chat draft");
  fireEvent.change(draft, { target: { value: "Keep this draft" } });

  fireEvent.click(screen.getByRole("button", { name: "Create agent" }));
  await waitFor(() => expect(quick.create).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByLabelText("Existing chat draft")).toBe(draft);
  expect((draft as HTMLInputElement).value).toBe("Keep this draft");

  // The Verse has no entry on this page any more.
  expect(screen.queryByTestId("society-world-surface")).toBeNull();
  client.clear();
});
