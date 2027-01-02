import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentChatEvent } from "@/lib/agentChatApi";
import { MobileApi, TOKEN_KEY, type Storage as MobileStorage, type TimelineRow } from "@/mobile/api";
import { PhoneApp } from "@/mobile/app";
import { renderRow } from "@/mobile/rows";
import { createAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";

import { AgentChatStoreProvider } from "./AgentChatStoreContext";
import { groupBackgroundRuns } from "./backgroundLine";
import { appendChatNotice } from "./chatNotice";
import { readComposerDraft, writeComposerDraft } from "./composerDrafts";
import { PROACTIVE_INSIGHT_KIND, ProactiveInsightCard } from "./ProactiveInsightCard";
import { EMPTY_TIMELINE, type NoticeItem } from "./reduce";

function insightNotice(overrides: Partial<NoticeItem> = {}, dataOverrides: Record<string, unknown> = {}): NoticeItem {
  return {
    type: "notice",
    id: "n-insight-1",
    kind: PROACTIVE_INSIGHT_KIND,
    text: "Fallback insight text.",
    agentName: "",
    agentId: "",
    status: "",
    tsMs: 1_700_000_000_000,
    resolved: "",
    data: {
      kind: PROACTIVE_INSIGHT_KIND,
      insight_id: "ins-42",
      category: "calendar_clash",
      topic: "calendar",
      urgency: "high",
      voice: "Your 2pm design review overlaps with the dentist appointment.",
      sources: ["Calendar", "Mail"],
      options: [
        {
          id: "move-review",
          label: "Move design review",
          action: "send_prompt",
          prompt: "Please propose a new time for today's 2pm design review.",
          primary: true,
        },
        {
          id: "draft-note",
          label: "Draft note to Alex",
          action: "prefill",
          prompt: "Draft a short message to Alex about moving our 2pm meeting.",
        },
        {
          id: "open-mem",
          label: "Review in Memory",
          action: "open_section",
          section: "memory",
        },
        {
          id: "open-link",
          label: "Open invite",
          action: "open_url",
          url: "https://calendar.example.com/event/1",
        },
      ],
      ...dataOverrides,
    },
    ...overrides,
  };
}

function mockFetchOk(body: unknown = { ok: true }) {
  const spy = vi.fn(async () => ({
    ok: true,
    status: 200,
    json: async () => body,
  }) as Response);
  vi.stubGlobal("fetch", spy);
  return spy;
}

beforeEach(() => {
  useEventStore.setState({ activeSection: "chats", toasts: [] });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("ProactiveInsightCard", () => {
  it("renders open insight with sources, message, option chips and feedback controls", () => {
    render(<ProactiveInsightCard item={insightNotice()} />);

    const root = screen.getByTestId("proactive-insight");
    expect(root.getAttribute("data-insight-id")).toBe("ins-42");
    expect(root.getAttribute("data-state")).toBe("open");
    expect(screen.getByTestId("proactive-insight-sources").textContent).toBe("Calendar · Mail");
    expect(root.textContent).toContain("Your 2pm design review overlaps with the dentist appointment.");
    expect(screen.getByTestId("proactive-insight-option-move-review").textContent).toBe("Move design review");
    expect(screen.getByTestId("proactive-insight-option-draft-note").textContent).toBe("Draft note to Alex");
    expect(screen.getByTestId("proactive-insight-snooze-toggle")).toBeTruthy();
    expect(screen.getByTestId("proactive-insight-not-useful")).toBeTruthy();
    expect(screen.getByTestId("proactive-insight-less-like-this")).toBeTruthy();
  });

  it("handles send_prompt option: sends message, settles optimistically, and posts feedback", async () => {
    const fetchSpy = mockFetchOk();
    const store = createAgentChatStore("jarvis", "test-send-prompt", { voice: false });
    const sendSpy = vi.fn(async () => "sent" as const);
    store.setState({ send: sendSpy });

    render(
      <AgentChatStoreProvider store={store}>
        <ProactiveInsightCard item={insightNotice()} />
      </AgentChatStoreProvider>,
    );

    fireEvent.click(screen.getByTestId("proactive-insight-option-move-review"));

    expect(sendSpy).toHaveBeenCalledWith("Please propose a new time for today's 2pm design review.");
    expect(screen.getByTestId("proactive-insight").getAttribute("data-state")).toBe("settled");
    expect(screen.queryByTestId("proactive-insight-options")).toBeNull();
    expect(screen.getByTestId("proactive-insight-settled").textContent).toContain("Move design review");

    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/agent-chat/lead/insights/ins-42/feedback");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      outcome: "acted",
      option_id: "move-review",
      option_label: "Move design review",
      category: "calendar_clash",
      topic: "calendar",
    });
  });

  it("handles prefill option: writes composer draft, focuses input, settles and posts feedback", async () => {
    const fetchSpy = mockFetchOk();
    const store = createAgentChatStore("jarvis", "test-prefill", { voice: false });
    store.setState({ activeSessionId: "lead-1" });
    writeComposerDraft(store, "lead-1", { text: "", choices: [] });

    const rafSpy = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 1;
    });

    render(
      <AgentChatStoreProvider store={store}>
        <div data-jarvis-chat-input="" contentEditable suppressContentEditableWarning />
        <ProactiveInsightCard item={insightNotice()} />
      </AgentChatStoreProvider>,
    );

    const input = document.querySelector<HTMLElement>("[data-jarvis-chat-input]")!;
    const focusSpy = vi.spyOn(input, "focus");

    fireEvent.click(screen.getByTestId("proactive-insight-option-draft-note"));

    expect(readComposerDraft(store, "lead-1").text).toBe(
      "Draft a short message to Alex about moving our 2pm meeting.",
    );
    expect(focusSpy).toHaveBeenCalled();
    expect(screen.getByTestId("proactive-insight").getAttribute("data-state")).toBe("settled");
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    rafSpy.mockRestore();
  });

  it("handles open_section and safe open_url options", async () => {
    const fetchSpy = mockFetchOk();
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    const { rerender } = render(<ProactiveInsightCard item={insightNotice()} />);
    fireEvent.click(screen.getByTestId("proactive-insight-option-open-mem"));
    expect(useEventStore.getState().activeSection).toBe("memory");
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));

    rerender(<ProactiveInsightCard item={insightNotice({ id: "n-insight-2" }, { insight_id: "ins-43" })} />);
    fireEvent.click(screen.getByTestId("proactive-insight-option-open-link"));
    expect(openSpy).toHaveBeenCalledWith(
      "https://calendar.example.com/event/1",
      "_blank",
      "noopener,noreferrer",
    );
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(2));

    rerender(
      <ProactiveInsightCard
        item={insightNotice(
          { id: "n-insight-3" },
          {
            insight_id: "ins-44",
            options: [{ id: "bad", label: "Unsafe", action: "open_url", url: "javascript:alert(1)" }],
          },
        )}
      />,
    );
    fireEvent.click(screen.getByTestId("proactive-insight-option-bad"));
    expect(openSpy).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(3));
  });

  it("expands snooze choices and posts snooze_minutes on selection", async () => {
    const fetchSpy = mockFetchOk();
    render(<ProactiveInsightCard item={insightNotice()} />);

    expect(screen.queryByTestId("proactive-insight-snooze-choices")).toBeNull();
    fireEvent.click(screen.getByTestId("proactive-insight-snooze-toggle"));
    expect(screen.getByTestId("proactive-insight-snooze-choices")).toBeTruthy();

    fireEvent.click(screen.getByTestId("proactive-insight-snooze-180"));
    expect(screen.getByTestId("proactive-insight").getAttribute("data-state")).toBe("settled");
    expect(screen.getByTestId("proactive-insight-settled").textContent).toContain("Snoozed for later");

    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/agent-chat/lead/insights/ins-42/feedback");
    expect(JSON.parse(String(init.body))).toEqual({
      outcome: "snoozed",
      snooze_minutes: 180,
      category: "calendar_clash",
      topic: "calendar",
    });
  });

  it("handles less_like_this and re-opens optimistically on Undo", async () => {
    const fetchSpy = mockFetchOk();
    render(<ProactiveInsightCard item={insightNotice()} />);

    fireEvent.click(screen.getByTestId("proactive-insight-less-like-this"));
    expect(screen.getByTestId("proactive-insight").getAttribute("data-state")).toBe("settled");
    expect(screen.queryByTestId("proactive-insight-options")).toBeNull();
    expect(screen.getByTestId("proactive-insight-settled").textContent).toContain("Will send fewer updates like this");

    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByTestId("proactive-insight-undo"));
    expect(screen.getByTestId("proactive-insight").getAttribute("data-state")).toBe("open");
    expect(screen.getByTestId("proactive-insight-options")).toBeTruthy();

    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(2));
    const [undoUrl, undoInit] = fetchSpy.mock.calls[1] as unknown as [string, RequestInit];
    expect(undoUrl).toBe("/api/agent-chat/lead/insights/ins-42/undo");
    expect(undoInit.method).toBe("POST");
  });

  it("never folds proactive_insight into background runs", () => {
    const runs = groupBackgroundRuns([insightNotice()]);
    expect(runs.map((entry) => entry.type)).toEqual(["notice"]);
  });
});

