import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ThreadTurn } from "@/components/agentic/threads/ThreadTimeline";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { createAgentChatStore } from "@/store/agentChat";
import { AgentChatStoreProvider } from "./AgentChatStoreContext";
import { EMPTY_TIMELINE, reduceEvents, type TurnItem } from "./reduce";

let seq = 0;
function ev(kind: string, payload: Record<string, unknown>): AgentChatEvent {
  return { seq: ++seq, ts_ms: 1000, kind, payload } as AgentChatEvent;
}

afterEach(() => {
  cleanup();
  seq = 0;
  vi.restoreAllMocks();
});

describe("ConnectCard multi-account & alternative flows", () => {
  it("shows Choose account, Alternative, and Cancel controls and connects via a verified approved account", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/accounts") {
        return new Response(
          JSON.stringify({
            accounts: [
              {
                id: "demovedu1345-gmail-com",
                email: "demovedu1345@gmail.com",
                display_name: "Demo",
                selected: true,
                agent_account_ids: {},
                selected_services: ["gmail"],
                custom_services: [],
                services: {
                  gmail: {
                    service_id: "gmail",
                    label: "Gmail",
                    status_label: "Verified",
                    connection_method: "oauth_pkce_loopback",
                    status: "verified",
                    expected_email: "demovedu1345@gmail.com",
                    identity_mismatch: false,
                    supported: true,
                  },
                },
              },
            ],
            summary: {},
            approved_emails: ["demovedu1345@gmail.com"],
            service_catalog: [],
            statuses: [],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ ok: true, request_id: "r1", status: "saved" }), { status: 200 });
    });

    const events = [
      ev("turn_started", { turn_id: "t1" }),
      ev("tool_call", { turn_id: "t1", call_id: "c1", name: "gmail", input: { query: "is:unread" } }),
      ev("credential_required", {
        turn_id: "t1",
        request_id: "r1",
        asker: "Dodaios",
        kind: "plugin",
        env: "gmail",
        label: "Gmail",
        description: "To read unread emails.",
        replace: false,
        task_context: {
          tool_name: "gmail",
          progress: "Paused before gmail; waiting for Gmail connection.",
          alternative_hint: "Choose another approved account.",
        },
      }),
    ];

    const store = createAgentChatStore("jarvis");
    store.setState({ activeSessionId: "sess-1" });
    render(
      <AgentChatStoreProvider store={store}>
        <ThreadTurn turn={reduceEvents(EMPTY_TIMELINE, events).items[0] as TurnItem} prompts="inline" />
      </AgentChatStoreProvider>,
    );

    expect(screen.getByTestId("connect-card-connect")).toBeDefined();
    expect(screen.getByTestId("connect-card-choose-account")).toBeDefined();
    expect(screen.getByTestId("connect-card-alternative")).toBeDefined();
    expect(screen.getByTestId("connect-card-cancel")).toBeDefined();
    expect(screen.getByTestId("connect-card-tool-name").textContent).toBe("gmail");
    expect(screen.getByTestId("connect-card").textContent).toContain("Paused before gmail; waiting for Gmail connection.");

    fireEvent.click(screen.getByTestId("connect-card-choose-account"));
    const acctBtn = await screen.findByRole("button", { name: /demovedu1345@gmail\.com/ });
    fireEvent.click(acctBtn);

    await waitFor(() =>
      expect(screen.getByTestId("connect-card").getAttribute("data-state")).toBe("success"),
    );
    const submitCall = fetchMock.mock.calls.find(([u]) => String(u).includes("/credentials/r1"));
    expect(submitCall).toBeDefined();
    expect(JSON.parse(String((submitCall![1] as RequestInit).body)).value).toContain(
      "demovedu1345@gmail.com",
    );
  });

  it("displays account_email task context and uses the pre-selected approved account when clicking Connect directly", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/accounts") {
        return new Response(
          JSON.stringify({
            accounts: [
              {
                id: "demovedu1345-gmail-com",
                email: "demovedu1345@gmail.com",
                display_name: "Demo",
                selected: true,
                agent_account_ids: {},
                selected_services: ["gmail"],
                custom_services: [],
                services: {
                  gmail: {
                    service_id: "gmail",
                    label: "Gmail",
                    status_label: "Not connected",
                    connection_method: "oauth_pkce_loopback",
                    status: "not_connected",
                    expected_email: "demovedu1345@gmail.com",
                    identity_mismatch: false,
                    supported: true,
                  },
                },
              },
            ],
            summary: {},
            approved_emails: ["demovedu1345@gmail.com"],
            service_catalog: [],
            statuses: [],
          }),
          { status: 200 },
        );
      }
      if (url.includes("/api/accounts/demovedu1345-gmail-com/services/gmail/connect/start")) {
        return new Response(
          JSON.stringify({
            ok: true,
            kind: "device_code",
            user_code: "DEV-9988",
            open_url: "https://example.com/device",
            state: {
              service_id: "gmail",
              label: "Gmail",
              status_label: "Verified",
              connection_method: "oauth_pkce_loopback",
              status: "verified",
              expected_email: "demovedu1345@gmail.com",
              identity_mismatch: false,
              supported: true,
            },
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ ok: true, request_id: "r2", status: "saved" }), { status: 200 });
    });

    const events = [
      ev("turn_started", { turn_id: "t1" }),
      ev("tool_call", { turn_id: "t1", call_id: "c1", name: "gmail", input: {} }),
      ev("credential_required", {
        turn_id: "t1",
        request_id: "r2",
        asker: "Dodaios",
        kind: "plugin",
        env: "gmail",
        label: "Gmail",
        description: "To read unread emails.",
        replace: false,
        account_email: "demovedu1345@gmail.com",
        task_context: {
          tool_name: "gmail",
          account_email: "demovedu1345@gmail.com",
          progress: "Paused before gmail; waiting for Gmail connection.",
        },
      }),
    ];

    const store = createAgentChatStore("jarvis");
    store.setState({ activeSessionId: "sess-1" });
    render(
      <AgentChatStoreProvider store={store}>
        <ThreadTurn turn={reduceEvents(EMPTY_TIMELINE, events).items[0] as TurnItem} prompts="inline" />
      </AgentChatStoreProvider>,
    );

    expect(screen.getByTestId("connect-card-tool-name").textContent).toBe("gmail");
    expect(screen.getByTestId("connect-card-account-email").textContent).toContain("demovedu1345@gmail.com");
    fireEvent.click(screen.getByTestId("connect-card-connect"));

    await waitFor(() =>
      expect(screen.getByTestId("connect-card").getAttribute("data-state")).toBe("success"),
    );
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/api/accounts/demovedu1345-gmail-com/services/gmail/connect/start"))).toBe(true);
  });
});
