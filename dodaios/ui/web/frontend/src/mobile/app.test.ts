/**
 * TP-09: mobile companion V1 decision inbox, question/approval review,
 * reconciliation, and storage isolation.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MobileApi, safeStorage, type Decision, type Receipt, type Storage } from "./api";
import { PhoneApp } from "./app";

interface FetchCall {
  url: string;
  method: string;
  body: Record<string, unknown> | undefined;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function memoryStorage(): Storage {
  const map = new Map<string, string>();
  return {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => void map.set(k, v),
    removeItem: (k) => void map.delete(k),
  };
}

function flush(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

async function flushUntil(predicate: () => boolean, limit = 20): Promise<void> {
  for (let i = 0; i < limit; i++) {
    if (predicate()) return;
    await flush();
  }
}

function jsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: String(status),
    json: async () => body,
  } as Response;
}

function createHarness(
  handler: (method: string, url: string, body: Record<string, unknown> | undefined) => Response | Promise<Response>,
) {
  const calls: FetchCall[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
    calls.push({ url, method, body });
    return handler(method, url, body);
  });

  const root = document.createElement("div");
  document.body.appendChild(root);
  const api = new MobileApi(memoryStorage(), fetchMock as unknown as typeof fetch);
  const app = new PhoneApp({ root, api, now: () => 1_700_000_000_000 });
  return { root, app, calls };
}

function mePayload() {
  return {
    device: { id: "dev-1", name: "Test phone", push: false, policy: "mobile_decisions_v1" },
    assistant_name: "Nova",
    push_key: "",
    push_subscribed: false,
  };
}

function questionDecision(overrides: Partial<Decision> = {}): Decision {
  return {
    id: "q_1",
    session_id: "s-1",
    session_title: "Build task",
    revision: "rev-q1",
    kind: "question",
    state: "pending",
    expires_at: null,
    capabilities: { answer: true, allow_once: false, deny_once: false },
    reason_code: null,
    questions: [
      {
        index: 0,
        prompt: "Accepted step",
        options: [
          { index: 0, label: "Fast" },
          { index: 1, label: "Safe" },
        ],
        multi: false,
        allow_text: false,
        required: true,
        answered: true,
        accepted_answer: { answer: "Safe", option_index: 1 },
      },
      {
        index: 1,
        prompt: "Pick deployment target",
        options: [
          { index: 0, label: "Staging" },
          { index: 1, label: "Production" },
        ],
        multi: false,
        allow_text: true,
        required: true,
        answered: false,
        accepted_answer: null,
      },
    ],
    ...overrides,
  };
}

function approvalDecision(overrides: Partial<Decision> = {}): Decision {
  return {
    id: "a_1",
    session_id: "s-1",
    session_title: "Deploy thread",
    revision: "rev-a1",
    kind: "approval",
    state: "pending",
    expires_at: null,
    capabilities: { answer: false, allow_once: true, deny_once: true },
    reason_code: null,
    action: {
      name: "run_command",
      target: "/repo/app",
      consequences: "Runs test suite in workspace",
      safe_parameters: '{"command":"pytest -q"}',
      preview_complete: true,
    },
    ...overrides,
  };
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

describe("PhoneApp (TP-09)", () => {
  it("renders pending and desktop_required decisions in the inbox without composer or microphone controls", async () => {
    const q = questionDecision();
    const locked = approvalDecision({
      id: "a_locked",
      session_title: "Secret setup",
      state: "desktop_required",
      capabilities: { answer: false, allow_once: false, deny_once: false },
      reason_code: "credential_request",
    });

    const { root, app } = createHarness((method, url) => {
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, mePayload());
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [q, locked], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      throw new Error(`Unexpected ${method} ${url}`);
    });

    await app.start();
    const cards = [...root.querySelectorAll<HTMLButtonElement>("[data-action='open']")];
    expect(cards.map((c) => c.dataset.id)).toEqual(["q_1", "a_locked"]);
    expect(root.textContent).toContain("Waiting for you");
    expect(root.textContent).toContain("Finish this on the computer");

    // No composer or microphone controls anywhere on the restricted surface.
    expect(root.querySelector("textarea")).toBeNull();
    expect(root.querySelector("[data-action='mic']")).toBeNull();
    expect(root.querySelector("input[type='text']")).toBeNull();
  });

  it("shows reminders and this month's spend on the glance screen for a chat-capable phone only", async () => {
    const glance = {
      reminders: [
        { id: "r1", text: "Call the bank", due_at: "2026-12-20T09:00:00+00:00", overdue: false },
        { id: "r2", text: "Renew the domain", due_at: "2026-12-18T09:00:00+00:00", overdue: true },
      ],
      spend: { since: "2026-12-01T00:00:00+00:00", cost_usd: 3.5, subscription_usd: 1, tokens_total: 12000, eur_per_usd: 0.9 },
    };
    const chatMe = { ...mePayload(), device: { ...mePayload().device, capabilities: ["lead.chat"] } };
    const { root, app } = createHarness((method, url) => {
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, chatMe);
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      if (method === "GET" && url === "/api/mobile/app/glance") return jsonResponse(200, glance);
      throw new Error(`Unexpected ${method} ${url}`);
    });

    await app.start();
    root.querySelector<HTMLButtonElement>("[data-action='open-glance']")!.click();
    await flushUntil(() => root.querySelector("[data-glance] .decision-title") !== null);
    expect(root.textContent).toContain("Call the bank");
    expect(root.textContent).toContain("Overdue");
    expect(root.textContent).toContain("$3.50");
    expect(root.textContent).toContain("12,000 tokens");
  });

  it("offers no glance entry to a decisions-only phone", async () => {
    const { root, app } = createHarness((method, url) => {
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, mePayload());
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      throw new Error(`Unexpected ${method} ${url}`);
    });
    await app.start();
    expect(root.querySelector("[data-action='open-glance']")).toBeNull();
  });

  it("opens a desktop_required card read-only with disabled action controls", async () => {
    const locked = approvalDecision({
      id: "a_locked",
      state: "desktop_required",
      capabilities: { answer: false, allow_once: false, deny_once: false },
      reason_code: "permanent_grant_only",
    });

    const { root, app } = createHarness((method, url) => {
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, mePayload());
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [locked], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      if (method === "GET" && url === "/api/mobile/app/decisions/a_locked") {
        return jsonResponse(200, locked);
      }
      throw new Error(`Unexpected ${method} ${url}`);
    });

    await app.start();
    expect(root.textContent).toContain("Finish this on the computer");

    root.querySelector<HTMLButtonElement>("[data-id='a_locked']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-decision='allow_once']")));

    expect(root.textContent).toContain("This decision must be made on the computer.");
    const allowBtn = root.querySelector<HTMLButtonElement>("[data-decision='allow_once']")!;
    const denyBtn = root.querySelector<HTMLButtonElement>("[data-decision='deny_once']")!;
    expect(allowBtn.disabled).toBe(true);
    expect(denyBtn.disabled).toBe(true);
  });

  it("enables submit on open, keeps accepted answers read-only, shows 422 field_errors and clears them on edit", async () => {
    const q = questionDecision();
    let postCount = 0;

    const { root, app } = createHarness((method, url) => {
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, mePayload());
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [q], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      if (method === "GET" && url === "/api/mobile/app/decisions/q_1") {
        return jsonResponse(200, q);
      }
      if (method === "POST" && url === "/api/mobile/app/decisions/q_1/answers") {
        postCount += 1;
        return jsonResponse(422, {
          detail: "Some answers are not valid for this card.",
          field_errors: [
            { index: 1, code: "invalid_text", message: "Provide a valid custom target." },
          ],
        });
      }
      throw new Error(`Unexpected ${method} ${url}`);
    });

    await app.start();
    root.querySelector<HTMLButtonElement>("[data-id='q_1']")!.click();
    await flushUntil(() => Boolean(root.querySelector("form#decision-form")));

    // Regression: opening a pending question must clear busy so submit is enabled.
    const submitBtn = root.querySelector<HTMLButtonElement>("button[type='submit']")!;
    expect(submitBtn.disabled).toBe(false);

    // Accepted question 0 stays read-only with its accepted answer visible.
    const q0Inputs = [...root.querySelectorAll<HTMLInputElement>("input[name='q0']")];
    expect(q0Inputs.every((el) => el.disabled)).toBe(true);
    expect(q0Inputs[1].checked).toBe(true);
    expect(root.querySelector("[data-q='0']")!.textContent).toContain("Safe");

    // Type invalid text on question 1 and submit -> 422 renders inline field error.
    const textInput = root.querySelector<HTMLInputElement>("input[data-qtext='1']")!;
    textInput.value = "bad";
    textInput.dispatchEvent(new Event("input", { bubbles: true }));

    const form = root.querySelector<HTMLFormElement>("form#decision-form")!;
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await flushUntil(() => Boolean(root.querySelector("[data-qerror='1']")));

    expect(postCount).toBe(1);
    expect(root.querySelector("[data-qerror='1']")!.textContent).toBe("Provide a valid custom target.");
    expect(root.querySelector<HTMLButtonElement>("button[type='submit']")!.disabled).toBe(false);

    // Editing question 1 clears the inline field error immediately.
    const freshInput = root.querySelector<HTMLInputElement>("input[data-qtext='1']")!;
    freshInput.value = "canary";
    freshInput.dispatchEvent(new Event("input", { bubbles: true }));
    expect(root.querySelector("[data-qerror='1']")).toBeNull();
  });

  it("renders approval details and submits allow_once and deny_once with UUID operation_id", async () => {
    const a = approvalDecision();
    const submitted: Array<{ decision: string; operation_id: string; revision: string }> = [];

    const { root, app } = createHarness((method, url, body) => {
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, mePayload());
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [a], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      if (method === "GET" && url === "/api/mobile/app/decisions/a_1") {
        return jsonResponse(200, a);
      }
      if (method === "POST" && url === "/api/mobile/app/decisions/a_1/approval") {
        submitted.push({
          decision: String(body?.decision),
          operation_id: String(body?.operation_id),
          revision: String(body?.revision),
        });
        const receipt: Receipt = {
          receipt_id: "rcpt-1",
          operation_id: String(body?.operation_id),
          decision_id: "a_1",
          revision: "rev-a1",
          outcome: "accepted",
          dispatch_state: "acknowledged",
          accepted_at: "2026-01-01T00:00:00Z",
        };
        return jsonResponse(200, receipt);
      }
      throw new Error(`Unexpected ${method} ${url}`);
    });

    await app.start();
    root.querySelector<HTMLButtonElement>("[data-id='a_1']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-decision='allow_once']")));

    expect(root.textContent).toContain("run_command");
    expect(root.textContent).toContain("/repo/app");
    expect(root.textContent).toContain("Runs test suite in workspace");
    expect(root.querySelector(".safe-params")!.textContent).toContain("pytest -q");

    root.querySelector<HTMLButtonElement>("[data-decision='allow_once']")!.click();
    await flushUntil(() => root.textContent?.includes("Your answer was sent.") ?? false);

    expect(submitted).toHaveLength(1);
    expect(submitted[0].decision).toBe("allow_once");
    expect(submitted[0].revision).toBe("rev-a1");
    expect(submitted[0].operation_id).toMatch(UUID_RE);

    // Return to inbox and verify deny_once as well.
    root.querySelector<HTMLButtonElement>("[data-action='back-inbox']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-id='a_1']")));
    root.querySelector<HTMLButtonElement>("[data-id='a_1']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-decision='deny_once']")));
    root.querySelector<HTMLButtonElement>("[data-decision='deny_once']")!.click();
    await flushUntil(() => submitted.length === 2);

    expect(submitted[1].decision).toBe("deny_once");
    expect(submitted[1].operation_id).toMatch(UUID_RE);
    expect(submitted[1].operation_id).not.toBe(submitted[0].operation_id);
  });

  it("reconciles via GET /operations/{id} on network errors and uncertain receipts without blind re-POST", async () => {
    const a = approvalDecision();
    let mode: "network_error" | "uncertain" = "network_error";
    let postedOpId = "";

    const { root, app, calls } = createHarness((method, url, body) => {
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, mePayload());
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [a], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      if (method === "GET" && url === "/api/mobile/app/decisions/a_1") {
        return jsonResponse(200, a);
      }
      if (method === "POST" && url === "/api/mobile/app/decisions/a_1/approval") {
        postedOpId = String(body?.operation_id ?? "");
        if (mode === "network_error") {
          return Promise.reject(new TypeError("Failed to fetch"));
        }
        return jsonResponse(200, {
          receipt_id: "rcpt-u",
          operation_id: postedOpId,
          decision_id: "a_1",
          revision: "rev-a1",
          outcome: "accepted",
          dispatch_state: "uncertain",
          accepted_at: "2026-01-01T00:00:00Z",
        });
      }
      if (method === "GET" && url === `/api/mobile/app/operations/${postedOpId}`) {
        return jsonResponse(200, {
          receipt_id: "rcpt-u",
          operation_id: postedOpId,
          decision_id: "a_1",
          revision: "rev-a1",
          outcome: "accepted",
          dispatch_state: "acknowledged",
          accepted_at: "2026-01-01T00:00:00Z",
        });
      }
      throw new Error(`Unexpected ${method} ${url}`);
    });

    await app.start();
    root.querySelector<HTMLButtonElement>("[data-id='a_1']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-decision='allow_once']")));

    // 1. Network error during POST reconciles via GET /operations/{id} without a second POST.
    root.querySelector<HTMLButtonElement>("[data-decision='allow_once']")!.click();
    await flushUntil(() => root.textContent?.includes("Your answer was sent.") ?? false);

    const postCalls = calls.filter((c) => c.method === "POST");
    const opCalls = calls.filter((c) => c.method === "GET" && c.url.includes("/operations/"));
    expect(postCalls).toHaveLength(1);
    expect(opCalls).toHaveLength(1);
    expect(opCalls[0].url).toBe(`/api/mobile/app/operations/${postedOpId}`);

    // 2. Uncertain receipt allows explicit recheck via GET /operations/{id}, never blind re-POST.
    mode = "uncertain";
    root.querySelector<HTMLButtonElement>("[data-action='back-inbox']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-id='a_1']")));
    root.querySelector<HTMLButtonElement>("[data-id='a_1']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-decision='allow_once']")));

    root.querySelector<HTMLButtonElement>("[data-decision='allow_once']")!.click();
    await flushUntil(() => Boolean(root.querySelector("[data-action='recheck']")));
    expect(root.textContent).toContain("Delivery is not confirmed yet.");

    root.querySelector<HTMLButtonElement>("[data-action='recheck']")!.click();
    await flushUntil(() => root.textContent?.includes("Your answer was sent.") ?? false);
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(2);
    expect(calls.filter((c) => c.method === "GET" && c.url.includes("/operations/"))).toHaveLength(2);
  });

  it("never writes decision drafts or content to localStorage", async () => {
    const q = questionDecision();
    const storage = safeStorage();
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
      if (method === "GET" && url === "/api/mobile/app/me") return jsonResponse(200, mePayload());
      if (method === "GET" && url.startsWith("/api/mobile/app/decisions?")) {
        return jsonResponse(200, { items: [q], next_cursor: null, as_of: "2026-01-01T00:00:00Z" });
      }
      if (method === "GET" && url === "/api/mobile/app/decisions/q_1") {
        return jsonResponse(200, q);
      }
      if (method === "POST" && url === "/api/mobile/app/decisions/q_1/answers") {
        return jsonResponse(200, {
          receipt_id: "rcpt-q",
          operation_id: String(body?.operation_id),
          decision_id: "q_1",
          revision: "rev-q1",
          outcome: "accepted",
          dispatch_state: "acknowledged",
          accepted_at: "2026-01-01T00:00:00Z",
        });
      }
      throw new Error(`Unexpected ${method} ${url}`);
    });

    const root = document.createElement("div");
    document.body.appendChild(root);
    const api = new MobileApi(storage, fetchMock as unknown as typeof fetch);
    const app = new PhoneApp({ root, api, now: () => 1_700_000_000_000 });

    await app.start();
    root.querySelector<HTMLButtonElement>("[data-id='q_1']")!.click();
    await flushUntil(() => Boolean(root.querySelector("input[data-qtext='1']")));

    const textInput = root.querySelector<HTMLInputElement>("input[data-qtext='1']")!;
    textInput.value = "sensitive draft words";
    textInput.dispatchEvent(new Event("input", { bubbles: true }));
    root.querySelector<HTMLFormElement>("form#decision-form")!.dispatchEvent(
      new Event("submit", { bubbles: true, cancelable: true }),
    );
    await flushUntil(() => root.textContent?.includes("Your answer was sent.") ?? false);

    expect(setItemSpy).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
  });
});

describe("PhoneApp unpair", () => {
  it("cancels this browser's pushes when it unpairs, also when the computer is away", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const unsubscribe = vi.fn().mockResolvedValue(true);
    const registration = {
      pushManager: { getSubscription: async () => ({ unsubscribe }) },
    } as unknown as ServiceWorkerRegistration;
    const api = {
      token: null,
      unpair: vi.fn().mockRejectedValue(new TypeError("offline")),
    } as unknown as MobileApi;
    const app = new PhoneApp({ root: document.createElement("div"), api, registration });

    await (app as unknown as { unpair(): Promise<void> }).unpair();

    expect(unsubscribe).toHaveBeenCalledOnce();
    expect(api.unpair).toHaveBeenCalledOnce();
  });
});