describe("appendChatNotice proactive_insight_resolved", () => {
  const makeEvent = (seq: number, payload: Record<string, unknown>): AgentChatEvent => ({
    seq,
    ts_ms: 1000 + seq,
    kind: "notice",
    payload,
  });

  it("updates the opening proactive_insight in place and supports reopened without adding extra rows", () => {
    let tl = appendChatNotice(
      EMPTY_TIMELINE,
      makeEvent(1, {
        kind: "proactive_insight",
        insight_id: "ins-7",
        voice: "Invoice 904 is due tomorrow.",
      }),
    );
    expect(tl.items).toHaveLength(1);

    tl = appendChatNotice(
      tl,
      makeEvent(2, {
        kind: "proactive_insight_resolved",
        insight_id: "ins-7",
        status: "acted",
        option_id: "pay",
        option_label: "Prepare transfer",
      }),
    );
    expect(tl.items).toHaveLength(1);
    const settled = tl.items[0] as NoticeItem;
    expect(settled.id).toBe("n-1");
    expect(settled.resolved).toBe("acted");
    expect(settled.status).toBe("acted");
    expect(settled.data.chosen_option_id).toBe("pay");
    expect(settled.data.chosen_option_label).toBe("Prepare transfer");
    expect(settled.data.feedback).toBe("acted");

    tl = appendChatNotice(
      tl,
      makeEvent(3, {
        kind: "proactive_insight_resolved",
        insight_id: "ins-7",
        status: "reopened",
      }),
    );
    expect(tl.items).toHaveLength(1);
    const reopened = tl.items[0] as NoticeItem;
    expect(reopened.resolved).toBe("");
    expect(reopened.status).toBe("");
    expect(reopened.data.chosen_option_id).toBeUndefined();
    expect(reopened.data.chosen_option_label).toBeUndefined();
    expect(reopened.data.feedback).toBeUndefined();
  });

  it("drops orphan proactive_insight_resolved events silently", () => {
    const tl = appendChatNotice(
      EMPTY_TIMELINE,
      makeEvent(5, {
        kind: "proactive_insight_resolved",
        insight_id: "missing-id",
        status: "dismissed",
      }),
    );
    expect(tl.items).toHaveLength(0);
  });
});

