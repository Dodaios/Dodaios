/**
 * PhoneView: a pairing code shows as a QR with its LAN link; paired phones list
 * and can be removed; the WhatsApp switch writes the flag; a loopback-only
 * bind says why phones cannot connect yet.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { PhoneView } from "@/views/PhoneView";

interface Call {
  url: string;
  method: string;
  body: unknown;
}

function installFetch(routes: Record<string, (body: unknown) => unknown>) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body });
    const handler = routes[`${method} ${url}`];
    if (!handler) throw new Error(`unexpected fetch ${method} ${url}`);
    return {
      ok: true,
      status: 200,
      statusText: "OK",
      json: async () => handler(body),
    } as Response;
  });
  (globalThis as unknown as { fetch: typeof fetch }).fetch = fetchMock as unknown as typeof fetch;
  return calls;
}

function status(overrides: Record<string, unknown> = {}) {
  return {
    devices: [],
    open_codes: 0,
    push_ready: true,
    listening: { bind_host: "0.0.0.0", loopback_only: false, port: 47821, https: false, lan_addresses: ["192.168.1.20"] },
    whatsapp: { enabled: false, running: false, owner_claimed: false, linked: false, bridge_url: "http://127.0.0.1:3737", missing: "bridge" },
    ...overrides,
  };
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <PhoneView />
    </QueryClientProvider>,
  );
}

afterEach(() => cleanup());

describe("PhoneView", () => {
  it("mints a code and shows the QR with its LAN link", async () => {
    const calls = installFetch({
      "GET /api/mobile/status": () => status(),
      "GET /api/mobile/sessions": () => [],
      "POST /api/mobile/pair/code": () => ({
        code: "ABCDE23456",
        expires_in: 300,
        urls: ["http://192.168.1.20:47821/m/#pair=ABCDE23456"],
        listening: status().listening,
      }),
    });
    mount();
    const button = (await screen.findByTestId("phone-pair-button")) as HTMLButtonElement;
    // Pairing waits for the status (reachability) before it is offered.
    await waitFor(() => expect(button.disabled).toBe(false));
    expect(screen.queryByTestId("phone-not-reachable")).toBeNull();
    fireEvent.click(button);
    await screen.findByTestId("phone-pair-code");
    expect(screen.getByTestId("phone-pair-code-text").textContent).toBe("ABCDE 23456");
    expect(screen.getByTestId("phone-pair-code").querySelector("svg")).not.toBeNull();
    expect(screen.getByText(/192\.168\.1\.20:47821\/m\//)).toBeTruthy();
    expect(screen.getByTestId("phone-https-note")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.url === "/api/mobile/pair/code")).toBe(true);
  });

  it("explains a loopback-only bind and disables pairing", async () => {
    installFetch({
      "GET /api/mobile/status": () =>
        status({ listening: { bind_host: "127.0.0.1", loopback_only: true, port: 47821, https: false, lan_addresses: [] } }),
      "GET /api/mobile/sessions": () => [],
    });
    mount();
    await screen.findByTestId("phone-not-reachable");
    expect((screen.getByTestId("phone-pair-button") as HTMLButtonElement).disabled).toBe(true);
  });

  it("lists paired phones and removes one", async () => {
    let devices = [
      { id: "d1", name: "Kitchen phone", created_at: 1_700_000_000, last_seen_at: 1_700_000_500, push: true },
    ];
    const calls = installFetch({
      "GET /api/mobile/status": () => status({ devices }),
      "GET /api/mobile/sessions": () => [],
      "DELETE /api/mobile/devices/d1": () => {
        devices = [];
        return { removed: true };
      },
    });
    mount();
    await screen.findByTestId("phone-device-d1");
    expect(screen.getByText("Kitchen phone")).toBeTruthy();
    fireEvent.click(screen.getByTestId("phone-remove-d1"));
    await waitFor(() => expect(screen.queryByTestId("phone-device-d1")).toBeNull());
    expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/mobile/devices/d1")).toBe(true);
  });

  it("sends the picked sessions with the pairing code", async () => {
    const calls = installFetch({
      "GET /api/mobile/status": () => status(),
      "GET /api/mobile/sessions": () => ({
        sessions: [
          { id: "s1", title: "Fix the bug", updated_ms: 1 },
          { id: "s2", title: "Plan the release", updated_ms: 2 },
        ],
      }),
      "POST /api/mobile/pair/code": (body) => ({
        code: "ZZZZZ99999",
        expires_in: 300,
        urls: ["http://192.168.1.20:47821/m/#pair=ZZZZZ99999"],
        session_ids: (body as { session_ids?: string[] }).session_ids ?? [],
        listening: status().listening,
      }),
    });
    mount();
    const s1 = (await screen.findByTestId("phone-session-s1")) as HTMLInputElement;
    fireEvent.click(s1);
    const button = screen.getByTestId("phone-pair-button") as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(false));
    fireEvent.click(button);
    await screen.findByTestId("phone-pair-code");
    const post = calls.find((c) => c.method === "POST" && c.url === "/api/mobile/pair/code");
    expect(post?.body).toEqual({ session_ids: ["s1"] });
  });

  it("marks a legacy paired phone as needing re-pair", async () => {
    installFetch({
      "GET /api/mobile/status": () =>
        status({
          devices: [
            { id: "d9", name: "Old phone", created_at: 1, last_seen_at: 2, push: false, policy: "legacy" },
          ],
        }),
      "GET /api/mobile/sessions": () => [],
    });
    mount();
    await screen.findByTestId("phone-device-d9");
    expect(screen.getByText(/Legacy pairing/)).toBeTruthy();
    expect(screen.queryByTestId("phone-caps-d9")).toBeNull();
  });

  it("toggles opt-in file transfer and brain switch capabilities per paired phone", async () => {
    const devices = [
      {
        id: "d1",
        name: "Work phone",
        created_at: 1,
        last_seen_at: 2,
        push: false,
        policy: "mobile_decisions_v1",
        capabilities: ["decisions.read", "decisions.respond", "operations.read", "lead.chat"],
      },
    ];
    const calls = installFetch({
      "GET /api/mobile/status": () => status({ devices }),
      "GET /api/mobile/sessions": () => [],
      "PATCH /api/mobile/devices/d1/capabilities": (body) => {
        const caps = (body as { capabilities: Record<string, boolean> }).capabilities;
        for (const [k, v] of Object.entries(caps)) {
          if (v && !devices[0].capabilities.includes(k)) devices[0].capabilities.push(k);
          if (!v) devices[0].capabilities = devices[0].capabilities.filter((c) => c !== k);
        }
        return devices[0];
      },
    });
    mount();
    const filesSwitch = await screen.findByTestId("phone-cap-files-d1");
    const brainSwitch = screen.getByTestId("phone-cap-brain-d1");
    expect(filesSwitch.getAttribute("aria-checked")).toBe("false");
    expect(brainSwitch.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(filesSwitch);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/mobile/devices/d1/capabilities" &&
            JSON.stringify(c.body) === JSON.stringify({ capabilities: { "files.transfer": true } }),
        ),
      ).toBe(true),
    );
    fireEvent.click(brainSwitch);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "PATCH" &&
            c.url === "/api/mobile/devices/d1/capabilities" &&
            JSON.stringify(c.body) === JSON.stringify({ capabilities: { "brain.switch": true } }),
        ),
      ).toBe(true),
    );
  });

  it("turns the WhatsApp channel on through its switch", async () => {
    let enabled = false;
    const calls = installFetch({
      "GET /api/mobile/status": () => status({ whatsapp: { ...status().whatsapp, enabled } }),
      "GET /api/mobile/sessions": () => [],
      "PUT /api/mobile/whatsapp": (body) => {
        enabled = Boolean((body as { enabled: boolean }).enabled);
        return { ...status().whatsapp, enabled };
      },
    });
    mount();
    const toggle = (await screen.findByTestId("phone-whatsapp-switch")) as HTMLButtonElement;
    await waitFor(() => expect(toggle.disabled).toBe(false));
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("true"));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ enabled: true });
  });
});
