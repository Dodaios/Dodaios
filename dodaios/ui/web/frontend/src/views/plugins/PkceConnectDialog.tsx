import { useEffect, useRef, useState } from "react";
import { ExternalLink, Loader2 } from "lucide-react";
import { fill, translate } from "@/i18n";
import { openExternalTabNow, reserveExternalTab, type ReservedExternalTab } from "@/lib/openExternalTab";
import { BrandTile } from "@/views/plugins/pluginMarks";
import {
  clientIdPlaceholder,
  loopbackRedirectUri,
  OAUTH_CLIENT_CONSOLE,
  OAUTH_CLIENT_ID_PLACEHOLDER,
  OAUTH_NO_SECRET_NEEDED,
  oauthClientFamily,
  withSlot,
} from "@/views/plugins/oauthClient";
import type { Plugin } from "@/views/plugins/pluginTypes";

// ---------------------------------------------------------------------------
// PKCE pre-connect dialog — the in-app path to run your OWN production OAuth
// client (no env vars, no catalog edits) plus the honest provider-side hint.
// Shown before the browser sign-in for Google / Slack / Asana.
// ---------------------------------------------------------------------------

export function PkceConnectDialog({
  plugin,
  ownClientOpen = false,
  onClose,
  onProceed,
  onUseFallback,
  notice = null,
}: {
  plugin: Plugin;
  /** Open with the own-client form expanded (expert entry point). */
  ownClientOpen?: boolean;
  onClose: () => void;
  onProceed: (reservedTab?: ReservedExternalTab) => boolean | void | Promise<boolean | void>;
  /** Expert token fallback (browser-primary plugins only). */
  onUseFallback?: (() => void) | null;
  /** Replaces the pending-setup intro when the reason is already known,
   *  e.g. the provider stopped accepting the built-in client. */
  notice?: string | null;
}) {
  const fam = oauthClientFamily(plugin);
  const clientRequired = !(plugin.browserReady ?? plugin.oauthClientConfigured);
  const redirectUri = loopbackRedirectUri(plugin);
  // Publisher-pending flows open expanded: the client form IS the way to
  // connect today, not an expert override. Ready flows keep it collapsed.
  const [showClient, setShowClient] = useState(clientRequired || ownClientOpen);
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const busyRef = useRef(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busyRef.current) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const writeSecret = async (key: string, value: string) => {
    const res = await fetch(`/api/secrets/${key}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ value }),
    });
    if (!res.ok) {
      const e = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
      throw new Error(e.detail || `could not save ${key}`);
    }
  };

  const handleContinue = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setErr(null);
    const pendingTab = reserveExternalTab();
    try {
      const cid = clientId.trim();
      const csec = clientSecret.trim();
      // Only write when the user actually entered a client — an empty field must
      // never clobber an already-stored secret or the catalog default.
      if (fam && cid) {
        await writeSecret(`${fam.family}_oauth_client_id`, cid);
        if (csec) await writeSecret(`${fam.family}_oauth_client_secret`, csec);
      }
      const proceeded = await onProceed(pendingTab);
      if (proceeded !== false) onClose();
    } catch (e) {
      pendingTab.cancel();
      setErr(translate("plugins_view.err_save_settings"));
    } finally {
      pendingTab.cancel();
      busyRef.current = false;
      setBusy(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="pkce-connect-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/70 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <div className="relative w-full max-w-md overflow-hidden rounded-lg bg-popover shadow-float">
        <header className="flex items-center gap-3 border-b border-border px-5 py-4">
          <BrandTile plugin={plugin} />
          <div className="min-w-0">
            <h2
              id="pkce-connect-title"
              className="font-display text-sm font-semibold tracking-tight"
            >
              {fill(translate("plugins_view.connect_named"), { plugin: plugin.name })}
            </h2>
            <p className="text-micro text-muted-foreground">
              {clientRequired
                ? translate("plugins_view.pkce_browser_unavailable")
                : fill(translate("plugins_view.pkce_signin_with"), {
                    family: fam?.label ?? translate("plugins_view.provider_fallback"),
                  })}
            </p>
          </div>
        </header>

        <div className="space-y-3 px-5 py-4">
          {clientRequired ? (
            <div className="rounded-md bg-secondary px-3 py-2 text-micro text-foreground">
              <p>
                {notice ??
                  fill(translate("plugins_view.pkce_pending_intro"), {
                    family: fam?.label ?? translate("plugins_view.provider_fallback"),
                    plugin: plugin.name,
                  })}
              </p>
              {fam && OAUTH_CLIENT_CONSOLE[fam.family] && (
                <button
                  type="button"
                  onClick={() => void openExternalTabNow(OAUTH_CLIENT_CONSOLE[fam.family])}
                  className="mt-2 inline-flex items-center gap-1.5 rounded-full bg-primary px-3 py-1 text-micro font-semibold text-primary-foreground transition-all hover:bg-primary/90"
                >
                  {fill(translate("plugins_view.pkce_step1"), { family: fam.label })}
                  <ExternalLink className="h-3 w-3" />
                </button>
              )}
            </div>
          ) : null}

          {fam && (
            <div>
              <button
                type="button"
                onClick={() => setShowClient((v) => !v)}
                aria-expanded={showClient}
                className="text-micro font-medium text-muted-foreground underline underline-offset-2 hover:text-foreground"
              >
                {translate(clientRequired ? "plugins_view.pkce_your_client" : "plugins_view.pkce_own_client_advanced")}
              </button>
              {showClient && (
                <div className="mt-2 space-y-2">
                  <p className="text-micro text-muted-foreground">
                    {clientRequired ? (
                      translate(
                        fam.family === "google"
                          ? "plugins_view.pkce_step2_google"
                          : "plugins_view.pkce_step2",
                      )
                    ) : (
                      <>
                        {withSlot(
                          fill(translate("plugins_view.pkce_override"), { family: fam.label }),
                          "console",
                          OAUTH_CLIENT_CONSOLE[fam.family] && (
                            <a
                              href={OAUTH_CLIENT_CONSOLE[fam.family]}
                              target="_blank"
                              rel="noopener noreferrer"
                              onClick={(e) => {
                                e.preventDefault();
                                void openExternalTabNow(OAUTH_CLIENT_CONSOLE[fam.family]);
                              }}
                              className="underline underline-offset-2 hover:text-foreground"
                            >
                              {translate("plugins_view.pkce_console")}
                            </a>
                          ),
                        )}{" "}
                        {fam.family === "google" &&
                          translate("plugins_view.pkce_google_one_client")}
                      </>
                    )}
                  </p>
                  {redirectUri && (
                    <div className="rounded-md border border-border bg-background px-2.5 py-2">
                      <p className="text-micro text-muted-foreground">
                        {withSlot(
                          translate(clientRequired ? "plugins_view.pkce_redirect_step3" : "plugins_view.pkce_redirect"),
                          "term",
                          <span className="font-medium text-foreground">
                            {translate("plugins_view.pkce_redirect_term")}
                          </span>,
                        )}
                      </p>
                      <code className="mt-1 block select-all break-all rounded bg-muted px-1.5 py-1 text-micro text-foreground">
                        {redirectUri}
                      </code>
                      <p className="mt-1 text-micro text-muted-foreground">
                        {withSlot(
                          translate("plugins_view.pkce_redirect_numeric"),
                          "localhost",
                          <code className="text-micro">localhost</code>,
                        )}
                      </p>
                    </div>
                  )}
                  <div>
                    <label
                      htmlFor="pkce-client-id"
                      className="block text-micro font-medium text-muted-foreground"
                    >
                      {translate("plugins_view.client_id")}
                    </label>
                    <input
                      id="pkce-client-id"
                      value={clientId}
                      onChange={(e) => setClientId(e.target.value)}
                      className="mt-1 h-8 w-full rounded-md border border-border bg-background px-2 text-xs text-foreground placeholder:text-faint-foreground focus:border-border-strong focus:outline-none"
                      placeholder={
                        OAUTH_CLIENT_ID_PLACEHOLDER[fam.family]
                          ? clientIdPlaceholder(OAUTH_CLIENT_ID_PLACEHOLDER[fam.family])
                          : fill(translate("plugins_view.client_id_from"), { family: fam.label })
                      }
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="pkce-client-secret"
                      className="block text-micro font-medium text-muted-foreground"
                    >
                      {translate("plugins_view.client_secret")}
                    </label>
                    <input
                      id="pkce-client-secret"
                      type="password"
                      value={clientSecret}
                      onChange={(e) => setClientSecret(e.target.value)}
                      className="mt-1 h-8 w-full rounded-md border border-border bg-background px-2 text-xs text-foreground placeholder:text-faint-foreground focus:border-border-strong focus:outline-none"
                      placeholder={
                        translate(
                          OAUTH_NO_SECRET_NEEDED[fam.family] ??
                            "plugins_view.secret_optional_some",
                        )
                      }
                    />
                  </div>
                </div>
              )}
            </div>
          )}

          {err && (
            <div className="rounded-md bg-secondary px-3 py-2 text-xs text-destructive">
              {err}
            </div>
          )}
          {onUseFallback && plugin.fallbackAuth && (
            <details className="rounded-md border border-border px-3 py-2.5 text-micro text-muted-foreground">
              <summary className="cursor-pointer">{translate("plugins_view.expert_token_alt")}</summary>
              <p>
                {translate("plugins_view.expert_token_alt_body")}
              </p>
              <button
                type="button"
                onClick={onUseFallback}
                disabled={busy}
                className="mt-1.5 font-medium text-foreground underline underline-offset-2 hover:text-foreground disabled:opacity-60"
              >
                {translate("plugins_view.paste_token_instead")}
              </button>
            </details>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-60"
          >
            {translate("common.cancel")}
          </button>
          <button
            type="button"
            onClick={handleContinue}
            disabled={busy || (clientRequired && !clientId.trim())}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-60"
          >
            {busy && <Loader2 className="h-3 w-3 animate-spin" />}
            {translate("plugins_view.continue")}
          </button>
        </footer>
      </div>
    </div>
  );
}