describe("mobile proactive insight rendering and actions", () => {
  const tr = (key: string, fills: Record<string, string | number> = {}) =>
    Object.entries(fills).reduce((acc, [k, v]) => acc.replace(`{${k}}`, String(v)), `[${key}]`);

  it("renders open and settled proactive_insight rows in mobile rows.ts", () => {
    const openRow: TimelineRow = {
      id: "n-10",
      kind: "notice",
      notice_kind: "proactive_insight",
      text: "Client replied about Friday's launch.",
      ts_ms: Date.UTC(2026, 10, 10, 12, 0, 0),
      insight_id: "ins-m1",
      category: "mail",
      sources: ["Mail"],
      options: [
        { id: "reply", label: "Draft reply", action: "send_prompt", prompt: "Draft a reply.", primary: true },
      ],
    };
    const openHtml = renderRow(openRow, tr, openRow.ts_ms);
    expect(openHtml).toContain("is-open");
    expect(openHtml).toContain('data-insight-id="ins-m1"');
    expect(openHtml).toContain('data-insight-option="reply"');
    expect(openHtml).toContain('data-insight-prompt="Draft a reply."');
    expect(openHtml).toContain('data-insight-feedback="less_like_this"');

    const settledHtml = renderRow(
      { ...openRow, resolved: "acted", chosen_option_label: "Draft reply" },
      tr,
      openRow.ts_ms,
    );
    expect(settledHtml).toContain("is-settled");
    expect(settledHtml).not.toContain("data-insight-option");
    expect(settledHtml).toContain("[proactive_settled_acted_option]");
  });

  it("sends option prompt + feedback and standalone feedback via MobileApi and PhoneApp", async () => {
    const map = new Map<string, string>([[TOKEN_KEY, "mdt_token"]]);
    const storage: MobileStorage = {
      getItem: (k) => map.get(k) ?? null,
      setItem: (k, v) => void map.set(k, v),
      removeItem: (k) => void map.delete(k),
    };
    const calls: { url: string; method: string; body: unknown }[] = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ url, method, body });
      if (url === "/api/mobile/app/me") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            device: { id: "d1", name: "Phone", push: false, policy: "mobile_decisions_v1", capabilities: ["lead.chat"] },
            assistant_name: "Nova",
            push_key: "",
            push_subscribed: false,
          }),
        } as Response;
      }
      if (url.startsWith("/api/mobile/app/decisions?")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ items: [], next_cursor: null, as_of: "2026-01-01T00:00:00Z" }),
        } as Response;
      }
      if (url.startsWith("/api/mobile/app/lead?tail=")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            rows: [
              {
                id: "n-1",
                kind: "notice",
                notice_kind: "proactive_insight",
                text: "Flight check-in is open.",
                ts_ms: 1000,
                insight_id: "ins-p1",
                category: "travel",
                options: [
                  { id: "go", label: "Check in", action: "send_prompt", prompt: "Help me check in.", primary: true },
                ],
              },
            ],
            pending_approvals: [],
            waiting: false,
            running: false,
            last_seq: 1,
            session_id: "s1",
            title: "Lead",
          }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ ok: true }) } as Response;
    });

    const api = new MobileApi(storage, fetchImpl as unknown as typeof fetch);
    const root = document.createElement("div");
    document.body.appendChild(root);
    const app = new PhoneApp({ root, api });
    await app.start();
    // The phone opens on its decision inbox; the lead chat is one tap away.
    fireEvent.click(root.querySelector<HTMLButtonElement>("[data-action='open-chat']")!);
    await waitFor(() => expect(root.querySelector('[data-insight-option="go"]')).toBeTruthy());

    const optBtn = root.querySelector<HTMLButtonElement>('[data-insight-option="go"]')!;
    fireEvent.click(optBtn);

    await waitFor(() =>
      expect(calls.some((c) => c.url === "/api/mobile/app/lead/insights/ins-p1/feedback")).toBe(true),
    );
    expect(calls.some((c) => c.url === "/api/mobile/app/lead/messages" && (c.body as { text: string }).text === "Help me check in.")).toBe(true);
    const fb = calls.find((c) => c.url === "/api/mobile/app/lead/insights/ins-p1/feedback");
    expect(fb?.body).toEqual({
      outcome: "acted",
      option_id: "go",
      option_label: "Check in",
      category: "travel",
    });

    const lessBtn = root.querySelector<HTMLButtonElement>('[data-insight-feedback="less_like_this"]')!;
    fireEvent.click(lessBtn);
    await waitFor(() =>
      expect(
        calls.filter((c) => c.url === "/api/mobile/app/lead/insights/ins-p1/feedback"),
      ).toHaveLength(2),
    );
    const lessCall = calls.filter((c) => c.url === "/api/mobile/app/lead/insights/ins-p1/feedback")[1];
    expect(lessCall?.body).toEqual({ outcome: "less_like_this", category: "travel" });
    root.remove();
  });
});
