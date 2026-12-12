import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RemoteTunnelCard } from "./RemoteTunnelCard";

afterEach(() => vi.restoreAllMocks());

describe("RemoteTunnelCard", () => {
  it("shows install hint when neither cloudflared nor tailscale is installed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          running: false,
          provider: null,
          public_url: null,
          local_port: 8765,
          available_providers: { cloudflared: false, tailscale_funnel: false },
          error: null,
        }),
      }),
    );

    render(<RemoteTunnelCard />);

    await waitFor(() => {
      expect(screen.getByTestId("remote-tunnel-install-hint")).toBeTruthy();
    });
    expect(screen.getByTestId("remote-tunnel-start-btn").hasAttribute("disabled")).toBe(true);
  });

  it("starts and stops a cloudflared tunnel and displays the clickable HTTPS URL", async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, opts?: RequestInit) => {
      if (url === "/api/remote-tunnel/start" && opts?.method === "POST") {
        return {
          ok: true,
          json: async () => ({
            running: true,
            provider: "cloudflared",
            public_url: "https://demo-123.trycloudflare.com",
            local_port: 8765,
            available_providers: { cloudflared: true, tailscale_funnel: false },
            error: null,
          }),
        };
      }
      if (url === "/api/remote-tunnel/stop" && opts?.method === "POST") {
        return {
          ok: true,
          json: async () => ({
            running: false,
            provider: null,
            public_url: null,
            local_port: 8765,
            available_providers: { cloudflared: true, tailscale_funnel: false },
            error: null,
          }),
        };
      }
      return {
        ok: true,
        json: async () => ({
          running: false,
          provider: null,
          public_url: null,
          local_port: 8765,
          available_providers: { cloudflared: true, tailscale_funnel: false },
          error: null,
        }),
      };
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<RemoteTunnelCard />);

    const startBtn = await waitFor(() => {
      const btn = screen.getByTestId("remote-tunnel-start-btn");
      expect(btn.hasAttribute("disabled")).toBe(false);
      return btn;
    });
    fireEvent.click(startBtn);

    await waitFor(() => {
      const link = screen.getByRole("link", { name: "https://demo-123.trycloudflare.com" });
      expect(link.getAttribute("href")).toBe("https://demo-123.trycloudflare.com");
    });

    expect(fetchMock).toHaveBeenCalledWith("/api/remote-tunnel/start", expect.objectContaining({
      body: JSON.stringify({ provider: "cloudflared" }),
    }));
    fireEvent.click(screen.getByTestId("remote-tunnel-stop-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("remote-tunnel-start-btn")).toBeTruthy();
    });
  });
  it("keeps Stop available when the provider cannot confirm shutdown", async () => {
    const status = { running: true, public_url: "https://example.test", local_port: 8765,
      provider: "tailscale_funnel", available_providers: { tailscale_funnel: true, cloudflared: false } };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url.endsWith("/stop")
      ? Response.json({ ...status, error: "Could not confirm shutdown" }, { status: 502 })
      : Response.json(status)));
    render(<RemoteTunnelCard />);
    fireEvent.click(await screen.findByTestId("remote-tunnel-stop-btn"));
    await waitFor(() => expect(screen.getByTestId("remote-tunnel-error").textContent).toContain("Could not confirm shutdown"));
    expect(screen.getByTestId("remote-tunnel-stop-btn").hasAttribute("disabled")).toBe(false);
  });
});
