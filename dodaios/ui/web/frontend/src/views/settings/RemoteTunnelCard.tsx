import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Copy, ExternalLink, Globe, Loader2, Play, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useEventStore } from "@/store/events";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import {
  SettingsCard,
  SettingsNote,
  SettingsRow,
  SettingsSection,
} from "@/views/settings/SettingsLayout";

export type TunnelProvider = "cloudflared" | "tailscale_funnel";

export interface RemoteTunnelStatus {
  running: boolean;
  provider: TunnelProvider | null;
  public_url: string | null;
  local_port: number;
  available_providers: {
    cloudflared: boolean;
    tailscale_funnel: boolean;
  };
  error: string | null;
}

const PROVIDERS: ReadonlyArray<{
  id: TunnelProvider;
  labelKey: string;
}> = [
  { id: "cloudflared", labelKey: "settings_view.remote_tunnel.provider_cloudflared" },
  { id: "tailscale_funnel", labelKey: "settings_view.remote_tunnel.provider_tailscale" },
];

function inferLocalPort(fallback: number): number {
  if (typeof window !== "undefined" && window.location?.port) {
    const parsed = Number(window.location.port);
    if (Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535) {
      return parsed;
    }
  }
  return fallback;
}

/**
 * Zero-config Remote Access card (Cloudflare Tunnel / Tailscale Funnel).
 * Inspired by T3 Connect's remote access UX, with vendor-neutral local CLIs.
 */
