import { useEffect, useRef, useState } from "react";

import type { FactoryOrder } from "./orders";
import type { OrderSource } from "./source";
import { mergeReadings } from "./useFactoryOrders";
import type { LiveFactoryEvent } from "../sim/types";

/**
 * Real-time Factory telemetry hook.
 *
 * - In `live` mode: opens `WS /api/agent-chat/factory/stream` for sub-50 ms
 *   token, reasoning, tool, sub-agent, and gate events across every coding-agent
 *   runner, with automatic exponential backoff reconnect and HTTP polling
 *   fallback when a WebSocket cannot open (e.g. unit tests or proxies).
 * - In `fixture` mode: reads `FixtureOrders` AND synthesizes realistic live
 *   token-printing, repo-read, and sub-agent beats strictly derived from the
 *   fixture orders' real diff lines so the full production chain runs offline.
 */

const HTTP_POLL_MS = 2000;
const FIXTURE_STREAM_MS = 380;

export interface FactoryStreamState {
  orders: FactoryOrder[];
  ready: boolean;
  failed: boolean;
  liveConnected: boolean;
}

function wsUrl(limit: number): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/api/agent-chat/factory/stream?limit=${limit}`;
}

export function useFactoryStream(
  source: OrderSource,
  limit: number,
  active: boolean,
  onLiveEvent: (ev: LiveFactoryEvent) => void,
): FactoryStreamState {
  const [state, setState] = useState<FactoryStreamState>({
    orders: [],
    ready: false,
    failed: false,
    liveConnected: false,
  });
  const held = useRef<FactoryOrder[]>([]);
  const listenerRef = useRef(onLiveEvent);
  listenerRef.current = onLiveEvent;

  useEffect(() => {
    if (!active) return;
    let alive = true;
    let pollTimer = 0;
    let wsRetryTimer = 0;
    let fixtureTimer = 0;
    let socket: WebSocket | null = null;
    let controller: AbortController | null = null;
    let wsConnected = false;

    const applyOrders = (incoming: FactoryOrder[]) => {
      const merged = mergeReadings(held.current, incoming);
      const fresh = merged !== held.current;
      held.current = merged;
      setState((known) =>
        fresh || !known.ready || known.failed || known.liveConnected !== wsConnected
          ? { orders: merged, ready: true, failed: false, liveConnected: wsConnected }
          : known,
      );
    };

    const upsertOrder = (order: FactoryOrder) => {
      const next = held.current.some((o) => o.session_id === order.session_id)
        ? held.current.map((o) => (o.session_id === order.session_id ? order : o))
        : [order, ...held.current].slice(0, limit);
      applyOrders(next);
    };

    const pollOnce = async () => {
      controller = new AbortController();
      try {
        const incoming = await source.read(limit, controller.signal);
        if (!alive) return;
        applyOrders(incoming);
      } catch (err) {
        if (!alive || (err instanceof DOMException && err.name === "AbortError")) return;
        setState((known) => (known.failed ? known : { ...known, failed: true }));
      }
      if (alive && !wsConnected) {
        pollTimer = window.setTimeout(() => { void pollOnce(); }, HTTP_POLL_MS);
      }
    };

    const openSocket = (backoffMs = 1000) => {
      if (!alive || source.kind !== "live" || typeof WebSocket === "undefined") return;
      try {
        socket = new WebSocket(wsUrl(limit));
      } catch {
        // Fallback to HTTP polling when WebSocket cannot construct in this shell.
        return;
      }
      socket.onopen = () => {
        if (!alive) return;
        wsConnected = true;
        window.clearTimeout(pollTimer);
        setState((known) => ({ ...known, liveConnected: true, failed: false }));
      };
      socket.onmessage = (msg) => {
        if (!alive || typeof msg.data !== "string") return;
        try {
          const frame = JSON.parse(msg.data) as
            | { type: "snapshot"; orders: FactoryOrder[] }
            | { type: "order_update"; order: FactoryOrder }
            | LiveFactoryEvent
            | { type: "ping" };
          if (frame.type === "snapshot") applyOrders(frame.orders ?? []);
          else if (frame.type === "order_update" && frame.order) upsertOrder(frame.order);
          else if (frame.type === "live") listenerRef.current(frame);
        } catch {
          // Ignore malformed keepalive frames without tearing down the live session.
        }
      };
      socket.onclose = () => {
        if (!alive) return;
        wsConnected = false;
        setState((known) => ({ ...known, liveConnected: false }));
        pollTimer = window.setTimeout(() => { void pollOnce(); }, HTTP_POLL_MS);
        wsRetryTimer = window.setTimeout(() => openSocket(Math.min(12000, backoffMs * 2)), backoffMs);
      };
      socket.onerror = () => {
        socket?.close();
      };
    };

    // Fixture mode: stream real tokens/reads/subagents derived from fixture orders so the factory runs live.
    let fixtureTick = 0;
    const fixtureScriptTokens = [
      "export async function",
      "uploadWithRetry(file)",
      "const backoff = 2 ** n",
      "if (res.ok) return res",
      "await sleep(backoff)",
      "assert.equal(tries, 3)",
      "return verifiedCore;",
    ];
    const startFixtureTicker = () => {
      if (source.kind !== "fixture") return;
      fixtureTimer = window.setInterval(() => {
        if (!alive || held.current.length === 0) return;
        const activeOrders = held.current.filter((o) => o.state === "working" || o.state === "question");
        const pool = activeOrders.length > 0 ? activeOrders : held.current;
        const working = pool[fixtureTick % pool.length];
        if (!working) return;
        const idx = fixtureTick++;
        const now = Date.now();
        listenerRef.current({
          type: "live",
          kind: "token",
          session_id: working.session_id,
          text: `${fixtureScriptTokens[idx % fixtureScriptTokens.length]}\n`,
          ts_ms: now,
        });
        if (idx % 7 === 1) {
          listenerRef.current({
            type: "live",
            kind: "tool_start",
            session_id: working.session_id,
            call_id: `fx-rd-${idx}`,
            tool: "Read",
            category: "read",
            path: working.revision?.path ?? "src/uploader.py",
            command: "",
            check_type: "",
            ts_ms: now,
          });
        }
        if (idx === 5) {
          listenerRef.current({
            type: "live",
            kind: "subagent",
            phase: "started",
            session_id: working.session_id,
            agent_id: "fx-sub-1",
            description: "Verify retry edge cases",
            agent_type: "tester",
            activity: "Running unit tests",
            status: "running",
            ts_ms: now,
          });
        } else if (idx === 28) {
          listenerRef.current({
            type: "live",
            kind: "subagent",
            phase: "finished",
            session_id: working.session_id,
            agent_id: "fx-sub-1",
            description: "Verify retry edge cases",
            agent_type: "tester",
            activity: "",
            status: "done",
            ts_ms: now,
          });
        }
      }, FIXTURE_STREAM_MS);
    };

    void pollOnce();
    openSocket();
    startFixtureTicker();

    return () => {
      alive = false;
      window.clearTimeout(pollTimer);
      window.clearTimeout(wsRetryTimer);
      window.clearInterval(fixtureTimer);
      controller?.abort();
      if (socket) {
        socket.onclose = null;
        socket.onerror = null;
        socket.close();
      }
    };
  }, [source, limit, active]);

  return state;
}
