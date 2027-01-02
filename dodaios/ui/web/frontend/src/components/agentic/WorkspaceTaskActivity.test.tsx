import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { WorkspaceTaskActivity } from "@/components/agentic/WorkspaceTaskActivity";
import { useI18nStore } from "@/i18n";
import type { TaskDependencyNode } from "@/types/missions";

beforeEach(() => {
  useI18nStore.getState().setUi("en", { push: false });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const SAMPLE_TASKS: TaskDependencyNode[] = [
  {
    task_id: "t1",
    title: "Analyze schema",
    depends_on: [],
    status: "completed",
    artifacts: ["docs/schema.md"],
    summary: "Mapped 3 core tables.",
    evidence: { tables: 3 },
    required_capabilities: ["code_edit"],
    assigned_runner: "codex-cli",
    updated_at_ms: 1700000000000,
    blocked_by: [],
    failed_upstream: [],
    is_ready: false,
    prerequisite_handoff: "",
  },
  {
    task_id: "t2",
    title: "Write migration",
    depends_on: ["t1"],
    status: "pending",
    artifacts: [],
    summary: "",
    evidence: {},
    required_capabilities: ["code_edit", "shell"],
    assigned_runner: "hermes",
    updated_at_ms: 1700000001000,
    blocked_by: [],
    failed_upstream: [],
    is_ready: true,
    prerequisite_handoff: "## Prerequisite Evidence Handoff\n- [t1] Analyze schema\n  Artifacts: docs/schema.md",
  },
  {
    task_id: "t3",
    title: "Run integration suite",
    depends_on: ["t2"],
    status: "pending",
    artifacts: [],
    summary: "",
    evidence: {},
    required_capabilities: ["shell"],
    assigned_runner: "",
    updated_at_ms: 1700000002000,
    blocked_by: ["t2"],
    failed_upstream: [],
    is_ready: false,
    prerequisite_handoff: "",
  },
];

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("WorkspaceTaskActivity", () => {
  it("renders DAG nodes, ready/blocked badges, artifacts, and expandable prerequisite handoff", () => {
    renderWithQuery(<WorkspaceTaskActivity tasks={SAMPLE_TASKS} />);

    expect(screen.getByTestId("task-activity-progress").textContent).toBe("1/3 completed");
    expect(screen.getByText("Analyze schema")).toBeTruthy();
    expect(screen.getByText("docs/schema.md")).toBeTruthy();
    expect(screen.getByTestId("task-ready-t2")).toBeTruthy();
    expect(screen.getByTestId("task-blocked-t3").textContent).toContain("t2");

    // Handoff starts collapsed and expands on click
    expect(screen.queryByTestId("task-handoff-body-t2")).toBeNull();
    fireEvent.click(screen.getByTestId("task-handoff-toggle-t2"));
    expect(screen.getByTestId("task-handoff-body-t2").textContent).toContain("docs/schema.md");
  });

  it("loads live task activity from /api/missions/{id}/dependencies when missionId is provided", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        mission_id: "mission-live",
        tasks: SAMPLE_TASKS,
        counts: { completed: 1, pending: 2 },
        total: 3,
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    renderWithQuery(<WorkspaceTaskActivity missionId="mission-live" />);

    expect(await screen.findByText("Analyze schema")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/missions/mission-live/dependencies",
      undefined,
    );
  });
});
