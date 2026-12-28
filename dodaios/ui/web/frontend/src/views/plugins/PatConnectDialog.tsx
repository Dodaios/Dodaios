import { useEffect, useState } from "react";
import { ArrowRight, ExternalLink, Loader2, X } from "lucide-react";
import { fill, translate } from "@/i18n";
import { openExternalTabNow, reserveExternalTab, safeTabHttpUrl } from "@/lib/openExternalTab";
import { CopyableUrl } from "@/views/plugins/CopyableUrl";
import { withSlot } from "@/views/plugins/oauthClient";
import { BrandTile } from "@/views/plugins/pluginMarks";
import { AUTH_LABELS } from "@/views/plugins/pluginText";
import type { PatPasteAuthDetail, Plugin } from "@/views/plugins/pluginTypes";

// ---------------------------------------------------------------------------
// Pat-Paste Connect Dialog — used by Vercel & Supabase. Opens the token-
// creation page in a new tab, takes a paste, sends it to the backend.
// ---------------------------------------------------------------------------

// Channel plugins (bidirectional chat over Telegram/Discord) can be locked to
// the owner: connecting captures the owner's numeric user id so the bot obeys
// only them. Other plugins never show the field.
const OWNER_LOCK_PLUGIN_IDS = new Set(["telegram", "discord"]);

export function InstanceBrowserDialog({ plugin, isPending, onClose, onSubmit }: {
  plugin: Plugin;
  isPending: boolean;
  onClose: () => void;
  onSubmit: (url: string) => Promise<void>;
}) {
  const [address, setAddress] = useState("");
  let valid = false;
  try {
    const url = new URL(address.trim());
    valid = ["http:", "https:"].includes(url.protocol) && !url.username && !url.password;
  } catch {
    // An incomplete address is expected while the user types.
  }
  useEffect(() => {
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isPending) onClose();
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [isPending, onClose]);
  return (
    <div role="dialog" aria-modal="true" aria-labelledby="instance-browser-title" className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/70 backdrop-blur-sm">
      <form className="w-full max-w-md space-y-4 rounded-lg bg-popover p-5 text-foreground shadow-float" onSubmit={(event) => {
        event.preventDefault();
        if (valid && !isPending) void onSubmit(address.trim());
      }}>
        <h2 id="instance-browser-title" className="font-semibold">{fill(translate("plugins_view.connect_named"), { plugin: plugin.name })}</h2>
        <p className="text-sm text-muted-foreground">{translate("plugins_view.instance_intro")}</p>
        <label className="block text-sm" htmlFor="instance-browser-address">{translate("plugins_view.instance_address")}</label>
        <input id="instance-browser-address" type="url" autoFocus required value={address} disabled={isPending} onChange={(event) => setAddress(event.target.value)} placeholder="http://homeassistant.local:8123" className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm" />
        <div className="flex justify-end gap-2">
          <button type="button" disabled={isPending} onClick={onClose} className="rounded-md border border-border px-3 py-2 text-sm">{translate("common.cancel")}</button>
          <button type="submit" disabled={!valid || isPending} className="rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground disabled:opacity-50">{translate(isPending ? "plugins_view.opening_browser" : "plugins_view.continue_in_browser_btn")}</button>
        </div>
      </form>
    </div>
  );
}

