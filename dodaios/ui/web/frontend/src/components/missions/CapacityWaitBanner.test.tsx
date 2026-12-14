import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { CapacityWaitBanner } from "@/components/missions/CapacityWaitBanner";
import { useI18nStore } from "@/i18n";
import type { CapacityWaitCheckpoint } from "@/types/missions";

beforeEach(() => {
  useI18nStore.getState().setUi("en", { push: false });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const SAMPLE_CHECKPOINT: CapacityWaitCheckpoint = {
  version: 1,
  mission_id: "mission-cap-1",
  state: "WAITING_CAPACITY",
  reason: "provider_quota",
  provider: "codex",
  paused_at: 1700000000,
  resume_after: 1700000600,
  completed_task_ids: ["t1"],
  pending_task_ids: ["t2", "t3"],
  paid_override_approved: false,
  detail: "Subscription quota window exhausted",
};

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("CapacityWaitBanner", () => {
  it("renders checkpoint metadata and resumes on subscription without paid override", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        mission_id: "mission-cap-1",
        state: "RUNNING",
        resumed: true,
        paid_override_approved: false,
        completed_task_ids: ["t1"],
        pending_task_ids: ["t2", "t3"],
        reason: "subscription_resumed",
        checkpoint: SAMPLE_CHECKPOINT,
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    const onResumed = vi.fn();
    renderWithQuery(
      <CapacityWaitBanner
        missionId="mission-cap-1"
        state="WAITING_CAPACITY"
        checkpoint={SAMPLE_CHECKPOINT}
        onResumed={onResumed}
      />,
    );

    expect(screen.getByTestId("capacity-wait-banner")).toBeTruthy();
    expect(screen.getByText("codex")).toBeTruthy();
    expect(screen.getByText(/1 completed, 2 pending\./)).toBeTruthy();

    fireEvent.click(screen.getByTestId("capacity-wait-resume-subscription"));

    await waitFor(() => expect(onResumed).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/missions/mission-cap-1/resume-capacity",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ approve_paid_api: false, force: true }),
      }),
    );
  });

  it("requires explicit confirmation before posting approve_paid_api: true", async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        mission_id: "mission-cap-1",
        state: "RUNNING",
        resumed: true,
        paid_override_approved: true,
        completed_task_ids: ["t1"],
        pending_task_ids: ["t2", "t3"],
        reason: "paid_override_approved",
        checkpoint: { ...SAMPLE_CHECKPOINT, paid_override_approved: true },
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    renderWithQuery(
      <CapacityWaitBanner
        missionId="mission-cap-1"
        state="WAITING_CAPACITY"
        checkpoint={SAMPLE_CHECKPOINT}
      />,
    );

    fireEvent.click(screen.getByTestId("capacity-wait-approve-paid"));
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("capacity-wait-confirm-paid"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/missions/mission-cap-1/resume-capacity",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ approve_paid_api: true, force: false }),
      }),
    );
  });

  it("renders nothing when mission is not in WAITING_CAPACITY", () => {
    renderWithQuery(
      <CapacityWaitBanner
        missionId="mission-cap-1"
        state="RUNNING"
        checkpoint={SAMPLE_CHECKPOINT}
      />,
    );
    expect(screen.queryByTestId("capacity-wait-banner")).toBeNull();
  });
});
