import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EnvironmentStrip } from "./EnvironmentStrip";

describe("EnvironmentStrip", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("fetches overview and routes new remote thread when a paired remote environment is selected", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith("/api/environments?")) {
        return new Response(
          JSON.stringify({
            environments: [
              {
                id: "local",
                name: "Workstation",
                kind: "local",
                address: "localhost",
                online: true,
                latency_ms: 0,
                version: "6.2.0",
                platform: "windows",
                project_count: 2,
              },
              {
                id: "c_srv",
                name: "Build Box",
                kind: "remote",
                address: "http://10.0.0.5:8080",
                online: true,
                latency_ms: 19,
                version: "6.2.0",
                platform: "linux",
                project_count: 3,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/environments/c_srv/overview") {
        return new Response(
          JSON.stringify({
            env_id: "c_srv",
            name: "Build Box",
            address: "http://10.0.0.5:8080",
            online: true,
            latency_ms: 21,
            projects: [
              { name: "Core", path: "/srv/core" },
              { name: "Web", path: "/srv/web" },
            ],
            project_count: 2,
            error: null,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/environments/c_srv/threads" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            env_id: "c_srv",
            env_name: "Build Box",
            address: "http://10.0.0.5:8080",
            session_id: "s_remote_42",
            cwd: "/srv/core",
            provider: "claude",
            title: "",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    });

    const onSelect = vi.fn();
    const onCreated = vi.fn();
    render(
      <EnvironmentStrip
        selected="c_srv"
        onSelect={onSelect}
        onRemoteThreadCreated={onCreated}
      />,
    );

    const bar = await screen.findByTestId("remote-env-overview-bar");
    expect(bar).toBeTruthy();
    await waitFor(() => {
      expect(bar.textContent).toContain("2 projects");
    });
    expect(screen.getByTestId("remote-env-overview-latency").textContent).toBe("21ms");

    const openLink = screen.getByTestId("remote-env-open-ui") as HTMLAnchorElement;
    expect(openLink.getAttribute("href")).toBe("http://10.0.0.5:8080");
    expect(openLink.getAttribute("target")).toBe("_blank");

    fireEvent.click(screen.getByTestId("remote-env-new-thread"));
    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith(
        expect.objectContaining({ env_id: "c_srv", session_id: "s_remote_42", cwd: "/srv/core" }),
      );
    });
    expect(screen.getByTestId("remote-env-thread-status").textContent).toBe(
      "Remote thread started",
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/environments/c_srv/threads",
      expect.objectContaining({ method: "POST" }),
    );
  });
});
