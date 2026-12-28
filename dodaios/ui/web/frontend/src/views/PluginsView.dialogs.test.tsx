import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PluginsView } from "@/views/PluginsView";
import { openExternalUrl } from "@/lib/openExternal";

vi.mock("@/lib/openExternal", () => ({ openExternalUrl: vi.fn(async () => true) }));

type Entry = Record<string, unknown>;

const BASE: Entry = {
  id: "demo",
  display_name: "Demo Service",
  description: "Reads things; writes things",
  category: "Developer",
  logo_slug: "demo",
  auth: { mode: "pat_paste", token_prefix: "tok_", instruction_md: "Make a token" },
  status: "connected",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}

/** A catalog whose plugin entry the test can change, with every non-GET recorded. */
function setup(entry: Entry, handler?: (url: string, init?: RequestInit) => Response | undefined) {
  const state = { entry: { ...entry } };
  const calls: Array<{ url: string; method: string; body?: string }> = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (method !== "GET") calls.push({ url, method, body: init?.body as string | undefined });
    const custom = handler?.(url, init);
    if (custom) return custom;
    if (url === "/api/marketplace/plugins") {
      return json({ version: 1, schema_version: "t", total: 1, connected: 1, plugins: [state.entry] });
    }
    if (url.endsWith("/files")) return json({ files: [] });
    return json({}, 404);
  });
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <PluginsView />
    </QueryClientProvider>,
  );
  return { state, calls, fetcher };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("disconnect dialog", () => {
  it("closes on Escape without deleting, then deletes on confirm and shows Connect", async () => {
    const { state, calls } = setup(BASE, (url, init) => {
      if (init?.method === "DELETE" && url === "/api/marketplace/plugins/demo") {
        state.entry = { ...state.entry, status: "not_connected" };
        return json({ ok: true });
      }
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: "Demo Service" }));
    const access = within(await screen.findByRole("region", { name: "Access" }));
    fireEvent.click(access.getByRole("button", { name: "Disconnect" }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "Remove Demo Service?" })).toBeDefined();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls).toEqual([]);

    fireEvent.click(access.getByRole("button", { name: "Disconnect" }));
    const again = await screen.findByRole("dialog");
    fireEvent.click(within(again).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(calls.map((c) => c.method + " " + c.url)).toEqual(["DELETE /api/marketplace/plugins/demo"]));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(access.getByRole("button", { name: "Connect" })).toBeDefined());
  });

  it("keeps the dialog open and shows the error when the delete fails", async () => {
    setup(BASE, (_url, init) => (init?.method === "DELETE" ? json({}, 500) : undefined));
    fireEvent.click(await screen.findByRole("button", { name: "Demo Service" }));
    const access = within(await screen.findByRole("region", { name: "Access" }));
    fireEvent.click(access.getByRole("button", { name: "Disconnect" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    await within(dialog).findByText("HTTP 500");
    fireEvent.click(within(dialog).getAllByRole("button", { name: "Cancel" })[0]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("remove dialog", () => {
  const COMMUNITY: Entry = { ...BASE, source: "community", status: "not_connected" };

  async function openRemove(fromDirectory = true) {
    if (fromDirectory) {
      fireEvent.click((await screen.findAllByRole("tab"))[1]);
      fireEvent.click(await screen.findByRole("button", { name: "Demo Service" }));
    }
    await screen.findByRole("region", { name: "Access" });
    fireEvent.click(screen.getByRole("button", { name: /^More actions/ }));
    const items = screen.getAllByRole("menuitem");
    fireEvent.click(items[items.length - 1]);
    return screen.findByRole("dialog");
  }

  it("asks first, cancels on Escape and removes on confirm", async () => {
    const { calls } = setup(COMMUNITY, (url, init) =>
      init?.method === "DELETE" && url.startsWith("/api/marketplace/community/plugins/")
        ? json({ ok: true })
        : undefined,
    );
    const dialog = await openRemove();
    expect(within(dialog).getByRole("heading", { name: "Remove Demo Service?" })).toBeDefined();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls).toEqual([]);

    const again = await openRemove(false);
    const buttons = within(again).getAllByRole("button");
    fireEvent.click(buttons[buttons.length - 1]);
    await waitFor(() =>
      expect(calls.map((c) => c.method + " " + c.url)).toEqual(["DELETE /api/marketplace/community/plugins/demo"]),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // The page closed with the plugin: back on the directory.
    await waitFor(() => expect(screen.queryByRole("region", { name: "Access" })).toBeNull());
  });

  it("shows the backend's reason and stays open when the removal is refused", async () => {
    setup(COMMUNITY, (url, init) =>
      init?.method === "DELETE" && url.startsWith("/api/marketplace/community/plugins/")
        ? json({ detail: "still in use" }, 409)
        : undefined,
    );
    const dialog = await openRemove();
    const buttons = within(dialog).getAllByRole("button");
    fireEvent.click(buttons[buttons.length - 1]);
    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toBe("still in use");
    expect(screen.getByRole("dialog")).toBeDefined();
  });
});

describe("attention banner", () => {
  it("names the broken plugin and jumps to its page", async () => {
    setup({ ...BASE, status: "needs_reauth", reauth_reason: "provider_rejected" });
    await screen.findByText("Demo Service needs reconnecting");
    fireEvent.click(screen.getByRole("button", { name: "Jump to it" }));
    const access = within(await screen.findByRole("region", { name: "Access" }));
    expect(access.getByText("Reconnect needed")).toBeDefined();
    expect(screen.queryByText("Demo Service needs reconnecting")).toBeNull();
  });
});

describe("token dialog", () => {
  it("posts the token, shows a refusal, closes on Escape and closes on success", async () => {
    let accept = false;
    const { state, calls } = setup({ ...BASE, status: "not_connected" }, (url, init) => {
      if (init?.method === "POST" && url.endsWith("/connect/pat")) {
        if (!accept) return json({ detail: "token rejected" }, 400);
        state.entry = { ...state.entry, status: "connected" };
        return json({ ok: true });
      }
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    const dialog = await screen.findByRole("dialog");
    const field = within(dialog).getByPlaceholderText("tok_…");
    fireEvent.change(field, { target: { value: "tok_abc" } });
    fireEvent.click(within(dialog).getByRole("button", { name: /^Connect/ }));
    await within(dialog).findByText("token rejected");
    expect(JSON.parse(calls[0].body ?? "{}")).toEqual({ token: "tok_abc" });

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    accept = true;
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    const second = await screen.findByRole("dialog");
    fireEvent.change(within(second).getByPlaceholderText("tok_…"), { target: { value: "tok_abc" } });
    fireEvent.click(within(second).getByRole("button", { name: /^Connect/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.filter((c) => c.url.endsWith("/connect/pat"))).toHaveLength(2);
  });
});

describe("browser sign-in dialog", () => {
  const DCR: Entry = { ...BASE, status: "not_connected", auth: { mode: "hosted_mcp_oauth_dcr" } };
  const start = (url: string, init?: RequestInit) =>
    init?.method === "POST" && url.endsWith("/connect/start")
      ? json({
          flow_id: "f1",
          plugin_id: "demo",
          kind: "browser_redirect",
          open_url: "https://provider.example/authorize",
          redirect_uri: "http://127.0.0.1:1/cb",
          expires_at_ms: null,
        })
      : undefined;

  it("opens the browser directly without an intermediate dialog when openExternalUrl succeeds", async () => {
    vi.mocked(openExternalUrl).mockResolvedValueOnce(true);
    setup(DCR, (url, init) => {
      const started = start(url, init);
      if (started) return started;
      if (url.endsWith("/connect/poll/f1")) return json({ state: "error", error: "provider said no" });
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    expect(screen.queryByRole("dialog")).toBeNull();
    const alert = await screen.findByRole("alertdialog", { name: "Connection unavailable" });
    expect(within(alert).getByText("provider said no")).toBeDefined();
  });

  it("shows the provider's error from the poll and cancels the flow on close when browser launch falls back to dialog", async () => {
    vi.mocked(openExternalUrl).mockResolvedValueOnce(false);
    const { calls } = setup(DCR, (url, init) => {
      const started = start(url, init);
      if (started) return started;
      if (url.endsWith("/connect/poll/f1")) return json({ state: "error", error: "provider said no" });
      if (init?.method === "DELETE" && url.endsWith("/connect/f1")) return json({});
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("provider said no");
    const closers = within(dialog).getAllByRole("button", { name: "Close" });
    fireEvent.click(closers[closers.length - 1]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() =>
      expect(calls.map((c) => c.method + " " + c.url)).toContain("DELETE /api/marketplace/plugins/demo/connect/f1"),
    );
  });

  it("offers the own client and the token when the provider rejects the built-in client", async () => {
    const DEVICE: Entry = {
      ...BASE,
      id: "github",
      display_name: "GitHub",
      status: "needs_reauth",
      oauth_client_family: "github",
      oauth_client_configured: true,
      auth_standard: { ready: true },
      auth: { mode: "oauth_device_flow", client_id: "gone" },
      fallback_auth: { mode: "pat_paste", token_prefix: "ghp", instruction_md: "Make a token" },
    };
    setup(DEVICE, (url, init) =>
      init?.method === "POST" && url.endsWith("/connect/start")
        ? json({ detail: "client_rejected" }, 409)
        : undefined,
    );
    fireEvent.click(await screen.findByRole("button", { name: /^(Connect|Reconnect)/ }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText(/GitHub no longer accepts the app's built-in sign-in/);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "Paste a token instead" }));
    await waitFor(() => expect(screen.getByRole("dialog").textContent).toContain("Make a token"));
  });

  it("shows the waiting state with the callback address when the browser could not be opened", async () => {
    vi.mocked(openExternalUrl).mockResolvedValueOnce(false);
    setup(DCR, (url, init) => {
      const started = start(url, init);
      if (started) return started;
      if (url.endsWith("/connect/poll/f1")) return json({ state: "pending" });
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText("http://127.0.0.1:1/cb");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDefined();
  });

  it("reserves a browser tab synchronously on Connect and navigates it once /connect/start resolves", async () => {
    const child = {
      closed: false,
      opener: window as Window | null,
      close: vi.fn(function (this: { closed: boolean }) { this.closed = true; }),
      focus: vi.fn(),
      location: { replace: vi.fn() },
    };
    const winOpen = vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);
    vi.mocked(openExternalUrl).mockClear();
    setup(DCR, (url, init) => {
      const started = start(url, init);
      if (started) return started;
      if (url.endsWith("/connect/poll/f1")) return json({ state: "pending" });
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    expect(winOpen).toHaveBeenCalledWith("about:blank", "_blank");
    expect(child.opener).toBeNull();
    await waitFor(() =>
      expect(child.location.replace).toHaveBeenCalledWith("https://provider.example/authorize"),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(openExternalUrl).not.toHaveBeenCalled();
  });

  it("closes the reserved browser tab if /connect/start fails", async () => {
    const child = {
      closed: false,
      opener: window as Window | null,
      close: vi.fn(function (this: { closed: boolean }) { this.closed = true; }),
      focus: vi.fn(),
      location: { replace: vi.fn() },
    };
    vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);
    setup(DCR, (url, init) =>
      init?.method === "POST" && url.endsWith("/connect/start")
        ? json({ error_code: "provider_unreachable" }, 502)
        : undefined,
    );
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    await screen.findByRole("alertdialog", { name: "Connection unavailable" });
    expect(child.close).toHaveBeenCalledTimes(1);
    expect(child.location.replace).not.toHaveBeenCalled();
  });
});

describe("device-flow browser opening", () => {
  const GITHUB: Entry = {
    ...BASE,
    id: "github",
    display_name: "GitHub",
    status: "not_connected",
    auth: { mode: "oauth_device_flow" },
    oauth_client_configured: true,
    auth_standard: { ready: true, source: "publisher", fallback: true },
  };

  it("opens verification_uri in the browser for GitHub when verification_uri_complete is absent", async () => {
    vi.spyOn(window, "open").mockReturnValue(null);
    vi.mocked(openExternalUrl).mockClear().mockResolvedValueOnce(true);
    setup(GITHUB, (url, init) => {
      if (init?.method === "POST" && url.endsWith("/connect/start")) {
        return json({
          flow_id: "gh-1",
          plugin_id: "github",
          kind: "device_flow",
          open_url: "https://github.com/login/device",
          user_code: "ABCD-1234",
          verification_uri: "https://github.com/login/device",
          verification_uri_complete: null,
          expires_at_ms: Date.now() + 300_000,
        });
      }
      if (url.endsWith("/connect/poll/gh-1")) return json({ state: "pending" });
      return undefined;
    });

    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("ABCD-1234")).toBeDefined();
    await waitFor(() =>
      expect(openExternalUrl).toHaveBeenCalledWith("https://github.com/login/device"),
    );
  });

  it("prefers verification_uri_complete when the device-flow provider returns one", async () => {
    vi.spyOn(window, "open").mockReturnValue(null);
    vi.mocked(openExternalUrl).mockClear().mockResolvedValueOnce(true);
    setup(GITHUB, (url, init) => {
      if (init?.method === "POST" && url.endsWith("/connect/start")) {
        return json({
          flow_id: "gh-2",
          plugin_id: "github",
          kind: "device_flow",
          open_url: "https://github.com/login/device?user_code=WXYZ-5678",
          user_code: "WXYZ-5678",
          verification_uri: "https://github.com/login/device",
          verification_uri_complete: "https://github.com/login/device?user_code=WXYZ-5678",
          expires_at_ms: Date.now() + 300_000,
        });
      }
      if (url.endsWith("/connect/poll/gh-2")) return json({ state: "pending" });
      return undefined;
    });

    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    await screen.findByRole("dialog");
    await waitFor(() =>
      expect(openExternalUrl).toHaveBeenCalledWith(
        "https://github.com/login/device?user_code=WXYZ-5678",
      ),
    );
  });

  it("navigates the reserved browser tab to GitHub device verification and shows the code dialog", async () => {
    const child = {
      closed: false,
      opener: window as Window | null,
      close: vi.fn(function (this: { closed: boolean }) { this.closed = true; }),
      focus: vi.fn(),
      location: { replace: vi.fn() },
    };
    const winOpen = vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);
    vi.mocked(openExternalUrl).mockClear();
    setup(GITHUB, (url, init) => {
      if (init?.method === "POST" && url.endsWith("/connect/start")) {
        return json({
          flow_id: "gh-3",
          plugin_id: "github",
          kind: "device_flow",
          open_url: "https://github.com/login/device",
          user_code: "QWER-9876",
          verification_uri: "https://github.com/login/device",
          verification_uri_complete: null,
          expires_at_ms: Date.now() + 300_000,
        });
      }
      if (url.endsWith("/connect/poll/gh-3")) return json({ state: "pending" });
      return undefined;
    });

    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    expect(winOpen).toHaveBeenCalledWith("about:blank", "_blank");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("QWER-9876")).toBeDefined();
    await waitFor(() =>
      expect(child.location.replace).toHaveBeenCalledWith("https://github.com/login/device"),
    );
    expect(openExternalUrl).not.toHaveBeenCalled();
  });

  it("pre-warms GitHub device flow on pointer-enter without unsolicited load-time requests", async () => {
    const { calls } = setup(GITHUB);
    const btn = await screen.findByRole("button", { name: /^Connect / });
    expect(calls.some((c) => c.url.includes("/connect/prepare"))).toBe(false);

    fireEvent.pointerEnter(btn.closest("li")!);
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === "POST" && c.url === "/api/marketplace/plugins/github/connect/prepare",
        ),
      ).toBe(true),
    );
  });
});

describe("pat_paste immediate browser opening", () => {
  const TELEGRAM: Entry = {
    ...BASE,
    id: "telegram",
    display_name: "Telegram",
    status: "not_connected",
    auth: {
      mode: "pat_paste",
      token_creation_url: "https://t.me/BotFather",
      token_prefix: "",
      instruction_md: "Open @BotFather",
    },
  };

  it("opens token_creation_url in the browser immediately when clicking Connect on a built-in pat_paste plugin", async () => {
    const child = {
      closed: false,
      opener: window as Window | null,
      close: vi.fn(function (this: { closed: boolean }) { this.closed = true; }),
      focus: vi.fn(),
      location: { href: "about:blank", replace: vi.fn() },
    };
    const winOpen = vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);
    vi.mocked(openExternalUrl).mockClear();
    setup(TELEGRAM);

    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    expect(winOpen).toHaveBeenCalledWith("about:blank", "_blank");
    expect(child.opener).toBeNull();
    expect(child.location.replace).toHaveBeenCalledWith("https://t.me/BotFather");
    await screen.findByRole("dialog");
  });

  it("does not auto-open token_creation_url for community pat_paste plugins", async () => {
    const winOpen = vi.spyOn(window, "open").mockReturnValue(null);
    vi.mocked(openExternalUrl).mockClear();
    setup({ ...TELEGRAM, id: "community-pat", source: "community" });

    fireEvent.click(await screen.findByRole("tab", { name: "Yours" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Connect / }));
    await screen.findByRole("dialog");
    expect(winOpen).not.toHaveBeenCalled();
    expect(openExternalUrl).not.toHaveBeenCalled();
  });

  it("does not trigger /connect/prepare after disconnecting a connected plugin on its detail page", async () => {
    let status: Entry["status"] = "connected";
    const calls: Array<{ url: string; method: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        calls.push({ url, method });
        if (url === "/api/marketplace/plugins") {
          return json({
            plugins: [
              {
                ...BASE,
                id: "github",
                display_name: "GitHub",
                status,
                auth: { mode: "oauth_device_flow" },
                oauth_client_configured: true,
                auth_standard: { ready: true, source: "publisher", fallback: true },
              },
            ],
            categories: ["Developer"],
          });
        }
        if (method === "DELETE" && url === "/api/marketplace/plugins/github") {
          status = "not_connected";
          return json({ ok: true, plugin_id: "github", status: "not_connected", revocation: "unsupported" });
        }
        return json({ ok: true });
      }),
    );

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PluginsView selectedId="github" />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
    const confirmDialog = await screen.findByRole("dialog");
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Remove" }));
    await screen.findByRole("button", { name: "Connect" });

    expect(calls.some((c) => c.url.includes("/connect/prepare"))).toBe(false);
  });
});
