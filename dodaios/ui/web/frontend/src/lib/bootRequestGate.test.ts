import { describe, expect, it, vi } from "vitest";

import { createBootRequestGate, installBootRequestGate, isFirstScreenRead } from "@/lib/bootRequestGate";

const ORIGIN = "http://127.0.0.1:47821";

type Pending = { url: string; init: RequestInit | undefined; answer: (body?: string) => void; fail: (reason: unknown) => void };

function fakeNetwork() {
  const sent: Pending[] = [];
  const native = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    new Promise<Response>((resolve, reject) => {
      sent.push({
        url: String(input),
        init,
        answer: (body = "{}") => resolve(new Response(body, { status: 200 })),
        fail: reject,
      });
    }),
  ) as unknown as typeof fetch;
  return { native, sent, urls: () => sent.map((request) => request.url) };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("boot request gate", () => {
  it("knows the reads the first screen is drawn from", () => {
    expect(isFirstScreenRead("/api/config")).toBe(true);
    expect(isFirstScreenRead("/api/ui/bootstrap")).toBe(true);
    expect(isFirstScreenRead("/api/agent-chat/sessions")).toBe(true);
    expect(isFirstScreenRead("/api/agent-chat/lead")).toBe(true);
    expect(isFirstScreenRead("/api/agentic-ide/projects")).toBe(true);
    expect(isFirstScreenRead("/api/agentic-ide/workspaces")).toBe(true);
    // One badge read per sidebar row is not what the first screen is drawn from.
    expect(isFirstScreenRead("/api/agentic-ide/git/thread-status")).toBe(false);
    expect(isFirstScreenRead("/api/agentic-ide/git/session-status")).toBe(false);
    expect(isFirstScreenRead("/api/agent-chat/provider-health")).toBe(false);
    expect(isFirstScreenRead("/api/agent-chat/lead/files")).toBe(false);
    expect(isFirstScreenRead("/api/pets")).toBe(false);
    expect(isFirstScreenRead("/api/settings/keybindings")).toBe(false);
  });

  it("sends first-screen reads at once and lets the others through two at a time", async () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    void gate.fetch("/api/ui/bootstrap");
    for (const path of ["/api/pets", "/api/profile", "/api/skills", "/api/soul"]) void gate.fetch(path);
    void gate.fetch("/api/agent-chat/sessions?limit=500&surface=agent");

    expect(net.urls()).toEqual([
      "/api/ui/bootstrap",
      "/api/pets",
      "/api/profile",
      "/api/agent-chat/sessions?limit=500&surface=agent",
    ]);
    expect(gate.waiting()).toBe(2);

    net.sent[1].answer();
    await tick();
    expect(net.urls()).toContain("/api/skills");
    expect(gate.waiting()).toBe(1);
  });

  it("sends selected children and known launches past the boot backlog, leaving the full scan queued", () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    for (const url of ["/api/config", "/api/pets", "/api/profile"]) void gate.fetch(url);
    const path = "/api/agent-chat/sessions/main/subagents";
    void gate.fetch(path + "?summary=true");
    void gate.fetch(path + "?thread_id=one");
    void gate.fetch(path + "?summary=true&known=one%2Ctwo");
    expect(net.urls().slice(3)).toEqual([path + "?thread_id=one", path + "?summary=true&known=one%2Ctwo"]);
    expect(gate.waiting()).toBe(1);
  });

  it("opens six turns once no first-screen read is in flight", async () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    void gate.fetch("/api/config");
    for (let index = 0; index < 8; index += 1) void gate.fetch(`/api/other/${index}`);
    expect(net.sent).toHaveLength(3);
    net.sent[0].answer();
    await tick();
    expect(net.sent).toHaveLength(7);
    expect(gate.waiting()).toBe(2);
  });

  it("sends a read already in flight once and gives every asker its own readable answer", async () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    const first = gate.fetch("/api/agent-chat/lead");
    const second = gate.fetch("/api/agent-chat/lead");
    const third = gate.fetch(new URL("/api/agent-chat/lead", ORIGIN));
    expect(net.sent).toHaveLength(1);
    net.sent[0].answer('{"id":"lead"}');
    const bodies = await Promise.all([first, second, third].map(async (answer) => (await answer).json()));
    expect(bodies).toEqual([{ id: "lead" }, { id: "lead" }, { id: "lead" }]);

    void gate.fetch("/api/agent-chat/lead");
    expect(net.sent).toHaveLength(2);
  });

  it("keeps reads apart that differ in cache mode", () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    void gate.fetch("/api/health");
    void gate.fetch("/api/health", { cache: "no-store" });
    expect(net.sent).toHaveLength(2);
  });

  it("passes writes, own headers, Request objects and other origins straight through", () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    void gate.fetch("/api/config");
    void gate.fetch("/api/pets", { method: "POST" });
    void gate.fetch("/api/pets", { headers: { "X-Test": "1" } });
    void gate.fetch(new Request(`${ORIGIN}/api/pets`));
    void gate.fetch("https://example.com/api/pets");
    void gate.fetch("/assets/chunk.js");
    expect(net.sent).toHaveLength(6);
    expect(gate.waiting()).toBe(0);
  });

  it("ends a read for the asker whose signal fires and for nobody else", async () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    const controller = new AbortController();
    const gone = gate.fetch("/api/agent-chat/lead", { signal: controller.signal });
    const staying = gate.fetch("/api/agent-chat/lead");
    controller.abort();
    await expect(gone).rejects.toMatchObject({ name: "AbortError" });
    expect(net.sent[0].init?.signal).toBeUndefined();
    net.sent[0].answer();
    expect((await staying).status).toBe(200);

    const before = new AbortController();
    before.abort();
    await expect(gate.fetch("/api/pets", { signal: before.signal })).rejects.toMatchObject({ name: "AbortError" });
  });

  it("hands a failure to every asker and gives the turn to the next read", async () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    void gate.fetch("/api/config");
    const a = gate.fetch("/api/pets");
    const b = gate.fetch("/api/pets");
    void gate.fetch("/api/profile").catch(() => undefined);
    void gate.fetch("/api/skills").catch(() => undefined);
    expect(gate.waiting()).toBe(1);
    net.sent[1].fail(new TypeError("Failed to fetch"));
    await expect(a).rejects.toBeInstanceOf(TypeError);
    await expect(b).rejects.toBeInstanceOf(TypeError);
    expect(gate.waiting()).toBe(0);
  });

  it("releases everything waiting when it closes and gates nothing afterwards", () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    void gate.fetch("/api/config");
    for (let index = 0; index < 5; index += 1) void gate.fetch(`/api/other/${index}`);
    expect(gate.waiting()).toBe(3);
    gate.close();
    expect(gate.waiting()).toBe(0);
    void gate.fetch("/api/pets");
    void gate.fetch("/api/pets");
    expect(net.sent).toHaveLength(8);
  });

  it("gives the window its own fetch back after the boot window", () => {
    vi.useFakeTimers();
    try {
      const net = fakeNetwork();
      const target = {
        fetch: net.native,
        location: { origin: ORIGIN },
        setTimeout: (run: () => void, ms: number) => setTimeout(run, ms),
      } as unknown as Window & typeof globalThis;
      installBootRequestGate(target);
      // The shell's bootstrap leaves first, before anything asks.
      expect(net.urls()).toEqual(["/api/ui/bootstrap"]);
      const gated = target.fetch;
      expect(gated).not.toBe(net.native);
      void target.fetch("/api/config");
      void target.fetch("/api/pets");
      void target.fetch("/api/profile");
      void target.fetch("/api/skills");
      expect(net.sent).toHaveLength(4);
      vi.advanceTimersByTime(6_000);
      expect(net.sent).toHaveLength(5);
      void target.fetch("/api/pets", {});
      expect(net.sent).toHaveLength(6);
      expect(target.fetch).not.toBe(gated);
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops gating at the person's first click or key press", () => {
    for (const kind of ["pointerdown", "keydown"]) {
      const net = fakeNetwork();
      const listeners = new Map<string, () => void>();
      const target = {
        fetch: net.native,
        location: { origin: ORIGIN },
        setTimeout: () => 0,
        addEventListener: (name: string, run: () => void, options: AddEventListenerOptions) => {
          expect(options).toMatchObject({ capture: true, once: true });
          listeners.set(name, run);
        },
      } as unknown as Window & typeof globalThis;
      installBootRequestGate(target);
      const gated = target.fetch;
      void target.fetch("/api/config");
      for (const path of ["/api/pets", "/api/profile", "/api/skills", "/api/nodes", "/api/soul"]) {
        void target.fetch(path);
      }
      // The prefetched bootstrap, the first-screen read and two of the five
      // others; three wait their turn.
      expect(net.sent).toHaveLength(4);

      listeners.get(kind)!();

      // Everything that waited is on its way, and what the click asks for is not queued.
      expect(net.sent).toHaveLength(7);
      void target.fetch("/api/settings/keybindings");
      void target.fetch("/api/costs");
      void target.fetch("/api/update/status");
      expect(net.sent).toHaveLength(10);
      expect(target.fetch).not.toBe(gated);
    }
  });

  it("keeps the badge reads of the sidebar from holding the other reads at two at a time", async () => {
    const net = fakeNetwork();
    const gate = createBootRequestGate(net.native, ORIGIN);
    for (let row = 0; row < 10; row += 1) {
      void gate.fetch(`/api/agentic-ide/git/thread-status?session_id=s${row}&instant=1`);
    }
    for (const path of ["/api/pets", "/api/profile", "/api/skills"]) void gate.fetch(path);
    await tick();

    // No first-screen read is in flight, so six reads go at once, in the order asked.
    expect(net.sent).toHaveLength(6);
    expect(net.urls().every((url) => url.includes("thread-status"))).toBe(true);
    expect(gate.waiting()).toBe(7);
  });
});

