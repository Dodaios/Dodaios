/**
 * Repeatable frontend resource-usage benchmark for Dodaios.
 *
 * Measures:
 * 1. Global WS event fan-out: selector evaluations, React re-renders of
 *    globally-mounted voice/conversation consumers, and dispatch wall time
 *    across 1,000 non-voice bus events.
 * 2. useSubAgentStore no-op clone storms & memory growth over 1,000 events.
 * 3. Idle/paused window polling wakeups across useHistoryPolling and
 *    usePaneRecapsStore while window is blurred/paused.
 *
 * Run via:
 *   npx vitest run src/__tests__/resourceProfile.test.tsx
 */
import fs from "node:fs";
import path from "node:path";
import { act, render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useEventStore } from "@/store/events";
import { useSubAgentStore } from "@/store/dodaiosAgents";
import { useConversations } from "@/hooks/useConversations";
import { useVoiceMode } from "@/hooks/useVoiceMode";
import { useHistoryPolling } from "@/hooks/useHistoryPolling";
import { usePaneRecapPoll, usePaneRecapsStore } from "@/store/paneRecaps";
import { resetWindowActivityForTests } from "@/lib/windowActivity";

function median(values: number[]): number {
  if (values.length === 0) return 0;
  const s = [...values].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)];
}

function p95(values: number[]): number {
  if (values.length === 0) return 0;
  const s = [...values].sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.round(0.95 * (s.length - 1)))];
}

