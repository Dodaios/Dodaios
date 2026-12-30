import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { AgentChatCatalog, AgentChatSession } from "@/lib/agentChatApi";
import { useEventStore } from "@/store/events";
import { ThreadOpenInApp } from "./ThreadOpenInApp";
import { useThreadChatStore } from "./threadModel";

const session = (extra: Partial<AgentChatSession> = {}) => ({ session_id: "s1", provider: "claude-api", message_count: 2, computer_id: "", ...extra }) as AgentChatSession;
const show = (row: AgentChatSession, app: string) => {
  useThreadChatStore.setState({ catalog: { providers: [{ id: "claude-api", opens_in_app: app }] } as unknown as AgentChatCatalog });
  const onDone = vi.fn();
  render(<ThreadOpenInApp session={row} disabled={false} onDone={onDone} />);
  return onDone;
};

beforeEach(() => useEventStore.setState({ toasts: [] }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("hands the thread to the agent's own app by name", async () => {
  const fetched = vi.fn(async () => new Response("{}"));
  vi.stubGlobal("fetch", fetched);
  const onDone = show(session(), "Claude");
  fireEvent.click(screen.getByText("Open in the Claude app"));
  expect(onDone).toHaveBeenCalled();
  expect(fetched).toHaveBeenCalledWith("/api/agent-chat/sessions/s1/open-in-app", { method: "POST" });
  await waitFor(() => expect(JSON.stringify(useEventStore.getState().toasts)).toContain("Opened in the desktop app"));
});

it("shows the CLI's own reason when the app does not open", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Claude Desktop is not installed." }), { status: 409 })));
  show(session(), "Claude");
  fireEvent.click(screen.getByText("Open in the Claude app"));
  await waitFor(() => expect(JSON.stringify(useEventStore.getState().toasts)).toContain("is not installed"));
});

it("is not there for an agent without a hand-over, nor for a thread on another computer", () => {
  show(session(), "");
  expect(screen.queryByRole("menuitem")).toBeNull();
  cleanup();
  show(session({ computer_id: "vps" }), "Claude");
  expect(screen.queryByRole("menuitem")).toBeNull();
});