export function PatConnectDialog({
  plugin,
  notice,
  onClose,
  onSubmit,
  isPending,
  errorMessage,
}: {
  plugin: Plugin;
  /** Honest banner when opened as a fallback (browser login pending). */
  notice?: string | null;
  onClose: () => void;
  onSubmit: (
    token: string,
    allowedUserId: number | null,
    instanceUrl: string | null,
  ) => void;
  isPending: boolean;
  errorMessage: string | null;
}) {
  const [token, setToken] = useState("");
  const [userId, setUserId] = useState("");
  const [instanceUrl, setInstanceUrl] = useState("");
  const ownerLock = OWNER_LOCK_PLUGIN_IDS.has(plugin.id);
  const telegramOwnerRequired = plugin.id === "telegram";
  const discordHelpers = plugin.id === "discord";
  const [discordIdLoading, setDiscordIdLoading] = useState(false);
  const [discordIdError, setDiscordIdError] = useState<string | null>(null);
  const [discordInviteLoading, setDiscordInviteLoading] = useState(false);
  const [discordInviteError, setDiscordInviteError] = useState<string | null>(null);

  // Discord token fallback: fill the owner id from the verified browser
  // login instead of Developer Mode, and open the official guild picker
  // for the bot install. Both hit the backend helpers; no secret or id
  // is ever invented client-side.
  const fetchDiscordId = async () => {
    setDiscordIdLoading(true);
    setDiscordIdError(null);
    try {
      const res = await fetch("/api/marketplace/plugins/discord/identity");
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `${translate("plugins_view.err_discord_id")} (HTTP ${res.status})`);
      }
      const data = await res.json();
      if (!data.user_id) throw new Error(translate("plugins_view.err_discord_no_id"));
      setUserId(String(data.user_id));
    } catch (e) {
      setDiscordIdError(e instanceof Error ? e.message : translate("plugins_view.err_discord_id"));
    } finally {
      setDiscordIdLoading(false);
    }
  };

  const openDiscordInvite = async () => {
    setDiscordInviteLoading(true);
    setDiscordInviteError(null);
    const pendingTab = reserveExternalTab();
    try {
      const res = await fetch("/api/marketplace/plugins/discord/invite");
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `${translate("plugins_view.err_discord_invite")} (HTTP ${res.status})`);
      }
      const data = await res.json();
      if (!data.invite_url) throw new Error(translate("plugins_view.err_discord_no_invite"));
      await pendingTab.open(data.invite_url);
    } catch (e) {
      pendingTab.cancel();
      setDiscordInviteError(
        e instanceof Error ? e.message : translate("plugins_view.err_discord_invite"),
      );
    } finally {
      pendingTab.cancel();
      setDiscordInviteLoading(false);
    }
  };
  const auth = plugin.authConfig as unknown as PatPasteAuthDetail;
  const safeTokenCreationUrl = auth.token_creation_url
    ? safeTabHttpUrl(auth.token_creation_url)
    : null;
  const instanceField = auth.instance_url ?? null;
  const expectedPrefixes = [
    auth.token_prefix ?? "",
    ...(auth.token_prefixes ?? []),
  ].filter((p) => p.length > 0);
  // Same rule as the backend pre-check (`startswith`), so the dialog never
  // rejects a token the server would accept (e.g. `github_pat_…`, whose
  // prefix already ends in an underscore).
  const prefixOk =
    expectedPrefixes.length === 0 ||
    expectedPrefixes.some((p) => token.trim().startsWith(p));
  const userIdTrimmed = userId.trim();
  const telegramId = /^[1-9][0-9]*$/.test(userIdTrimmed) ? Number(userIdTrimmed) : null;
  const userIdOk = telegramOwnerRequired
    ? telegramId !== null && Number.isSafeInteger(telegramId)
    : !ownerLock || userIdTrimmed === "" || /^\d+$/.test(userIdTrimmed);
  const parsedUserId =
    ownerLock && /^\d+$/.test(userIdTrimmed) ? Number(userIdTrimmed) : null;
  // A self-hosted plugin cannot be reached at all without its address, so the
  // field is required rather than optional — the backend would reject it a
  // round-trip later otherwise.
  const instanceOk = !instanceField || instanceUrl.trim().length > 0;
  const canSubmit =
    token.trim().length > 0 && prefixOk && userIdOk && instanceOk && !isPending;
  const submit = () =>
    onSubmit(token.trim(), parsedUserId, instanceField ? instanceUrl.trim() : null);

  // Close on Escape — small but expected affordance.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !isPending) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, isPending]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="pat-dialog-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/70 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget && !isPending) onClose();
      }}
    >
      <div className="relative w-full max-w-md overflow-hidden rounded-lg bg-popover shadow-float">
        <header className="flex items-center justify-between border-b border-border px-5 py-4">
          <div className="flex items-center gap-3">
            <BrandTile plugin={plugin} />
            <div>
              <h2
                id="pat-dialog-title"
                className="font-display text-base font-semibold tracking-tight"
              >
                {fill(translate("plugins_view.connect_named"), { plugin: plugin.name })}
              </h2>
              <p className="text-micro text-muted-foreground">
                {translate("plugins_view.access_token")} · {translate(AUTH_LABELS[plugin.authMode])}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isPending}
            className="grid h-7 w-7 place-items-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-30"
            aria-label={translate("common.close")}
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="space-y-5 px-5 py-5">
          {notice && (
            <p className="rounded-md bg-secondary px-3 py-2 text-micro text-foreground">
              {notice}
            </p>
          )}
          {safeTokenCreationUrl ? (
          <Step
            num={1}
            title={fill(translate("plugins_view.pat_generate"), { plugin: plugin.name })}
            body={auth.instruction_md}
          >
            <a
              href={safeTokenCreationUrl}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => {
                e.preventDefault();
                void openExternalTabNow(safeTokenCreationUrl);
              }}
              className="mt-2 inline-flex items-center gap-1.5 rounded-full bg-primary px-3.5 py-1.5 text-xs font-semibold text-primary-foreground transition-all hover:bg-primary/90"
            >
              {fill(translate("plugins_view.pat_open_tokens"), { plugin: plugin.name })}
              <ExternalLink className="h-3 w-3" />
            </a>
            <div className="mt-2">
              <CopyableUrl
                url={safeTokenCreationUrl}
                hint={translate("plugins_view.copy_link_hint_open")}
              />
            </div>
          </Step>
          ) : (
            // A custom connector: no page is known that issues its key, so
            // the step only says which key and where it goes.
            <Step num={1} title={fill(translate("plugins_view.pat_get_key"), { plugin: plugin.name })} body={auth.instruction_md} />
          )}

          {instanceField && (
            <Step num={2} title={instanceField.label} body={instanceField.help_md ?? undefined}>
              <input
                type="text"
                inputMode="url"
                autoComplete="off"
                spellCheck={false}
                value={instanceUrl}
                onChange={(e) => setInstanceUrl(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && canSubmit) submit();
                }}
                placeholder={instanceField.placeholder}
                className="mt-2 w-full rounded-md bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-faint-foreground focus:border-border-strong focus:outline-none focus:ring-2 focus:ring-border-strong/30"
                disabled={isPending}
              />
            </Step>
          )}

          <Step num={instanceField ? 3 : 2} title={translate("plugins_view.pat_paste_below")}>
            <input
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={token}
              onChange={(e) => setToken(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && canSubmit) submit();
              }}
              placeholder={
                expectedPrefixes.length > 0
                  ? `${expectedPrefixes.join(translate("plugins_view.or_separator"))}…`
                  : translate("plugins_view.token")
              }
              className="mt-2 w-full rounded-md bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-faint-foreground focus:border-border-strong focus:outline-none focus:ring-2 focus:ring-border-strong/30"
              autoFocus
              disabled={isPending}
            />
            {token && expectedPrefixes.length > 0 && !prefixOk && (
              <p className="mt-1.5 text-micro text-foreground">
                {withSlot(
                  translate("plugins_view.pat_should_start"),
                  "prefix",
                  <span className="font-mono">{expectedPrefixes.join(translate("plugins_view.or_separator"))}</span>,
                )}
              </p>
            )}
          </Step>

          {ownerLock && (
            <Step num={3} title={translate(telegramOwnerRequired ? "plugins_view.telegram_owner_title" : "plugins_view.owner_lock_title")}>
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                spellCheck={false}
                aria-label={translate("plugins_view.owner_lock_aria")}
                value={userId}
                onChange={(e) => setUserId(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && canSubmit) submit();
                }}
                placeholder="123456789"
                className="mt-2 w-full rounded-md bg-input px-3 py-2 font-mono text-xs text-foreground placeholder:text-faint-foreground focus:border-border-strong focus:outline-none focus:ring-2 focus:ring-border-strong/30"
                disabled={isPending}
              />
              <p className="mt-1.5 text-micro text-muted-foreground">
                {translate(telegramOwnerRequired ? "plugins_view.telegram_owner_hint" : "plugins_view.owner_lock_hint")}
              </p>
              {discordHelpers && (
                <div className="mt-2 flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={isPending || discordIdLoading}
                    onClick={() => void fetchDiscordId()}
                    className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-30"
                  >
                    {translate(discordIdLoading ? "plugins_view.looking_up" : "plugins_view.discord_fill_id")}
                  </button>
                  <button
                    type="button"
                    disabled={isPending || discordInviteLoading}
                    onClick={() => void openDiscordInvite()}
                    className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-30"
                  >
                    {translate(discordInviteLoading ? "plugins_view.opening" : "plugins_view.discord_add_bot")}
                  </button>
                </div>
              )}
              {(discordIdError || discordInviteError) && (
                <p className="mt-1.5 text-micro text-destructive">
                  {discordIdError ?? discordInviteError}
                </p>
              )}
              {!userIdOk && (telegramOwnerRequired || userIdTrimmed !== "") && (
                <p className="mt-1 text-micro text-foreground">
                  {translate(telegramOwnerRequired ? "plugins_view.telegram_owner_required" : "plugins_view.owner_lock_digits")}
                </p>
              )}
            </Step>
          )}

          {errorMessage && (
            <div className="rounded-md bg-secondary px-3 py-2 text-xs text-destructive">
              {errorMessage}
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            disabled={isPending}
            className="rounded-md border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-30"
          >
            {translate("common.cancel")}
          </button>
          <button
            type="button"
            onClick={submit}
            disabled={!canSubmit}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3.5 py-1.5 text-xs font-semibold text-primary-foreground transition-all hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {isPending ? (
              <>
                <Loader2 className="h-3 w-3 animate-spin" />
                {translate("plugins_view.validating")}
              </>
            ) : (
              <>
                {translate("plugins_view.connect")}
                <ArrowRight className="h-3 w-3" />
              </>
            )}
          </button>
        </footer>
      </div>
    </div>
  );
}

function Step({
  num,
  title,
  body,
  children,
}: {
  num: number;
  title: string;
  body?: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="flex gap-3">
      <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full border border-border text-micro font-semibold text-muted-foreground">
        {num}
      </span>
      <div className="min-w-0 flex-1">
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        {body && (
          <p className="mt-0.5 whitespace-pre-line text-xs leading-relaxed text-muted-foreground">
            {body}
          </p>
        )}
        {children}
      </div>
    </div>
  );
}
