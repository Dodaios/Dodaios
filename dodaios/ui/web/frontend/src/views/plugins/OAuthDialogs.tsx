import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, ExternalLink, Loader2, X } from "lucide-react";
import { fill, translate } from "@/i18n";
import { openExternalTabNow, safeTabHttpUrl } from "@/lib/openExternalTab";
import { robustCopy } from "@/lib/clipboard";
import { PRODUCT_NAME } from "@/lib/branding";
import { CopyableUrl } from "@/views/plugins/CopyableUrl";
import { usePublishConnectedPlugin } from "@/views/plugins/connectHooks";

// ---------------------------------------------------------------------------
// OAuth Redirect Dialog — used by Notion (and any future hosted-MCP plugin
// with DCR + PKCE). The browser tab is already opened by the caller; this
// dialog just shows progress + long-polls the backend.
// ---------------------------------------------------------------------------

export function OAuthRedirectDialog({
  flowId,
  pluginId,
  pluginName,
  openUrl,
  redirectUri,
  onClose,
  onSuccess,
}: {
  flowId: string;
  pluginId: string;
  pluginName: string;
  openUrl: string;
  redirectUri: string | null;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const poll = useQuery({
    queryKey: ["marketplace-oauth-poll", flowId],
    queryFn: async () => {
      const res = await fetch(
        `/api/marketplace/plugins/${pluginId}/connect/poll/${flowId}`,
        { cache: "no-store" },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `poll failed (HTTP ${res.status})`);
      }
      return res.json() as Promise<{
        state: "pending" | "connected" | "error";
        error?: string;
      }>;
    },
    refetchInterval: (q) => {
      const s = q.state.data?.state;
      // Stop polling once we've reached a terminal state.
      return s === "connected" || s === "error" ? false : 1500;
    },
    refetchIntervalInBackground: true,
  });

  usePublishConnectedPlugin(pluginId, poll.data?.state, onSuccess);

  const state = poll.data?.state ?? "pending";
  const errorMessage =
    state === "error"
      ? poll.data?.error ?? translate("plugins_view.unknown_error")
      : poll.error instanceof Error
        ? poll.error.message
        : null;
  const safeOpenUrl = safeTabHttpUrl(openUrl);

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/70 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="relative w-full max-w-md overflow-hidden rounded-lg bg-popover shadow-float">
        <header className="flex items-center justify-between border-b border-border px-5 py-4">
          <div>
            <h2 className="font-display text-base font-semibold tracking-tight">
              {fill(translate("plugins_view.connecting_plugin"), { plugin: pluginName })}
            </h2>
            <p className="text-micro text-muted-foreground">
              {translate("plugins_view.browser_login")}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="grid h-7 w-7 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            aria-label={translate("common.close")}
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="space-y-5 px-5 py-6">
          {state === "pending" && (
            <div className="flex flex-col items-center gap-4 py-4 text-center">
              <Loader2 className="h-8 w-8 animate-spin text-foreground-strong" />
              <div>
                <p className="text-sm font-medium text-foreground">
                  {fill(translate("plugins_view.authorize_in_browser"), { product: PRODUCT_NAME })}
                </p>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                  {fill(translate("plugins_view.continue_in_browser"), { plugin: pluginName })}
                </p>
              </div>
              {redirectUri && (
                <div className="w-full rounded-md border border-border bg-background px-3 py-2 text-left">
                  <p className="text-micro text-muted-foreground">
                    {fill(translate("plugins_view.waiting_callback"), { plugin: pluginName })}
                  </p>
                  <code className="mt-0.5 block select-all break-all font-mono text-micro text-foreground">
                    {redirectUri}
                  </code>
                  <p className="mt-1 text-micro text-muted-foreground">
                    {translate("plugins_view.redirect_hint")}
                  </p>
                </div>
              )}
              {safeOpenUrl && (
                <>
                  <button
                    type="button"
                    onClick={() => void openExternalTabNow(safeOpenUrl)}
                    className="inline-flex items-center gap-1.5 rounded-full bg-primary px-3.5 py-1.5 text-xs font-semibold text-primary-foreground transition-all hover:bg-primary/90"
                  >
                    {fill(translate("plugins_view.open_plugin_again"), { plugin: pluginName })}
                    <ExternalLink className="h-3 w-3" />
                  </button>
                  <CopyableUrl
                    url={safeOpenUrl}
                    hint={translate("plugins_view.copy_link_hint_paste")}
                  />
                </>
              )}
            </div>
          )}

          {state === "connected" && (
            <div className="flex flex-col items-center gap-3 py-6 text-center">
              <div className="grid h-12 w-12 place-items-center rounded-full bg-secondary text-foreground-strong">
                <Check className="h-6 w-6" />
              </div>
              <p className="font-display text-base font-semibold tracking-tight text-foreground">
                {fill(translate("plugins_view.plugin_connected"), { plugin: pluginName })}
              </p>
            </div>
          )}

          {state === "error" && errorMessage && (
            <div className="rounded-md bg-secondary px-3 py-2 text-xs text-destructive">
              {errorMessage}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            {translate(state === "pending" ? "common.cancel" : "common.close")}
          </button>
        </footer>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Device Code Dialog — used by GitHub Device Flow. Shows the user_code
// large+copyable, a countdown timer, and long-polls the backend.
// ---------------------------------------------------------------------------

export function DeviceCodeDialog({
  flowId,
  pluginId,
  pluginName,
  userCode,
  verificationUri,
  verificationUriComplete,
  expiresAtMs,
  onClose,
  onSuccess,
}: {
  flowId: string;
  pluginId: string;
  pluginName: string;
  userCode: string;
  verificationUri: string;
  verificationUriComplete: string | null;
  expiresAtMs: number | null;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(() =>
    expiresAtMs ? Math.max(0, Math.floor((expiresAtMs - Date.now()) / 1000)) : 0,
  );

  useEffect(() => {
    if (!expiresAtMs) return;
    const t = window.setInterval(() => {
      setSecondsLeft(Math.max(0, Math.floor((expiresAtMs - Date.now()) / 1000)));
    }, 1000);
    return () => window.clearInterval(t);
  }, [expiresAtMs]);

  const poll = useQuery({
    queryKey: ["marketplace-device-poll", flowId],
    queryFn: async () => {
      const res = await fetch(
        `/api/marketplace/plugins/${pluginId}/connect/poll/${flowId}`,
        { cache: "no-store" },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `poll failed (HTTP ${res.status})`);
      }
      return res.json() as Promise<{
        state: "pending" | "connected" | "error";
        error?: string;
      }>;
    },
    refetchInterval: (q) => {
      const s = q.state.data?.state;
      return s === "connected" || s === "error" ? false : 2000;
    },
    refetchIntervalInBackground: true,
  });

  usePublishConnectedPlugin(pluginId, poll.data?.state, onSuccess);

  const copyCode = async () => {
    if (await robustCopy(userCode)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1200);
    }
  };

  const state = poll.data?.state ?? "pending";
  const errorMessage =
    state === "error"
      ? poll.data?.error ?? translate("plugins_view.unknown_error")
      : poll.error instanceof Error
        ? poll.error.message
        : null;

  const safeVerifyHref = safeTabHttpUrl(verificationUriComplete || verificationUri);
  const safeCopyUri = safeTabHttpUrl(verificationUri);

  const mins = Math.floor(secondsLeft / 60);
  const secs = secondsLeft % 60;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/70 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="relative w-full max-w-md overflow-hidden rounded-lg bg-popover shadow-float">
        <header className="flex items-center justify-between border-b border-border px-5 py-4">
          <div>
            <h2 className="font-display text-base font-semibold tracking-tight">
              {fill(translate("plugins_view.connect_named"), { plugin: pluginName })}
            </h2>
            <p className="text-micro text-muted-foreground">
              {translate("plugins_view.device_flow")}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="grid h-7 w-7 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            aria-label={translate("common.close")}
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="space-y-5 px-5 py-6">
          {state === "pending" && (
            <>
              <div>
                <p className="text-micro text-muted-foreground">
                  {translate("plugins_view.device_step1")}
                </p>
                <button
                  type="button"
                  onClick={copyCode}
                  className="group mt-2 flex w-full items-center justify-between gap-2 rounded-lg border border-border bg-background px-4 py-3 transition-colors hover:border-border-strong hover:bg-secondary"
                  title={translate("plugins_view.copy")}
                >
                  <span className="font-mono text-2xl font-semibold tracking-[0.3em] tabular-nums text-foreground">
                    {userCode}
                  </span>
                  <span className="text-micro text-muted-foreground group-hover:text-foreground-strong">
                    {translate(copied ? "plugins_view.copied_bang" : "plugins_view.copy")}
                  </span>
                </button>
              </div>

              <div>
                <p className="text-micro text-muted-foreground">
                  {fill(translate("plugins_view.device_step2"), { plugin: pluginName })}
                </p>
                {safeVerifyHref && (
                  <a
                    href={safeVerifyHref}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={(e) => {
                      e.preventDefault();
                      void openExternalTabNow(safeVerifyHref);
                    }}
                    className="mt-2 inline-flex items-center gap-1.5 rounded-full bg-primary px-3.5 py-1.5 text-xs font-semibold text-primary-foreground transition-all hover:bg-primary/90"
                  >
                    {fill(translate("plugins_view.open_plugin"), { plugin: pluginName })}
                    <ExternalLink className="h-3 w-3" />
                  </a>
                )}
                {safeCopyUri && (
                  <div className="mt-2">
                    <CopyableUrl
                      url={safeCopyUri}
                      hint={translate("plugins_view.copy_link_hint_code")}
                    />
                  </div>
                )}
              </div>

              <div className="flex items-center gap-2 text-micro text-muted-foreground">
                <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
                {translate("plugins_view.waiting_authorization")}
                {secondsLeft > 0 && (
                  <span className="ml-auto font-mono tabular-nums">
                    {String(mins).padStart(2, "0")}:
                    {String(secs).padStart(2, "0")}
                  </span>
                )}
              </div>
            </>
          )}

          {state === "connected" && (
            <div className="flex flex-col items-center gap-3 py-6 text-center">
              <div className="grid h-12 w-12 place-items-center rounded-full bg-secondary text-foreground-strong">
                <Check className="h-6 w-6" />
              </div>
              <p className="font-display text-base font-semibold tracking-tight text-foreground">
                {fill(translate("plugins_view.plugin_connected"), { plugin: pluginName })}
              </p>
            </div>
          )}

          {state === "error" && errorMessage && (
            <div className="rounded-md bg-secondary px-3 py-2 text-xs text-destructive">
              {errorMessage}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            {translate(state === "pending" ? "common.cancel" : "common.close")}
          </button>
        </footer>
      </div>
    </div>
  );
}
