import { useEffect, useRef, useState } from "react";
import { fill, useT } from "@/i18n";
import { requestPluginFocus } from "@/lib/customConnector";
import { reserveExternalTab } from "@/lib/openExternalTab";
import { useEventStore } from "@/store/events";

/**
 * The sign-in a Connect button runs, shared by the card an agent puts in the
 * chat (ConnectCard) and the notice for a connection that ended
 * (PluginReconnectNotices): start the plugin's own sign-in, then watch until
 * the service reports connected.
 */

const POLL_MS = 2_500;
const GIVE_UP_MS = 10 * 60_000;
const PREWARM_TTL_MS = 60_000;
const prewarmedAt = new Map<string, number>();

export function clearPluginPrewarm(id: string): void {
  prewarmedAt.delete(id);
}

/** Speculatively pre-warm a single plugin's remote OAuth start (DCR / device flow). */
export function prewarmPluginConnect(id: string): void {
  if (!id) return;
  const now = Date.now();
  if (now - (prewarmedAt.get(id) ?? 0) < PREWARM_TTL_MS) return;
  prewarmedAt.set(id, now);
  void fetch(`/api/marketplace/plugins/${encodeURIComponent(id)}/connect/prepare`, {
    method: "POST",
  }).catch(() => undefined);
}

/** Speculatively pre-warm a list of plugins in one batched request. */
export function prewarmPluginConnectBatch(ids: readonly string[]): void {
  const now = Date.now();
  const pending: string[] = [];
  for (const id of ids) {
    if (!id || now - (prewarmedAt.get(id) ?? 0) < PREWARM_TTL_MS) continue;
    prewarmedAt.set(id, now);
    pending.push(id);
  }
  if (pending.length === 0) return;
  void fetch("/api/marketplace/plugins/connect/prepare-batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ plugin_ids: pending }),
  }).catch(() => undefined);
}

export type SignInPhase =
  | { kind: "idle" }
  | { kind: "waiting"; code?: string; verifyUrl?: string }
  | { kind: "failed"; message: string };

export async function postJson(url: string, body?: unknown): Promise<Record<string, unknown>> {
  const res = await fetch(url, {
    method: "POST",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok) throw new Error(String(data.error_code ?? data.detail ?? `HTTP ${res.status}`));
  return data;
}

export async function pluginConnected(id: string): Promise<boolean> {
  const res = await fetch("/api/marketplace/plugins");
  if (!res.ok) return false;
  const data = (await res.json()) as { plugins?: { id: string; status?: string }[] };
  return (data.plugins ?? []).some((p) => p.id === id && p.status === "connected");
}

export function useSignIn(label: string, onConnected: () => void | Promise<void>) {
  const t = useT();
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const [phase, setPhase] = useState<SignInPhase>({ kind: "idle" });
  const stopRef = useRef<() => void>(() => {});
  const connectedRef = useRef(onConnected);

  useEffect(() => {
    connectedRef.current = onConnected;
  });
  useEffect(() => () => stopRef.current(), []);

  const stop = () => stopRef.current();

  /** Watch until the service is connected, then say so once. */
  const watch = (check: () => Promise<boolean>) => {
    stopRef.current();
    let alive = true;
    const started = Date.now();
    const tick = async () => {
      if (!alive) return;
      try {
        if (await check()) {
          alive = false;
          await connectedRef.current();
          return;
        }
      } catch {
        // A failed check is retried on the next tick.
      }
      if (!alive) return;
      if (Date.now() - started > GIVE_UP_MS) {
        alive = false;
        setPhase({ kind: "failed", message: t("connect_card.timeout") });
        return;
      }
      timer = window.setTimeout(() => void tick(), POLL_MS);
    };
    let timer = window.setTimeout(() => void tick(), POLL_MS);
    stopRef.current = () => {
      alive = false;
      window.clearTimeout(timer);
    };
  };

  const connectPlugin = async (id: string) => {
    clearPluginPrewarm(id);
    const pendingTab = reserveExternalTab();
    try {
      let flow: Record<string, unknown>;
      try {
        flow = await postJson(`/api/marketplace/plugins/${encodeURIComponent(id)}/connect/start`);
      } catch {
        pendingTab.cancel();
        // Token paste, an instance address or a pending client: the Plugins page
        // has the full dialog. The card keeps watching for the connection.
        requestPluginFocus(id);
        setActiveSection("plugins");
        setPhase({ kind: "waiting" });
        watch(() => pluginConnected(id));
        return;
      }
      const flowId = String(flow.flow_id ?? "");
      if (flow.kind === "device_flow") {
        const verifyUrl = String(flow.verification_uri_complete ?? flow.verification_uri ?? flow.open_url ?? "");
        setPhase({ kind: "waiting", code: String(flow.user_code ?? ""), verifyUrl });
        if (verifyUrl) await pendingTab.open(verifyUrl);
        else pendingTab.cancel();
      } else {
        const openUrl = flow.open_url ? String(flow.open_url) : "";
        setPhase({ kind: "waiting", verifyUrl: openUrl || undefined });
        if (openUrl) await pendingTab.open(openUrl);
        else pendingTab.cancel();
      }
      if (flow.kind === "local" || !flowId) {
        watch(() => pluginConnected(id));
        return;
      }
      watch(async () => {
        const res = await fetch(
          `/api/marketplace/plugins/${encodeURIComponent(id)}/connect/poll/${encodeURIComponent(flowId)}`,
        );
        if (res.status === 404) return pluginConnected(id);
        const data = (await res.json()) as { state?: string; error?: string };
        if (data.state === "error") {
          stopRef.current();
          setPhase({ kind: "failed", message: fill(t("connect_card.failed"), { label }) });
          return false;
        }
        return data.state === "connected";
      });
    } finally {
      pendingTab.cancel();
    }
  };

  /** Run one sign-in; whatever it throws ends as the card's "try again" line. */
  const start = (run: () => Promise<void>) => {
    setPhase({ kind: "waiting" });
    run().catch(() => setPhase({ kind: "failed", message: fill(t("connect_card.failed"), { label }) }));
  };

  return { phase, setPhase, watch, stop, connectPlugin, start };
}
