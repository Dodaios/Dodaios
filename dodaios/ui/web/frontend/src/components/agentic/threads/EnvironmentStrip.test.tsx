import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { loadLocaleChunk } from "@/i18n";
import { openExternalUrl } from "@/lib/openExternal";
import { EnvironmentStrip } from "./EnvironmentStrip";

vi.mock("@/lib/openExternal", () => ({ openExternalUrl: vi.fn(async () => true) }));

const host = { id: "c1", name: "Build box", transport: "ssh", enabled: true, kind: "remote", online: true, address: "builder" };
const server = { ...host, id: "s1", name: "Studio", transport: "paired", address: "https://example.test" };
const projects = [{ name: "Core", path: "/core", id: "p1" }, { name: "Web", path: "/web", id: "p2" }];
const ticket = "https://example.test/api/computers/pairing/enter#one-time";
function routes() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.startsWith("/api/environments?")) return Response.json({ environments: [host, server] });
    const env_id = url.split("/")[3];
    if (url.endsWith("/overview")) return Response.json({ env_id, online: true, latency_ms: 21, projects, project_count: 2, threads: [{ id: "session", project_id: "p1", title: "Review" }] });
    if (url.endsWith("/threads")) return Response.json({ env_id, ...JSON.parse(String(init?.body)), url: env_id === "s1" ? ticket : undefined });
    return new Response(null, { status: 404 });
  });
}

describe("EnvironmentStrip", () => {
  beforeEach(async () => { await loadLocaleChunk("computers", "en"); });
  afterEach(() => { cleanup(); vi.clearAllMocks(); vi.restoreAllMocks(); });

  it("uses the chosen SSH project and never opens an SSH address as a website", async () => {
    const api = routes();
    const onCreated = vi.fn();
    render(<EnvironmentStrip selected="c1" onSelect={vi.fn()} onRemoteThreadCreated={onCreated} />);
    fireEvent.click(await screen.findByRole("combobox"));
    fireEvent.click(await screen.findByRole("option", { name: /Web/ }));
    expect(screen.getByTestId("remote-env-overview-latency").textContent).toBe("21ms");
    expect(screen.queryByTestId("remote-env-open-ui")).toBeNull();
    fireEvent.click(screen.getByTestId("remote-env-new-thread"));
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ env_id: "c1", project_id: "p2" })));
    expect(api).toHaveBeenCalledWith("/api/environments/c1/threads", expect.objectContaining({ method: "POST" }));
    expect(openExternalUrl).not.toHaveBeenCalled();
  });

  it("opens a one-time link in the paired server's own UI", async () => {
    routes();
    const onCreated = vi.fn();
    render(<EnvironmentStrip selected="s1" onSelect={vi.fn()} onRemoteThreadCreated={onCreated} />);
    await screen.findByRole("combobox");
    expect(screen.getByTestId("remote-env-overview-bar").textContent).toContain("2 projects");
    fireEvent.click(screen.getByTestId("remote-env-new-thread"));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith(ticket));
    expect(onCreated).not.toHaveBeenCalled();
  });

  it("opens a recent thread only under its owning project", async () => {
    const api = routes();
    render(<EnvironmentStrip selected="s1" onSelect={vi.fn()} />);
    fireEvent.click(await screen.findByText("Review"));
    await waitFor(() => expect(openExternalUrl).toHaveBeenCalledWith(ticket));
    const call = api.mock.calls.find(([url]) => String(url).endsWith("/threads"));
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ project_id: "p1", session_id: "session" });
    fireEvent.click(await screen.findByRole("combobox"));
    fireEvent.click(await screen.findByRole("option", { name: /Web/ }));
    expect(screen.queryByText("Review")).toBeNull();
  });

  it("discards a late reply from the previously selected computer", async () => {
    const api = routes();
    const onCreated = vi.fn();
    const props = { onSelect: vi.fn(), onRemoteThreadCreated: onCreated };
    const view = render(<EnvironmentStrip selected="c1" {...props} />);
    await screen.findByRole("combobox");
    let finish!: (value: Response) => void;
    api.mockImplementationOnce(() => new Promise<Response>((resolve) => { finish = resolve; }));
    fireEvent.click(screen.getByTestId("remote-env-new-thread"));
    view.rerender(<EnvironmentStrip selected="s1" {...props} />);
    await screen.findByRole("combobox");
    finish(Response.json({ env_id: "c1", project_id: "p1" }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(onCreated).not.toHaveBeenCalled();
  });

  it("hides the switcher for local-only installations", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(Response.json({ environments: [] }));
    const view = render(<EnvironmentStrip selected="all" onSelect={vi.fn()} />);
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce());
    expect(view.container.textContent).toBe("");
  });
});
