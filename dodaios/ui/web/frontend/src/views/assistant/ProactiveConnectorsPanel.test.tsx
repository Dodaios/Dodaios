import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useEventStore } from "@/store/events";
import {
  ProactiveConnectorsPanel,
  type LeadInsightsState,
  type MorningBriefState,
  type ProactiveChecksState,
} from "@/views/assistant/ProactiveConnectorsPanel";

function mount(node: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0, staleTime: 0 } },
  });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

interface BackendOptions {
  proactive?: ProactiveChecksState;
  brief?: MorningBriefState;
  insights?: LeadInsightsState;
  scanResponse?: Record<string, unknown>;
}

function installBackend(opts: BackendOptions = {}) {
  let proactive: ProactiveChecksState = opts.proactive ?? {
    available: true,
    settings: {
      level: "important",
      topics: ["mail", "calendar", "agents", "deadlines"],
      interval_hours: 3,
      timezone: "UTC",
    },
    checks: { enabled: true, runs_per_day: 5 },
  };
  let brief: MorningBriefState = opts.brief ?? {
    available: true,
    enabled: false,
    time: "08:00",
    timezone: "UTC",
  };
  let insights: LeadInsightsState = opts.insights ?? {
    available: true,
    muted_categories: ["newsletter", "mail"],
  };
  const scanResponse = opts.scanResponse ?? { posted: 2 };

  const requests: { method: string; url: string; body?: unknown }[] = [];

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ method, url, body });

    if (method === "GET" && url === "/api/agent-chat/lead/proactive") {
      return { ok: true, status: 200, json: async () => proactive } as Response;
    }
    if (method === "PUT" && url === "/api/agent-chat/lead/proactive") {
      proactive = {
        ...proactive,
        settings: { ...proactive.settings, ...(body as ProactiveChecksState["settings"]) },
      };
      return { ok: true, status: 200, json: async () => proactive } as Response;
    }
    if (method === "GET" && url === "/api/agent-chat/lead/brief") {
      return { ok: true, status: 200, json: async () => brief } as Response;
    }
    if (method === "PUT" && url === "/api/agent-chat/lead/brief") {
      brief = { ...brief, ...(body as Partial<MorningBriefState>) };
      return { ok: true, status: 200, json: async () => brief } as Response;
    }
    if (method === "GET" && url === "/api/agent-chat/lead/insights") {
      return { ok: true, status: 200, json: async () => insights } as Response;
    }
    if (method === "POST" && url === "/api/agent-chat/lead/proactive/scan") {
      return { ok: true, status: 200, json: async () => scanResponse } as Response;
    }
    if (method === "POST" && url.startsWith("/api/agent-chat/lead/insights/categories/") && url.endsWith("/unmute")) {
      const encoded = url.slice("/api/agent-chat/lead/insights/categories/".length, -"/unmute".length);
      const category = decodeURIComponent(encoded);
      insights = {
        ...insights,
        muted_categories: (insights.muted_categories ?? []).filter((c) => c !== category),
      };
      return { ok: true, status: 200, json: async () => ({ ok: true }) } as Response;
    }
    return { ok: false, status: 404, json: async () => ({ detail: `not found: ${method} ${url}` }) } as Response;
  });

  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

