import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { robustCopy } from "@/lib/clipboard";
import { TurnActivities } from "./TurnActivities";
import { EMPTY_TIMELINE, reduceEvents } from "./reduce";
import { LiveActivities } from "./LiveActivities";
import type { LiveActivity } from "./liveActivityModel";

vi.mock("@/lib/clipboard", () => ({ robustCopy: vi.fn() }));

const task = (id: string, extra?: Partial<LiveActivity>): LiveActivity => ({
  id, kind: "shell", text: id, sinceMs: 1000, status: "running", ...extra,
});
const click = (name: RegExp) => fireEvent.click(screen.getByRole("button", { name }));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("LiveActivities", () => {
  it("counts active work by kind, retaining open details after a task fails", () => {
    const rows = [task("Build"), task("Unit tests"), task("Smoke tests"), task("Watch", { kind: "monitor", status: "waiting" })];
    const { rerender } = render(<LiveActivities activities={[]} />);
    expect(screen.queryByTestId("live-activities")).toBeNull();
    rerender(<LiveActivities activities={rows} />);
    expect(screen.queryByText("Build")).toBeNull();
    click(/3 shells.*1 monitor/);
    expect(within(screen.getByRole("list", { name: "3 shells" })).getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByText("Waiting")).toBeTruthy();
    click(/Build/);
    rerender(<LiveActivities activities={[task("Build", { status: "failed", exitCode: 2, endedMs: 16000, output: "Compilation error" }), ...rows.slice(1)]} />);
    expect(screen.getByRole("button", { name: /2 shells.*1 monitor/ }).textContent).toBe("2 shells1 monitor");
    const history = within(screen.getByRole("list", { name: "History" }));
    expect(history.getByText("Compilation error")).toBeTruthy();
    expect(history.getByText("15s")).toBeTruthy();
    expect(history.getByText("2")).toBeTruthy();
  });

  it("never counts finished or failed work, and hides once nothing else is left", () => {
    const ended = [task("Lint", { status: "failed" }), task("Unit tests", { status: "finished" })];
    const { rerender } = render(<LiveActivities activities={ended} />);
    expect(screen.queryByTestId("live-activities")).toBeNull();
    rerender(<LiveActivities activities={[task("Build"), ...ended]} />);
    expect(screen.getByTestId("live-activities").textContent).toBe("1 shell");
    rerender(<LiveActivities activities={[task("Build", { status: "timeout" }), ...ended]} />);
    expect(screen.getByTestId("live-activities").textContent).toBe("1 Timed out");
  });

  it("keeps an open panel readable after its last activity ends, until it is closed", () => {
    const { rerender } = render(<LiveActivities activities={[task("Build")]} />);
    click(/1 shell/);
    click(/Build/);
    rerender(<LiveActivities activities={[task("Build", { status: "finished", output: "All good" })]} />);
    expect(screen.getByText("All good")).toBeTruthy();
    click(/^History$/);
    expect(screen.queryByTestId("live-activities")).toBeNull();
  });

  it("limits the visible log, copies available output and command, and exposes clipboard failure", async () => {
    const output = "First line" + "x".repeat(9000) + "Last line";
    render(<LiveActivities activities={[task("Test run", { command: "npm test", output, progress: 70 })]} />);
    click(/1 shell/);
    click(/Test run/);
    expect(screen.getByRole("progressbar").getAttribute("value")).toBe("70");
    expect(screen.getByText(/Last line/).textContent).toHaveLength(4096);
    click(/Show more/);
    expect(screen.getByText(/First line/).textContent).toBe(output);
    vi.mocked(robustCopy).mockResolvedValueOnce(true).mockResolvedValueOnce(false);
    click(/Copy output/);
    expect(await screen.findByText("Copied")).toBeTruthy();
    expect(robustCopy).toHaveBeenCalledWith(output);
    click(/Copy command/);
    expect(await screen.findByText("Could not copy")).toBeTruthy();
    expect(robustCopy).toHaveBeenCalledWith("npm test");
  });

  it("only exposes agent navigation with a valid destination and handler", () => {
    const rows = [task("Review", { kind: "agent", agentId: "child", parent: "Main", progress: 101, tokens: 0 })];
    const { rerender } = render(<LiveActivities activities={rows} />);
    click(/1 agent/);
    click(/Review/);
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.getByText("Main")).toBeTruthy();
    expect(screen.getByText("0")).toBeTruthy();
    expect(screen.queryByText("Open agent")).toBeNull();
    const open = vi.fn();
    rerender(<LiveActivities activities={rows} onOpenAgent={open} />);
    click(/Open agent/);
    expect(open).toHaveBeenCalledWith("child");
    rerender(<LiveActivities activities={[task("Review", { status: "unknown", kind: "agent" })]} onOpenAgent={open} />);
    expect(screen.queryByText("Open agent")).toBeNull();
    expect(screen.queryByText("Running")).toBeNull();
  });

  it("only requests an eligible stop after confirmation, keeping the live status until the provider responds", async () => {
    let resolve!: (sent: boolean) => void;
    const stop = vi.fn(() => new Promise<boolean>(done => { resolve = done; }));
    const rows = [task("Build", { stopId: "job-1", status: "waiting" }), task("Tests")];
    const { rerender } = render(<LiveActivities activities={rows} />);
    click(/2 shells/);
    click(/Build/);
    click(/Tests/);
    expect(screen.queryByText("Stop")).toBeNull();
    rerender(<LiveActivities activities={rows} onStop={stop} />);
    click(/^Stop$/);
    click(/Keep running/);
    expect(stop).not.toHaveBeenCalled();
    click(/^Stop$/);
    click(/Confirm stop/);
    expect(stop).toHaveBeenCalledExactlyOnceWith("job-1");
    click(/Build/);
    click(/Build/);
    expect(screen.getByText(/Sending stop request/)).toBeTruthy();
    await act(async () => resolve(true));
    expect(screen.getByText(/Stop requested/)).toBeTruthy();
    expect(screen.getByText("Waiting")).toBeTruthy();
    expect(screen.queryByText("Stop")).toBeNull();
    rerender(<LiveActivities activities={[task("Build", { stopId: "job-1", status: "cancelled" })]} onStop={stop} />);
    expect(screen.queryByText(/Stop requested/)).toBeNull();
    expect(screen.queryByText("Stop")).toBeNull();
  });

  it("lets a failed stop be retried after refusal and transport errors", async () => {
    const stop = vi.fn().mockResolvedValueOnce(false).mockRejectedValueOnce(new Error("offline"));
    render(<LiveActivities activities={[task("Build", { stopId: "job-1" })]} onStop={stop} />);
    click(/1 shell/);
    click(/Build/);
    for (let attempt = 1; attempt <= 2; attempt++) {
      click(/^Stop$/);
      click(/Confirm stop/);
      expect(await screen.findByRole("alert")).toBeTruthy();
      expect(stop).toHaveBeenCalledTimes(attempt);
      expect(screen.getByText("Running")).toBeTruthy();
    }
  });

  it("groups by parent ID without joining namesakes or losing expanded output", () => {
    render(<LiveActivities activities={[
      task("Main shell"),
      task("Compile", { parent: "Reviewer", parentId: "a1", output: "done" }),
      task("Review", { parent: "Reviewer", parentId: "a2", status: "waiting", waitingFor: "CI results" }),
    ]} />);
    const summary = screen.getByRole("button", { name: /3 shells/ });
    fireEvent.click(summary);
    expect(document.getElementById(summary.getAttribute("aria-controls")!)).toBeTruthy();
    expect(screen.getByText(/CI results/)).toBeTruthy();
    click(/Compile/);
    const group = screen.getByRole("button", { name: "Group by agent", pressed: false });
    fireEvent.click(group);
    expect(group.getAttribute("aria-pressed")).toBe("true");
    const parents = screen.getAllByRole("list", { name: "Reviewer" });
    expect(parents).toHaveLength(2);
    expect(within(parents[0]).getByText("done")).toBeTruthy();
    expect(within(parents[1]).getByText("Review")).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Main agent" })).getByText("Main shell")).toBeTruthy();
    fireEvent.click(group);
    expect(screen.getByText("done")).toBeTruthy();
  });

  it("distinguishes paused, queued, disconnected and timed-out work", () => {
    render(<LiveActivities activities={[
      task("A", { status: "paused" }), task("B", { status: "queued" }),
      task("C", { status: "timeout" }), task("D", { status: "disconnected", stopId: "stale" }),
    ]} onStop={vi.fn()} />);
    click(/2 shells.*1 Timed out.*1 Disconnected/);
    expect(screen.getByText("Paused")).toBeTruthy();
    expect(screen.getByText("Queued")).toBeTruthy();
    click(/D Disconnected/);
    expect(screen.queryByText("Stop")).toBeNull();
    expect(screen.queryByText("Group by agent")).toBeNull();
  });

  it("renders reported turn values including zeros, and marks clipped output with separate stderr", async () => {
    render(<LiveActivities info={{ model: "test-model", tokens: 10124, costUsd: 0, contextPercent: 22.5, permissionMode: "review" }}
      activities={[task("Compile", { truncated: true, output: "checking", stderr: "missing input" })]} />);
    click(/1 shell/);
    expect(screen.getByText("10,124")).toBeTruthy();
    expect(screen.getByText("22.5%")).toBeTruthy();
    expect(screen.getByText("$0.00")).toBeTruthy();
    expect(screen.getByText("review")).toBeTruthy();
    expect(screen.queryByText("Working directory")).toBeNull();
    click(/Compile/);
    expect(screen.getByText(/most recent output/)).toBeTruthy();
    expect(screen.getByText("missing input")).toBeTruthy();
    vi.mocked(robustCopy).mockResolvedValueOnce(true);
    click(/Copy error output/);
    expect(await screen.findByText("Copied")).toBeTruthy();
    expect(robustCopy).toHaveBeenCalledWith("missing input");
  });

  it("runs one shared timer only while expanded with active timestamps", () => {
    vi.useFakeTimers();
    vi.setSystemTime(12000);
    const { rerender } = render(<LiveActivities activities={[task("Build"), task("Tests")]} />);
    expect(vi.getTimerCount()).toBe(0);
    click(/2 shells/);
    expect(vi.getTimerCount()).toBe(1);
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.getAllByText("12s")).toHaveLength(2);
    click(/2 shells/);
    expect(vi.getTimerCount()).toBe(0);
    click(/2 shells/);
    rerender(<LiveActivities activities={[task("Build", { status: "finished", endedMs: 2000, exitCode: 0 })]} />);
    expect(vi.getTimerCount()).toBe(0);
    expect(screen.getByText("1.0s")).toBeTruthy();
  });
});