describe("frontend resource profile", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    resetWindowActivityForTests();
    useEventStore.setState({ events: [], messages: [], toasts: [] });
    useSubAgentStore.getState().clear();
  });

  it("captures repeatable metrics", async () => {
    const metrics: Record<string, unknown> = {};

    // 1. Global WS event storm: mount components using useVoiceMode + useConversations
    //    and push 600 unrelated bus events (e.g. TerminalOutput / ActionProposed).
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/voice/mode")) {
          return new Response(
            JSON.stringify({
              mode: "realtime",
              provider: "gemini-live",
              realtime_available: true,
              transitioning: false,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ conversations: [], terminals: [], workspace_id: "ws-1" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }),
    );

    let voiceModeRenders = 0;
    let conversationsRenders = 0;

    function VoiceModeProbe() {
      voiceModeRenders += 1;
      useVoiceMode();
      return null;
    }

    function ConversationsProbe() {
      conversationsRenders += 1;
      useConversations({ poll: false });
      return null;
    }

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
      <QueryClientProvider client={qc}>
        <VoiceModeProbe />
        <ConversationsProbe />
      </QueryClientProvider>,
    );
    await act(async () => {
      await Promise.resolve();
    });

    const baseVoiceRenders = voiceModeRenders;
    const baseConvRenders = conversationsRenders;
    // Simulate realistic WebSocket message arrival (separate turns, not one batched act)
    // after pre-filling the 500-event ring buffer.
    const push = useEventStore.getState().pushEvent;
    await act(async () => {
      for (let i = 0; i < 500; i += 1) {
        push({
          id: `seed-${i}`,
          name: "TerminalOutput",
          layer: "ui.web.terminal",
          ts: Date.now(),
          trace_id: `seed-${i}`,
          payload: { terminal_id: "t1", data: `seed ${i}\n` },
        });
      }
    });
    const afterSeedVoiceRenders = voiceModeRenders;
    const afterSeedConvRenders = conversationsRenders;
    const eventCount = 100;
    const perEventMs: number[] = [];
    const t0 = performance.now();
    for (let i = 0; i < eventCount; i += 1) {
      const s = performance.now();
      await act(async () => {
        push({
          id: `evt-${i}`,
          name: "TerminalOutput",
          layer: "ui.web.terminal",
          ts: Date.now(),
          trace_id: `trace-${i}`,
          payload: { terminal_id: "t1", data: `chunk ${i}\n` },
        });
      });
      perEventMs.push(performance.now() - s);
    }
    const wsWallMs = performance.now() - t0;
    metrics.ws_event_storm = {
      events: eventCount,
      voice_mode_rerenders: voiceModeRenders - afterSeedVoiceRenders,
      conversations_rerenders: conversationsRenders - afterSeedConvRenders,
      seed_voice_rerenders: afterSeedVoiceRenders - baseVoiceRenders,
      seed_conv_rerenders: afterSeedConvRenders - baseConvRenders,
      wall_ms: Number(wsWallMs.toFixed(2)),
      p50_us: Number((median(perEventMs) * 1000).toFixed(1)),
      p95_us: Number((p95(perEventMs) * 1000).toFixed(1)),
    };
    view.unmount();

    // 2. useSubAgentStore no-op clones & unbounded growth
    let subAgentNotifications = 0;
    const unsubSub = useSubAgentStore.subscribe(() => {
      subAgentNotifications += 1;
    });
    const tSub0 = performance.now();
    // 500 unmatched BrainTurnStarted / ToolCallStarted no-op events
    for (let i = 0; i < 500; i += 1) {
      useSubAgentStore
        .getState()
        .ingestEvent("BrainTurnStarted", `orphan-${i}`, i * 1_000_000, {});
    }
    const noopNotifications = subAgentNotifications;
    // 300 completed sub-agent tasks that age out
    const realNow = Date.now;
    let fakeNow = realNow();
    vi.spyOn(Date, "now").mockImplementation(() => fakeNow);
    for (let i = 0; i < 300; i += 1) {
      const tid = `agent-${i}`;
      useSubAgentStore
        .getState()
        .ingestEvent("JarvisAgentTaskStarted", tid, i * 1_000_000, { provider: "p", model: "m" });
      useSubAgentStore
        .getState()
        .ingestEvent("JarvisAgentTaskCompleted", tid, (i + 1) * 1_000_000, { success: true });
      fakeNow += 1000;
    }
    const retainedNodes = Object.keys(useSubAgentStore.getState().subAgents).length;
    const subWallMs = performance.now() - tSub0;
    unsubSub();
    metrics.sub_agent_store = {
      noop_events: 500,
      noop_store_notifications: noopNotifications,
      completed_tasks_ingested: 300,
      retained_nodes_after_300s: retainedNodes,
      wall_ms: Number(subWallMs.toFixed(2)),
    };

    // 3. Paused-window idle polling wakeups (30s simulated while blurred/paused)
    vi.useFakeTimers();
    let historyCalls = 0;
    const readHistory = async () => {
      historyCalls += 1;
    };
    let recapStoreNotifications = 0;
    const unsubRecaps = usePaneRecapsStore.subscribe(() => {
      recapStoreNotifications += 1;
    });

    function PollProbe() {
      useHistoryPolling(readHistory, true);
      usePaneRecapPoll();
      return null;
    }

    useEventStore.setState({ activeSection: "agentic-ide" });
    const pollView = render(<PollProbe />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    // Blur window and let the 2s blur grace elapse -> window is now paused.
    window.dispatchEvent(new Event("blur"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });
    const historyBeforePause = historyCalls;
    const recapsBeforePause = recapStoreNotifications;

    // Advance 30 seconds while window is blurred/paused.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    metrics.paused_window_polling_30s = {
      history_polls_while_paused: historyCalls - historyBeforePause,
      recap_store_updates_while_paused: recapStoreNotifications - recapsBeforePause,
    };
    // Resume on focus: history polling resumes promptly once unpaused
    // (jitteredDelay(0, 250, 250) schedules within 250ms).
    window.dispatchEvent(new Event("focus"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(350);
    });
    const historyAfterResume = historyCalls - historyBeforePause;
    pollView.unmount();
    unsubRecaps();

    console.log("FRONTEND_PROFILE_JSON=" + JSON.stringify(metrics, null, 2));
    const outPath = process.env.FRONTEND_PROFILE_OUT;
    if (outPath) {
      fs.mkdirSync(path.dirname(outPath), { recursive: true });
      fs.writeFileSync(outPath, JSON.stringify(metrics, null, 2) + "\n", "utf8");
    }

    // Regression assertions for the resource optimizations.
    expect(voiceModeRenders - afterSeedVoiceRenders).toBe(0);
    expect(conversationsRenders - afterSeedConvRenders).toBe(0);
    expect(noopNotifications).toBe(0);
    expect(retainedNodes).toBeLessThanOrEqual(100);
    expect(
      (metrics.paused_window_polling_30s as { history_polls_while_paused: number })
        .history_polls_while_paused,
    ).toBe(0);
    expect(
      (metrics.paused_window_polling_30s as { recap_store_updates_while_paused: number })
        .recap_store_updates_while_paused,
    ).toBe(0);
    expect(historyAfterResume).toBeGreaterThanOrEqual(1);
  });

  it("updates targeted event slots only on matching events and resets on clearEvents", () => {
    const push = useEventStore.getState().pushEvent;
    expect(useEventStore.getState().lastVoiceRuntimeEvent).toBeNull();
    expect(useEventStore.getState().lastVoiceSessionEvent).toBeNull();
    expect(useEventStore.getState().lastAppshotTakenEvent).toBeNull();

    push({
      id: "e1",
      name: "TerminalOutput",
      layer: "ui.web.terminal",
      ts: 1,
      trace_id: "t1",
      payload: { data: "hi" },
    });
    expect(useEventStore.getState().lastVoiceRuntimeEvent).toBeNull();
    expect(useEventStore.getState().lastVoiceSessionEvent).toBeNull();
    expect(useEventStore.getState().lastAppshotTakenEvent).toBeNull();

    push({
      id: "e2",
      name: "RealtimeSessionReady",
      layer: "voice",
      ts: 2,
      trace_id: "t2",
      payload: { provider: "gemini-live" },
    });
    expect(useEventStore.getState().lastVoiceRuntimeEvent?.id).toBe("e2");
    expect(useEventStore.getState().lastVoiceSessionEvent).toBeNull();

    push({
      id: "e3",
      name: "VoiceSessionStarted",
      layer: "session",
      ts: 3,
      trace_id: "t3",
      payload: { session_id: "s1" },
    });
    expect(useEventStore.getState().lastVoiceSessionEvent?.id).toBe("e3");
    expect(useEventStore.getState().lastVoiceRuntimeEvent?.id).toBe("e3");

    push({
      id: "e4",
      name: "AppshotTaken",
      layer: "appshot",
      ts: 4,
      trace_id: "t4",
      payload: { id: "a1" },
    });
    expect(useEventStore.getState().lastAppshotTakenEvent?.id).toBe("e4");

    useEventStore.getState().clearEvents();
    expect(useEventStore.getState().lastVoiceRuntimeEvent).toBeNull();
    expect(useEventStore.getState().lastVoiceSessionEvent).toBeNull();
    expect(useEventStore.getState().lastAppshotTakenEvent).toBeNull();
  });

  it("skips redundant paneRecaps store writes when payloads are identical", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            workspace_id: "ws-eq",
            terminals: [{ name: "T1", recap: "Build", source: "cli_title" }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    usePaneRecapsStore.setState({ workspaceId: null, byName: {}, byWorkspace: {} });
    let notifications = 0;
    const unsub = usePaneRecapsStore.subscribe(() => {
      notifications += 1;
    });
    await usePaneRecapsStore.getState().load("ws-eq");
    const firstByName = usePaneRecapsStore.getState().byName;
    expect(notifications).toBe(1);

    await usePaneRecapsStore.getState().load("ws-eq");
    expect(notifications).toBe(1);
    expect(usePaneRecapsStore.getState().byName).toBe(firstByName);
    unsub();
  });
});