export function RemoteTunnelCard() {
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);

  const generation = useRef(0);
  const [status, setStatus] = useState<RemoteTunnelStatus | null>(null);
  const [selectedProvider, setSelectedProvider] = useState<TunnelProvider>("cloudflared");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);

  const applyStatus = useCallback((next: RemoteTunnelStatus) => {
    if (!next?.available_providers) {
      throw new Error(t("common.error"));
    }
    setStatus(next);
    if (next.running && next.provider) {
      setSelectedProvider(next.provider);
      return;
    }
    setSelectedProvider((prev) => {
      if (next.available_providers[prev]) return prev;
      if (next.available_providers.cloudflared) return "cloudflared";
      if (next.available_providers.tailscale_funnel) return "tailscale_funnel";
      return prev;
    });
  }, [t]);

  const fetchStatus = useCallback(async () => {
    const token = ++generation.current;
    try {
      const res = await fetch("/api/remote-tunnel/status");
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = (await res.json()) as RemoteTunnelStatus;
      if (generation.current !== token) return;
      applyStatus(data);
      setRequestError(null);
    } catch (e) {
      if (generation.current === token) setRequestError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [applyStatus]);

  useEffect(() => {
    void fetchStatus();
    return () => { generation.current++; };
  }, [fetchStatus]);
  useEffect(() => {
    if (!status?.running || busy) return;
    const timer = window.setTimeout(() => void fetchStatus(), status.public_url ? 15000 : 2000);
    return () => window.clearTimeout(timer);
  }, [status, busy, fetchStatus]);

  const available = status?.available_providers ?? {
    cloudflared: false,
    tailscale_funnel: false,
  };
  const anyAvailable = available.cloudflared || available.tailscale_funnel;
  const isRunning = Boolean(status?.running);
  const publicUrl = status?.public_url ?? null;
  const displayError = requestError || status?.error || null;

  async function onStart() {
    generation.current++;
    setBusy(true);
    setRequestError(null);
    try {
      const port = inferLocalPort(status?.local_port ?? 8765);
      const res = await fetch("/api/remote-tunnel/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: selectedProvider, port }),
      });
      const data = (await res.json().catch(() => null)) as
        | (RemoteTunnelStatus & { detail?: string })
        | null;
      if (data && typeof data.running === "boolean") {
        applyStatus(data);
      }
      if (!res.ok || !data?.running) {
        const msg = data?.detail || data?.error || `HTTP ${res.status}`;
        setRequestError(msg);
        pushToast("error", msg);
        return;
      }
      pushToast("success", t("settings_view.remote_tunnel.started_toast"));
    } catch (e) {
      const msg = (e as Error).message;
      setRequestError(msg);
      pushToast("error", msg);
    } finally {
      setBusy(false);
    }
  }

  async function onStop() {
    generation.current++;
    setBusy(true);
    setRequestError(null);
    try {
      const res = await fetch("/api/remote-tunnel/stop", { method: "POST" });
      const data = (await res.json().catch(() => null)) as RemoteTunnelStatus | null;
      if (data && typeof data.running === "boolean") {
        applyStatus(data);
      }
      if (!res.ok || !data || data.running) {
        throw new Error(data?.error || `HTTP ${res.status}`);
      }
      pushToast("success", t("settings_view.remote_tunnel.stopped_toast"));
    } catch (e) {
      const msg = (e as Error).message;
      setRequestError(msg);
      pushToast("error", msg);
    } finally {
      setBusy(false);
    }
  }

  async function onCopyUrl() {
    if (!publicUrl) return;
    try {
      await navigator.clipboard?.writeText(publicUrl);
      setCopied(true);
      pushToast("success", t("settings_view.remote_tunnel.copied_toast"));
      window.setTimeout(() => setCopied(false), 1800);
    } catch (e) {
      pushToast("error", (e as Error).message);
    }
  }

  return (
    <div data-testid="remote-tunnel-card">
      <SettingsSection
        title={t("settings_view.remote_tunnel.title")}
        description={t("settings_view.remote_tunnel.description")}
        actions={
          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <span
              data-testid="remote-tunnel-status-dot"
              aria-hidden
              className={cn(
                "h-2 w-2 rounded-full",
                isRunning ? "bg-success" : "bg-muted-foreground/40",
              )}
            />
            {isRunning
              ? t("settings_view.remote_tunnel.status_running")
              : t("settings_view.remote_tunnel.status_stopped")}
          </span>
        }
      >
        <SettingsCard>
          <SettingsRow
            title={t("settings_view.remote_tunnel.provider_label")}
            description={t("settings_view.remote_tunnel.provider_description")}
            control={
              isRunning ? (
                <Button
                  size="sm"
                  variant="destructive"
                  disabled={busy || loading}
                  onClick={() => void onStop()}
                  data-testid="remote-tunnel-stop-btn"
                >
                  {busy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
                  ) : (
                    <Square className="h-3.5 w-3.5" aria-hidden />
                  )}
                  {t("settings_view.remote_tunnel.stop")}
                </Button>
              ) : (
                <Button
                  size="sm"
                  disabled={busy || loading || !available[selectedProvider]}
                  onClick={() => void onStart()}
                  data-testid="remote-tunnel-start-btn"
                >
                  {busy ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
                  ) : (
                    <Play className="h-3.5 w-3.5" aria-hidden />
                  )}
                  {t("settings_view.remote_tunnel.start")}
                </Button>
              )
            }
          >
            <div
              role="radiogroup"
              aria-label={t("settings_view.remote_tunnel.provider_label")}
              className="flex flex-wrap gap-2"
            >
              {PROVIDERS.map(({ id, labelKey }) => {
                const installed = available[id];
                const active = selectedProvider === id;
                return (
                  <button
                    key={id}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    disabled={isRunning || busy}
                    onClick={() => setSelectedProvider(id)}
                    data-testid={`remote-tunnel-provider-${id}`}
                    className={cn(
                      "inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm font-medium transition-colors",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60",
                      active
                        ? "border-accent bg-secondary text-foreground-strong"
                        : "border-border bg-transparent text-foreground-secondary hover:bg-secondary/60",
                    )}
                  >
                    <Globe className="h-3.5 w-3.5 shrink-0" aria-hidden />
                    <span>{t(labelKey)}</span>
                    <span
                      className={cn(
                        "rounded px-1.5 py-0.5 text-[11px] font-medium",
                        installed
                          ? "bg-success/15 text-success"
                          : "bg-muted text-muted-foreground",
                      )}
                    >
                      {installed
                        ? t("settings_view.remote_tunnel.badge_available")
                        : t("settings_view.remote_tunnel.badge_missing")}
                    </span>
                  </button>
                );
              })}
            </div>

            {publicUrl && (
              <SettingsNote
                testId="remote-tunnel-url-box"
                className="flex flex-wrap items-center justify-between gap-2"
              >
                <a
                  href={publicUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex min-w-0 flex-1 items-center gap-1.5 break-all font-mono text-xs text-foreground underline-offset-4 hover:underline"
                >
                  <span className="truncate">{publicUrl}</span>
                  <ExternalLink className="h-3 w-3 shrink-0 text-muted-foreground" aria-hidden />
                </a>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => void onCopyUrl()}
                  data-testid="remote-tunnel-copy-btn"
                >
                  {copied ? (
                    <Check className="h-3.5 w-3.5 text-success" aria-hidden />
                  ) : (
                    <Copy className="h-3.5 w-3.5" aria-hidden />
                  )}
                  {copied
                    ? t("settings_view.remote_tunnel.copied")
                    : t("settings_view.remote_tunnel.copy")}
                </Button>
              </SettingsNote>
            )}

            {!loading && !anyAvailable && (
              <SettingsNote testId="remote-tunnel-install-hint">
                <p className="text-muted-foreground">
                  {t("settings_view.remote_tunnel.install_hint")}
                </p>
              </SettingsNote>
            )}

            {displayError && (
              <SettingsNote tone="error" testId="remote-tunnel-error">
                {displayError}
              </SettingsNote>
            )}
          </SettingsRow>
        </SettingsCard>
      </SettingsSection>
    </div>
  );
}
