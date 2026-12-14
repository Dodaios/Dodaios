import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EmergencyStopButton } from "./EmergencyStopButton";
import { useAgentChatStore, useAgentSessionStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";

describe("EmergencyStopButton", () => {
  beforeEach(() => {
    useAgentChatStore.setState({
      activeSession: null,
      sessions: [],
      loadSessions: vi.fn(async () => {}),
    });
    useAgentSessionStore.setState({
      activeSession: null,
      sessions: [],
      loadSessions: vi.fn(async () => {}),
    });
    useEventStore.setState({ toasts: [] });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders nothing when no turn is running", () => {
    render(<EmergencyStopButton />);
    expect(screen.queryByTestId("emergency-stop-button")).toBeNull();
  });

  it("renders when any session is running and calls POST /api/agent-chat/stop-all on click", async () => {
    const fetchMock = vi.fn(
      async () => new Response(JSON.stringify({ stopped: 2 }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    useAgentSessionStore.setState({
      sessions: [
        {
          session_id: "s-run",
          title: "Running thread",
          provider: "claude-api",
          model: "",
          effort: "",
          cwd: "/tmp",
          permission_mode: "auto",
          vendor_session: null,
          created_ms: 1,
          updated_ms: 1,
          message_count: 1,
          preview: "",
          running: true,
        },
      ],
    });

    render(<EmergencyStopButton />);
    const button = screen.getByTestId("emergency-stop-button");
    expect(button).toBeTruthy();

    fireEvent.click(button);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith("/api/agent-chat/stop-all", {
        method: "POST",
        headers: { "x-jarvis-stop-via": "topbar" },
      });
    });

    await waitFor(() => {
      expect(useEventStore.getState().toasts.some((toast) => toast.message.includes("2"))).toBe(true);
    });
  });
});
