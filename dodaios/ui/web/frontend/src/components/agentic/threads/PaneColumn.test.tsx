import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { WorkspacePaneRow } from "@/lib/agenticIdeApi";
import { useIdeChatStore } from "@/store/ideChat";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { usePaneRecapsStore } from "@/store/paneRecaps";
import { usePaneReviewsStore } from "@/store/paneReviews";
import { useThreadTerminalsStore } from "@/store/threadTerminals";
import { resetWorkspacePanesPoll, useWorkspacePanesStore } from "@/store/workspacePanes";
import { PaneColumn } from "./PaneColumn";

// The live terminal is tested on its own; here only what it is told matters.
vi.mock("../AgenticTerminal", () => ({
  AgenticTerminal: (props: Record<string, unknown>) => (
    <div data-testid="terminal" data-name={String(props.name)} data-workspace={String(props.workspaceId)}
      data-lead={String(props.sizeLead)} data-header={String(props.headerMode)} data-active={String(props.active)}
      data-restart={String(props.restartToken)}>
      <button type="button" onClick={props.onRestart as () => void}>restart</button>
    </div>
  ),
}));

const row = (overrides: Partial<WorkspacePaneRow> = {}): WorkspacePaneRow => ({
  workspace_id: "w1", workspace_name: "GitHub", folder: "/code/app", workspace_active: false,
  key: "T2", history_id: "h2", name: "T2", agent: "claude", display_name: "Claude Code", accepts_prompts: true,
  status: "live", exit_code: null, activity: "waiting", activity_since: 10, worked: true, started_at: 1,
  last_output_at: 2, last_prompt: "", last_prompt_at: null, recap: "Reasoning traces", has_resume: false,
  readable: true, account: null, account_label: null, archived: false, ...overrides,
});

const PANE = { historyId: "h2", workspaceId: "w1", name: "T2" };
const panes = (...rows: WorkspacePaneRow[]) => act(() => useWorkspacePanesStore.setState({ panes: rows }));

beforeEach(() => {
  localStorage.clear();
  resetWorkspacePanesPoll();
  usePaneReviewsStore.setState({ reviewed: {} });
  usePaneRecapsStore.setState({ workspaceId: null, byName: {}, load: async () => {} });
  useWorkspacePanesStore.setState({ panes: [row()], activeId: "w9", loaded: true, load: async () => {} });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "p1", sessionId: "s1" }, pane: PANE });
  useIdeChatStore.setState({ paneRequest: null, threadWorkspace: null });
});
afterEach(cleanup);

describe("PaneColumn", () => {
  it("shows the live agent under a title bar and leads its size", () => {
    render(<PaneColumn pane={PANE} onScreen />);
    expect(screen.getByTestId("thread-pane-title").textContent).toBe("Reasoning traces");
    expect(screen.getByTestId("thread-pane").textContent).toContain("GitHub · T2");
    expect(screen.getByTestId("terminal").dataset).toMatchObject({
      name: "T2", workspace: "w1", lead: "true", header: "none", active: "true",
    });
    // The pane's workspace is not at the front, and it stays that way.
    expect(useIdeChatStore.getState().paneRequest).toBeNull();
  });

  it("puts the side panel and the terminal drawer on the agent's folder", () => {
    render(<PaneColumn pane={PANE} onScreen />);
    expect(useIdeChatStore.getState().threadWorkspace).toEqual({ id: "w1", name: "GitHub", path: "/code/app" });
    expect(useThreadTerminalsStore.getState().folder).toBe("/code/app");
  });

  it("follows the pane through a rename and a move to another workspace", () => {
    render(<PaneColumn pane={PANE} onScreen />);
    panes(row({ name: "Traces", workspace_id: "w2", workspace_name: "Docs" }));
    expect(screen.getByTestId("terminal").dataset).toMatchObject({ name: "Traces", workspace: "w2" });
  });

  it("counts what the agent finishes while it is on screen as looked at", () => {
    const reviewed = () => usePaneReviewsStore.getState().reviewed.h2;
    const { rerender } = render(<PaneColumn pane={PANE} onScreen={false} />);
    expect(reviewed()).toBeUndefined();
    rerender(<PaneColumn pane={PANE} onScreen />);
    expect(reviewed()).toBeGreaterThan(0);
    act(() => usePaneReviewsStore.setState({ reviewed: {} }));
    panes(row({ activity_since: 20 }));
    expect(reviewed()).toBeGreaterThan(0);
  });

  it("goes back to the thread on close, and to the grid only when asked", () => {
    render(<PaneColumn pane={PANE} onScreen />);
    fireEvent.click(screen.getByTestId("thread-pane-close"));
    expect(useIdeThreadsStore.getState()).toMatchObject({
      pane: null, layout: "threads", selection: { projectId: "p1", sessionId: "s1" },
    });
    act(() => useIdeThreadsStore.getState().openPane(PANE));
    fireEvent.click(screen.getByTestId("thread-pane-grid"));
    expect(useIdeThreadsStore.getState()).toMatchObject({ pane: null, layout: "grid" });
    expect(useIdeChatStore.getState().paneRequest).toMatchObject({ workspaceId: "w1", pane: "T2" });
  });

  it("restarts an agent that ended, and says when its terminal was closed", () => {
    render(<PaneColumn pane={PANE} onScreen />);
    fireEvent.click(screen.getByText("restart"));
    expect(screen.getByTestId("terminal").dataset.restart).toBe("1");
    panes();
    expect(screen.queryByTestId("terminal")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("This terminal agent was closed.");
    expect(screen.getByTestId("thread-pane-close")).toBeTruthy();
  });

  it("goes back to the thread without ending its call", () => {
    const fetched = vi.fn();
    vi.stubGlobal("fetch", fetched);
    panes(row({ thread_id: "s1" }));
    render(<PaneColumn pane={PANE} onScreen />);
    fireEvent.click(screen.getByTestId("thread-pane-back"));
    expect(useIdeThreadsStore.getState().pane).toBeNull();
    expect(fetched).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("ends a thread's voice terminal when it is closed, so the thread takes messages again", async () => {
    const fetched = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({ closed: true })));
    vi.stubGlobal("fetch", fetched);
    panes(row({ thread_id: "s1", cli_voice: { mode: "conversation", can_stop: true, min_version: "" } }));
    render(<PaneColumn pane={PANE} onScreen />);
    fireEvent.click(screen.getByTestId("thread-pane-voice"));
    const load = vi.fn(async () => {});
    act(() => useWorkspacePanesStore.setState({ load }));
    expect(fetched).toHaveBeenLastCalledWith("/api/agentic-ide/terminals/T2/cli-voice?workspace=w1", { method: "POST" });
    fireEvent.click(screen.getByTestId("thread-pane-close"));
    expect(fetched).toHaveBeenLastCalledWith("/api/agent-chat/sessions/s1/cli-voice", { method: "DELETE" });
    expect(useIdeThreadsStore.getState().pane).toBeNull();
    // Not up to a poll later: the thread's button says whether voice is on.
    await waitFor(() => expect(load).toHaveBeenCalledTimes(1));
    vi.unstubAllGlobals();
  });
});
