import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ComputerUseRunsCard } from "@/components/home/ComputerUseRunsCard";
import de from "@/i18n/locales/de.json";
import en from "@/i18n/locales/en.json";
import es from "@/i18n/locales/es.json";
import pt from "@/i18n/locales/pt.json";
import zh from "@/i18n/locales/zh.json";

function renderCard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ComputerUseRunsCard />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ComputerUseRunsCard", () => {
  it("renders nothing when there are no runs", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ runs: [], active: 0, total: 0 }), { status: 200 })),
    );
    renderCard();
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId("computer-use-runs-card")).toBeNull();
  });

  it("shows active and recent runs with per-run Stop button only on active runs", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith("/api/cu/runs/run-active/stop") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            run_id: "run-active",
            mission_id: "run-active",
            status: "stopping",
            stopped: true,
            newly_stopped: true,
            already_stopped: false,
          }),
          { status: 200 },
        );
      }
      return new Response(
        JSON.stringify({
          runs: [
            {
              run_id: "run-active",
              mission_id: "run-active",
              goal: "Open Calculator",
              source: "voice",
              status: "running",
              started_at: 200,
              ended_at: null,
              exit_code: null,
              result_text: "",
              stoppable: true,
            },
            {
              run_id: "run-done",
              mission_id: "run-done",
              goal: "Open Notepad",
              source: "api",
              status: "finished",
              started_at: 100,
              ended_at: 105,
              exit_code: 0,
              result_text: "done",
              stoppable: false,
            },
          ],
          active: 1,
          total: 2,
        }),
        { status: 200 },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    renderCard();

    expect(await screen.findByTestId("computer-use-runs-card")).toBeTruthy();
    expect(screen.getByTestId("cu-run-run-active").textContent).toContain("Open Calculator");
    expect(screen.getByTestId("cu-run-run-done").textContent).toContain("Open Notepad");

    const stopBtn = screen.getByTestId("cu-run-stop-run-active");
    expect(stopBtn.textContent).toContain("Stop");
    expect(screen.queryByTestId("cu-run-stop-run-done")).toBeNull();

    fireEvent.click(stopBtn);
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/cu/runs/run-active/stop",
        expect.objectContaining({ method: "POST" }),
      ),
    );
  });

  it("ships complete 5-locale translations for Computer-Use runs on Home", () => {
    const keys = [
      "cu_runs",
      "cu_run_stop",
      "cu_run_stopping",
      "cu_run_status_queued",
      "cu_run_status_running",
      "cu_run_status_finished",
      "cu_run_status_cancelled",
      "cu_run_status_error",
      "cu_run_status_timeout",
    ] as const;
    const locales = { de, en, es, pt, zh };
    for (const [code, loc] of Object.entries(locales)) {
      const sidebar = (loc as unknown as { sidebar: Record<string, string> }).sidebar;
      for (const key of keys) {
        expect(typeof sidebar[key], `${code}.sidebar.${key}`).toBe("string");
        expect(sidebar[key].trim().length, `${code}.sidebar.${key}`).toBeGreaterThan(0);
      }
    }
  });
});
