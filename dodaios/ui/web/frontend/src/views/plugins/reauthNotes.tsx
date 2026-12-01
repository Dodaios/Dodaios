import { AlertTriangle, ArrowRight } from "lucide-react";
import { fill, translate } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { cn } from "@/lib/utils";
import { flaggedAgo, REAUTH_EXPLANATION, retriesItself } from "@/views/plugins/pluginText";
import type { Plugin, ReauthReason } from "@/views/plugins/pluginTypes";

// ---------------------------------------------------------------------------
// Attention banner — plain-language "what's wrong" + a one-click jump to it
// ---------------------------------------------------------------------------

// Shown at the top of the Plugins view whenever a connected plugin's token has
// expired/been revoked (`needs_reauth`) or errored. The sidebar dot proves a
// problem exists app-wide; this banner spells out WHICH plugin and jumps the
// user straight to its card, so they never have to hunt for it.
export function AttentionBanner({
  plugins,
  onJump,
}: {
  plugins: Plugin[];
  onJump: () => void;
}) {
  if (plugins.length === 0) return null;
  const names = plugins.map((p) => p.name);
  const one = plugins.length === 1;
  const headline = one
    ? fill(translate("plugins_view.attention_one"), { plugin: names[0] })
    : fill(translate("plugins_view.attention_many"), { count: plugins.length });

  return (
    <div className="mb-4 flex items-center gap-3 rounded-lg bg-secondary px-3 py-2">
      <AlertTriangle className="h-4 w-4 shrink-0 text-foreground" />
      <div className="min-w-0 flex-1">
        <p className="truncate text-meta font-medium text-foreground">{headline}</p>
        <p className="truncate text-xs text-muted-foreground">
          {one
            ? // The banner is the first thing the user reads, so it states the
              // actual cause rather than the old catch-all guess ("expired or
              // was revoked"), which was wrong as often as it was right.
              fill(translate("plugins_view.attention_one_detail"), {
                reason: translate(
                  plugins[0].reauthReason &&
                    plugins[0].reauthReason in REAUTH_EXPLANATION
                    ? REAUTH_EXPLANATION[plugins[0].reauthReason as ReauthReason]
                    : "plugins_view.reauth_unknown",
                ),
              })
            : fill(translate("plugins_view.attention_many_detail"), { plugins: names.join(", ") })}
        </p>
      </div>
      <button
        type="button"
        onClick={onJump}
        className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md bg-secondary px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-popover"
      >
        {translate(one ? "plugins_view.jump_to_it" : "plugins_view.jump_to_first")}
        <ArrowRight className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Reauth explanation — why a connection died, in the user's terms
// ---------------------------------------------------------------------------

/** Why this connection died, in place of the description it replaces.
 *
 *  Shown INSTEAD of the plugin description: while a connection is broken, what
 *  the plugin does matters less than why it stopped and whether the user has to
 *  act. `longevityNote` gets its own line here because for the Google plugins it
 *  carries the actual fix (publish the OAuth app so Google stops expiring the
 *  grant every 7 days) — buried in a tooltip it never reached anyone.
 */
export function GrantExpiry({ plugin }: { plugin: Plugin }) {
  const locale = useRunLocale();
  const stamp = plugin.refreshExpiresAt;
  const end = stamp ? Date.parse(stamp) : NaN;
  if (plugin.status !== "connected" || !Number.isFinite(end)) return null;
  const expired = end <= Date.now();
  const date = new Date(end).toLocaleString(locale);
  return (
    <span className={cn("block text-xs", expired ? "text-warning" : "text-muted-foreground")}>
      {fill(translate(expired ? "plugins_view.grant_expired" : "plugins_view.grant_ends"), { date })}
    </span>
  );
}

export function ReauthExplanation({ plugin, inline }: { plugin: Plugin; inline?: boolean }) {
  const reason = plugin.reauthReason;
  const explanation = translate(
    reason && reason in REAUTH_EXPLANATION
      ? REAUTH_EXPLANATION[reason as ReauthReason]
      : // Flagged before Jarvis recorded reasons, or by a version that did not.
        // Say so plainly rather than guess at a cause.
        "plugins_view.reauth_unknown",
  );
  const ago = flaggedAgo(plugin.reauthAt);
  const headline = ago ? `${explanation} · ${ago}` : explanation;
  const retrying = retriesItself(reason);
  const fix = plugin.longevity === "provider_limited" ? plugin.longevityNote : undefined;

  if (inline) {
    return <span className="text-foreground/90">{headline}</span>;
  }

  return (
    <>
      <p
        className="truncate text-xs text-foreground"
        title={
          retrying
            ? fill(translate("plugins_view.reauth_retrying"), { headline })
            : fill(translate("plugins_view.reauth_no_retry"), { headline })
        }
      >
        {headline}
      </p>
      {fix && <p className="truncate text-micro text-muted-foreground" title={fix}>{fix}</p>}
    </>
  );
}
