import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";

let NotificationsView: typeof import("./NotificationsView").NotificationsView;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key }));
  ({ NotificationsView } = await import("./NotificationsView"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const SETTINGS = {
  enabled: true,
  kinds: { reminder: true, needs_you: true, approval: true, finished: true },
  quiet_hours: { enabled: false, start: "22:00", end: "07:00" },
  telegram_approvals: true,
  phone: { decisions: true, results: true, failures: true, progress: false, brief: false },
};

function stubFetch(telegram = { connected: false, owner_known: false }) {
  const calls: { url: string; init?: RequestInit }[] = [];
  let current = {
    ...SETTINGS,
    kinds: { ...SETTINGS.kinds },
    quiet_hours: { ...SETTINGS.quiet_hours },
    phone: { ...SETTINGS.phone },
  };
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.endsWith("/api/notify/telegram")) return new Response(JSON.stringify(telegram));
    if (url.endsWith("/api/notify/test")) {
      return new Response(JSON.stringify({ shown: false, held: "quiet_hours", how: "" }));
    }
    if (init?.method === "PUT") {
      const patch = JSON.parse(String(init.body)) as Record<string, unknown>;
      current = {
        ...current,
        ...patch,
        kinds: { ...current.kinds, ...((patch.kinds as object) ?? {}) },
        quiet_hours: { ...current.quiet_hours, ...((patch.quiet_hours as object) ?? {}) },
        phone: { ...current.phone, ...((patch.phone as object) ?? {}) },
      };
      return new Response(JSON.stringify(current));
    }
    return new Response(JSON.stringify(current));
  });
  vi.stubGlobal("fetch", fetcher);
  return calls;
}

it("loads the settings and saves a kind switch on the spot", async () => {
  const calls = stubFetch();
  render(<NotificationsView />);
  await waitFor(() => expect(screen.getByTestId("notify-enabled")).toBeTruthy());
  expect(screen.getByTestId("notify-kind-approval").getAttribute("aria-checked")).toBe("true");
  fireEvent.click(screen.getByTestId("notify-kind-finished"));
  await waitFor(() =>
    expect(screen.getByTestId("notify-kind-finished").getAttribute("aria-checked")).toBe("false"));
  const put = calls.find((c) => c.init?.method === "PUT");
  expect(put?.url).toBe("/api/notify/settings");
  expect(JSON.parse(String(put?.init?.body))).toEqual({ kinds: { finished: false } });
  // Telegram is not connected: the hint says how to connect it.
  expect(screen.getByText("notify.telegram_not_connected")).toBeTruthy();
});

it("quiet hours stay collapsed while off and take a start and an end when enabled", async () => {
  const calls = stubFetch({ connected: true, owner_known: true });
  render(<NotificationsView />);
  await waitFor(() => expect(screen.getByTestId("notify-quiet")).toBeTruthy());
  expect(screen.queryByTestId("notify-quiet-start")).toBeNull();
  fireEvent.click(screen.getByTestId("notify-quiet"));
  await waitFor(() => expect(screen.getByTestId("notify-quiet").getAttribute("aria-checked")).toBe("true"));
  fireEvent.change(screen.getByTestId("notify-quiet-start"), { target: { value: "23:30" } });
  await waitFor(() => expect((screen.getByTestId("notify-quiet-start") as HTMLInputElement).value).toBe("23:30"));
  const bodies = calls.filter((c) => c.init?.method === "PUT").map((c) => JSON.parse(String(c.init?.body)));
  expect(bodies).toEqual([{ quiet_hours: { enabled: true } }, { quiet_hours: { start: "23:30" } }]);
  expect(screen.getByText("notify.telegram_hint")).toBeTruthy();
});

it("the test button reports what the backend did", async () => {
  stubFetch();
  render(<NotificationsView />);
  await waitFor(() => expect(screen.getByTestId("notify-enabled")).toBeTruthy());
  fireEvent.click(screen.getByTestId("notify-test"));
  await waitFor(() => expect(screen.getByTestId("notify-test-result").textContent).toBe("notify.test_held"));
});

it("says when the settings cannot be loaded", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 503 })));
  render(<NotificationsView />);
  await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("notify.load_failed"));
});

it("the phone chat routing shows its defaults and saves one switch", async () => {
  const calls = stubFetch();
  render(<NotificationsView />);
  await waitFor(() => expect(screen.getByTestId("notify-phone-decisions")).toBeTruthy());
  expect(screen.getByTestId("notify-phone-decisions").getAttribute("aria-checked")).toBe("true");
  expect(screen.getByTestId("notify-phone-progress").getAttribute("aria-checked")).toBe("false");
  fireEvent.click(screen.getByTestId("notify-phone-brief"));
  await waitFor(() =>
    expect(screen.getByTestId("notify-phone-brief").getAttribute("aria-checked")).toBe("true"));
  const put = calls.find((c) => c.init?.method === "PUT");
  expect(JSON.parse(String(put?.init?.body))).toEqual({ phone: { brief: true } });
});
