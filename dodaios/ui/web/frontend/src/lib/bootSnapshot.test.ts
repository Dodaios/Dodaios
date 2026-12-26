import { describe, expect, it, vi } from "vitest";

import { createBootRequestGate } from "@/lib/bootRequestGate";
import { FRESH_MS, createBootSnapshot, firstScreenReads, partUrl, prefetchBootstrap, snapshotUrl, takeBootstrap } from "@/lib/bootSnapshot";

const ORIGIN = "http://127.0.0.1:47821";

type Sent = { url: string; answer: (body: unknown, status?: number) => void };

function fakeNetwork() {
  const sent: Sent[] = [];
  const native = vi.fn(
    (input: RequestInfo | URL) =>
      new Promise<Response>((resolve) => {
        sent.push({
          url: String(input),
          answer: (body, status = 200) =>
            resolve(new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })),
        });
      }),
  ) as unknown as typeof fetch;
  return { native, sent, urls: () => sent.map((request) => request.url) };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function setup(clock = { now: 1_000 }) {
  const net = fakeNetwork();
  const snapshot = createBootSnapshot(net.native, { now: () => clock.now, wait: () => new Promise(() => undefined) });
  const gate = createBootRequestGate(net.native, ORIGIN, snapshot);
  return { net, snapshot, gate, clock };
}

describe("first-screen snapshot", () => {
  it("asks for every first-screen read in one request beside the shell's bootstrap", () => {
    const url = snapshotUrl(firstScreenReads());
    expect(url.startsWith("/api/ui/first-screen?read=")).toBe(true);
    expect(decodeURIComponent(url)).toContain("read=/api/agent-chat/catalog?surface=jarvis");
    expect(decodeURIComponent(url)).toContain("read=/api/agentic-ide/projects");
  });

  it("collects a part still running on the backend instead of starting the read again", async () => {
    const { net, gate } = setup();
    const first = gate.fetch("/api/agent-chat/catalog?surface=agent");
    const second = gate.fetch("/api/agent-chat/catalog?surface=agent");
    await tick();
    net.sent[0].answer({ snapshot: {}, pending: ["/api/agent-chat/catalog?surface=agent"] });
    await tick();
    await tick();
    expect(net.urls()).toEqual([
      expect.stringMatching(/^\/api\/ui\/first-screen\?read=/),
      partUrl("/api/agent-chat/catalog?surface=agent"),
    ]);
    net.sent[1].answer({ providers: ["slow"] });
    expect(await (await first).json()).toEqual({ providers: ["slow"] });
    expect(await (await second).json()).toEqual({ providers: ["slow"] });
    expect(net.urls()).toHaveLength(2);
  });

  it("sends the read itself when a running part cannot be collected", async () => {
    const { net, gate } = setup();
    const lead = gate.fetch("/api/agent-chat/lead");
    await tick();
    net.sent[0].answer({ snapshot: {}, pending: ["/api/agent-chat/lead"] });
    await tick();
    await tick();
    net.sent[1].answer({}, 404);
    await tick();
    await tick();
    expect(net.urls()[2]).toBe("/api/agent-chat/lead");
    net.sent[2].answer({ id: "lead" });
    expect(await (await lead).json()).toEqual({ id: "lead" });
  });

  it("answers seeded reads from the snapshot and never sends them", async () => {
    const { net, gate } = setup();
    const catalog = gate.fetch("/api/agent-chat/catalog?surface=jarvis");
    const again = gate.fetch("/api/agent-chat/catalog?surface=jarvis");
    const projects = gate.fetch("/api/agentic-ide/projects", { cache: "no-store" });
    await tick();
    // Only the snapshot request left; the three reads wait for it.
    expect(net.urls()).toHaveLength(1);
    expect(net.urls()[0]).toMatch(/^\/api\/ui\/first-screen\?read=/);

    net.sent[0].answer({
      pending: [],
      snapshot: {
        "/api/agent-chat/catalog?surface=jarvis": { providers: ["a"] },
        "/api/agentic-ide/projects": { projects: [], active_workspace_id: null },
      },
    });
    expect(await (await catalog).json()).toEqual({ providers: ["a"] });
    expect(await (await again).json()).toEqual({ providers: ["a"] });
    expect(await (await projects).json()).toEqual({ projects: [], active_workspace_id: null });
    expect(net.urls()).toHaveLength(1);
  });

  it("sends a read the snapshot left out itself", async () => {
    const { net, gate } = setup();
    const lead = gate.fetch("/api/agent-chat/lead");
    await tick();
    net.sent[0].answer({ snapshot: {} });
    await tick();
    await tick();
    expect(net.urls()).toEqual([expect.stringMatching(/^\/api\/ui\/first-screen/), "/api/agent-chat/lead"]);
    net.sent[1].answer({ id: "lead" });
    expect(await (await lead).json()).toEqual({ id: "lead" });
  });

  it("sends every read itself when the snapshot fails", async () => {
    const { net, gate } = setup();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const status = gate.fetch("/api/brain/status");
    await tick();
    net.sent[0].answer({ detail: "unauthorized" }, 401);
    await tick();
    await tick();
    expect(net.urls()[1]).toBe("/api/brain/status");
    net.sent[1].answer({ provider: "x" });
    expect(await (await status).json()).toEqual({ provider: "x" });
    warn.mockRestore();
  });

  it("hands out no copy once the backend had news or the copy is old", async () => {
    const { net, gate, snapshot, clock } = setup();
    void snapshot.load();
    net.sent[0].answer({
      snapshot: {
        "/api/agent-chat/attention": { items: [] },
        "/api/team-threads": { threads: [] },
      },
    });
    await snapshot.load();

    clock.now += FRESH_MS + 1;
    void gate.fetch("/api/team-threads");
    expect(net.urls()).toContain("/api/team-threads");

    clock.now -= FRESH_MS + 1;
    snapshot.drop();
    void gate.fetch("/api/agent-chat/attention");
    expect(net.urls()).toContain("/api/agent-chat/attention");
  });

  it("leaves reads it does not cover to the gate", async () => {
    const { net, gate } = setup();
    void gate.fetch("/api/config", { cache: "no-store", credentials: "same-origin" });
    void gate.fetch("/api/pets");
    expect(net.urls()).toEqual(["/api/config", "/api/pets"]);
  });
});

describe("shell bootstrap prefetch", () => {
  it("hands the prefetched answer to the shell once, and nothing when it was refused", async () => {
    const net = fakeNetwork();
    prefetchBootstrap(net.native);
    expect(net.urls()).toEqual(["/api/ui/bootstrap"]);
    net.sent[0].answer({ appearance: { theme: "light" } });
    const first = await takeBootstrap();
    expect(await first!.json()).toEqual({ appearance: { theme: "light" } });
    expect(await takeBootstrap()).toBeNull();

    prefetchBootstrap(net.native);
    net.sent[1].answer({ detail: "sign in" }, 401);
    expect(await takeBootstrap()).toBeNull();
  });
});