it("remembers open rows only within the same chat and never restores a stop confirmation", () => {
  const panel = (key: string) => <LiveActivities key={key} viewKey={key}
    activities={[task("Compile", { stopId: "job" })]} onStop={vi.fn()} />;
  const { rerender } = render(panel("one"));
  click(/1 shell/);
  click(/Compile/);
  click(/^Stop$/);
  rerender(panel("two"));
  expect(screen.queryByText("Compile")).toBeNull();
  rerender(panel("one"));
  expect(screen.getByRole("button", { name: /Compile/ }).getAttribute("aria-expanded")).toBe("true");
  expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
});

it.each(["done", "cancelled", "error"])("hides the live panel when the turn ends (%s), including on replay", status => {
  const events = ["turn_started", "background_tasks", "background_wait", "turn_finished"].map((kind, i) => ({
    kind, seq: i + 1, ts_ms: 1000 + i,
    payload: {
      turn_id: "t",
      ...(kind === "background_tasks" ? { tasks: [{ id: "s", text: "Build", kind: "shell" }] } : {}),
      ...(kind === "background_wait" ? { tasks: ["Build"] } : {}),
      ...(kind === "turn_finished" ? { status } : {}),
    },
  }));
  function panel(count: number) {
    const turn = reduceEvents(EMPTY_TIMELINE, events.slice(0, count)).items.find(item => item.type === "turn");
    if (turn?.type !== "turn") throw new Error("Missing turn");
    return <TurnActivities turn={turn} />;
  }
  const view = render(panel(2));
  click(/1 shell/);
  view.rerender(panel(3));
  expect(screen.getByText("Build")).toBeTruthy();
  view.rerender(panel(4));
  expect(screen.queryByTestId("live-activities")).toBeNull();
  view.unmount();
  render(panel(4));
  expect(screen.queryByTestId("live-activities")).toBeNull();
});