beforeEach(() => {
  useEventStore.setState({ toasts: [] });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("ProactiveConnectorsPanel", () => {
  it("hides gracefully when society runtime is unavailable", async () => {
    installBackend({
      proactive: {
        available: false,
        settings: { level: "off", topics: ["mail"], interval_hours: 3 },
      },
    });
    const { container } = mount(<ProactiveConnectorsPanel />);

    await waitFor(() => expect(screen.queryByTestId("proactive-connectors-panel")).toBeNull());
    expect(container.textContent).toBe("");
  });

  it("toggles scan level, topics, and cadence via PUT /api/agent-chat/lead/proactive", async () => {
    const requests = installBackend();
    mount(<ProactiveConnectorsPanel />);

    expect(await screen.findByTestId("proactive-connectors-panel")).toBeTruthy();
    expect(screen.getByTestId("proactive-level-important").getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(screen.getByTestId("proactive-level-everything"));
    await waitFor(() =>
      expect(screen.getByTestId("proactive-level-everything").getAttribute("aria-pressed")).toBe("true"),
    );

    fireEvent.click(screen.getByTestId("proactive-topic-mail"));
    await waitFor(() =>
      expect(screen.getByTestId("proactive-topic-mail").getAttribute("aria-pressed")).toBe("false"),
    );

    fireEvent.click(screen.getByTestId("proactive-cadence-1h"));
    await waitFor(() =>
      expect(screen.getByTestId("proactive-cadence-1h").getAttribute("aria-pressed")).toBe("true"),
    );

    const puts = requests.filter((r) => r.method === "PUT" && r.url === "/api/agent-chat/lead/proactive");
    expect(puts).toHaveLength(3);
    expect(puts[0]?.body).toMatchObject({ level: "everything" });
    expect((puts[0]?.body as { timezone?: string }).timezone).toBeTruthy();
    expect(puts[1]?.body).toMatchObject({ topics: ["calendar", "agents", "deadlines"] });
    expect(puts[2]?.body).toMatchObject({ interval_hours: 1 });
  });

  it("toggles Morning Brief and updates local time via PUT /api/agent-chat/lead/brief", async () => {
    const requests = installBackend();
    mount(<ProactiveConnectorsPanel />);

    const toggle = await screen.findByTestId("proactive-brief-toggle");
    expect(toggle.getAttribute("aria-checked")).toBe("false");

    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("true"));

    const timeInput = screen.getByTestId("proactive-brief-time") as HTMLInputElement;
    fireEvent.change(timeInput, { target: { value: "07:30" } });

    await waitFor(() =>
      expect(requests.filter((r) => r.method === "PUT" && r.url === "/api/agent-chat/lead/brief")).toHaveLength(2),
    );
    const puts = requests.filter((r) => r.method === "PUT" && r.url === "/api/agent-chat/lead/brief");
    expect(puts[0]?.body).toMatchObject({ enabled: true, time: "08:00" });
    expect(puts[1]?.body).toMatchObject({ enabled: true, time: "07:30" });
  });

  it("triggers a manual connector scan and shows concise toast feedback", async () => {
    const requests = installBackend({ scanResponse: { posted: 2 } });
    mount(<ProactiveConnectorsPanel />);

    fireEvent.click(await screen.findByTestId("proactive-scan-now"));

    await waitFor(() =>
      expect(useEventStore.getState().toasts.map((toast) => toast.message)).toContain(
        "Found 2 updates and posted them to chat.",
      ),
    );
    const scanCall = requests.find((r) => r.method === "POST" && r.url === "/api/agent-chat/lead/proactive/scan");
    expect(scanCall?.body).toEqual({ force: true });
  });

  it("shows calm toast when manual scan finds nothing urgent", async () => {
    installBackend({ scanResponse: { posted: 0 } });
    mount(<ProactiveConnectorsPanel />);

    fireEvent.click(await screen.findByTestId("proactive-scan-now"));

    await waitFor(() =>
      expect(useEventStore.getState().toasts.map((toast) => toast.message)).toContain("Nothing urgent right now."),
    );
  });

  it("displays muted categories and unmutes a category via POST .../unmute", async () => {
    const requests = installBackend();
    mount(<ProactiveConnectorsPanel />);

    expect(await screen.findByTestId("proactive-muted-list")).toBeTruthy();
    fireEvent.click(screen.getByTestId("proactive-unmute-newsletter"));

    await waitFor(() => expect(screen.queryByTestId("proactive-unmute-newsletter")).toBeNull());
    expect(
      requests.some(
        (r) => r.method === "POST" && r.url === "/api/agent-chat/lead/insights/categories/newsletter/unmute",
      ),
    ).toBe(true);
    expect(useEventStore.getState().toasts.map((toast) => toast.message)).toContain("newsletter unmuted.");
  });
});
