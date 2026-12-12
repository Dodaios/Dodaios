import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { useStatusLightStore, type StatusLightData } from "@/components/layout/statusLightStore";
import { WorkspaceTaskActivity } from "./WorkspaceTaskActivity";

const row = (id: string, state: string, dependencies: string[] = []) => ({
  kind: "job", id, job_id: id, title: id, state, dependencies,
  parent_job_id: "root", runner: "local", progress: state === "running" ? "Reviewing output" : "",
  link: { section: "agents" },
});

afterEach(() => useStatusLightStore.setState({ light: null, error: false }));

it("shows job state, agent, dependencies, and only evidenced progress", () => {
  useStatusLightStore.setState({ light: {
    counts: { running: 1, needs_you: 0 }, running: [], needs_you: [], trouble: [], findings: [], tone: "calm",
    jobs: [row("prepare", "completed"), { ...row("review", "running", ["prepare"]), dependency_states: { prepare: "completed" } }],
  } as StatusLightData, error: false });
  render(<WorkspaceTaskActivity />);
  fireEvent.click(screen.getByRole("button", { name: "Task activity" }));
  expect(screen.getByText("Reviewing output")).toBeTruthy();
  expect(screen.getByText("Completed")).toBeTruthy();
  expect(screen.getByText("Running")).toBeTruthy();
  expect(screen.getByText("prepare", { selector: "button" })).toBeTruthy();
  expect(screen.getByText("(Completed)")).toBeTruthy();
  fireEvent.click(screen.getByText("prepare", { selector: "button" }));
  expect(screen.getByTestId("task-prepare").getAttribute("data-selected")).toBe("true");
  expect(screen.getByText("Event log unavailable")).toBeTruthy();
  expect(screen.getByText("Artifact links unavailable")).toBeTruthy();
});

it("does not claim history when the event read is missing or stale", () => {
  render(<WorkspaceTaskActivity />);
  fireEvent.click(screen.getByRole("button", { name: "Task activity" }));
  expect(screen.getByText("Task history unavailable")).toBeTruthy();
  act(() => useStatusLightStore.setState({ error: true }));
  expect(screen.getByText("Activity could not be refreshed")).toBeTruthy();
});

it("labels failed, interrupted, cancelled, queued, and blocked tasks separately", () => {
  useStatusLightStore.setState({ light: {
    counts: { running: 0, needs_you: 0 }, running: [], needs_you: [], trouble: [], findings: [], tone: "calm",
    jobs: [row("a", "failed"), row("b", "interrupted"), row("c", "cancelled"), row("d", "queued"), row("e", "blocked"), row("f", "done")],
  } as StatusLightData, error: false });
  render(<WorkspaceTaskActivity />);
  fireEvent.click(screen.getByRole("button", { name: "Task activity" }));
  for (const state of ["Failed", "Interrupted", "Cancelled", "Queued", "Blocked", "Done"]) {
    expect(screen.getByText(state)).toBeTruthy();
  }
});

it("shows only artifact links served by the artifact routes", () => {
  useStatusLightStore.setState({ light: {
    counts: { running: 0, needs_you: 0 }, running: [], needs_you: [], trouble: [], findings: [], tone: "calm",
    jobs: [{ ...row("result", "completed"), artifact_links: [
      { label: "Report", href: "/api/outputs/work/files/tasks/a/artifacts/files/report.pdf/download" },
      { label: "Encoded", href: "/api/outputs/work/files/tasks/a/artifacts/files/report%20one.pdf/download" },
      { label: "Traversal", href: "/api/outputs/work/files/tasks/a/artifacts/files/%2e%2e/secret/download" },
      { label: "External", href: "https://example.com/result" },
      { label: "Other route", href: "/api/settings/reset" },
    ] }],
  } as StatusLightData, error: false });
  render(<WorkspaceTaskActivity />);
  fireEvent.click(screen.getByRole("button", { name: "Task activity" }));
  fireEvent.click(screen.getByRole("button", { name: /result Completed/ }));
  expect(screen.getByRole("link", { name: "Report" }).getAttribute("href")).toBe("/api/outputs/work/files/tasks/a/artifacts/files/report.pdf/download");
  expect(screen.getByRole("link", { name: "Encoded" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Traversal" })).toBeNull();
  expect(screen.queryByRole("link", { name: "External" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Other route" })).toBeNull();
});


it("keeps an older running job visible alongside bounded recent history", () => {
  useStatusLightStore.setState({ light: {
    counts: { running: 1, needs_you: 0 }, running: [row("older", "running")],
    needs_you: [], trouble: [], findings: [], tone: "calm", jobs: [row("recent", "done")],
  } as StatusLightData, error: false });
  render(<WorkspaceTaskActivity />);
  fireEvent.click(screen.getByRole("button", { name: "Task activity" }));
  expect(screen.getByTestId("task-older")).toBeTruthy();
  expect(screen.getByTestId("task-recent")).toBeTruthy();
});
