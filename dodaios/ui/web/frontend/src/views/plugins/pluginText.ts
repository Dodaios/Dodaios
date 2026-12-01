import { fill, translate } from "@/i18n";
import { backendMessage } from "@/lib/backendMessage";
import type { AuthMode, Longevity, Plugin, PluginStatus, ReauthReason } from "@/views/plugins/pluginTypes";

/** What actually happened, in the user's terms, and what it means for them.
 *
 *  A bare "Reconnect needed" makes every cause look like the same random
 *  glitch. These four sentences are the difference between "this keeps
 *  breaking for no reason" and "my own OAuth app is still in Testing mode".
 */
export const REAUTH_EXPLANATION: Record<ReauthReason, string> = {
  provider_rejected: "plugins_view.reauth_provider_rejected",
  client_rejected: "plugins_view.reauth_client_rejected",
  client_missing: "plugins_view.reauth_client_missing",
  rotation_lost: "plugins_view.reauth_rotation_lost",
  refresh_missing: "plugins_view.reauth_refresh_missing",
};

/** Whether Jarvis will keep trying on its own, so the card never implies the
 *  user must act when a retry is already scheduled — or stays silent when one
 *  is not. `rotation_lost` is deliberately never retried. */
export function retriesItself(reason: ReauthReason | string | null | undefined): boolean {
  return reason !== "rotation_lost" && reason !== "refresh_missing";
}

/** Coarse age of a flag: "today", "3 days ago". Deliberately not minute-exact —
 *  what matters is whether this happened just now or a week ago. Returns null
 *  for a missing or unparseable stamp rather than inventing a moment. */
export function flaggedAgo(stamp: string | null | undefined, now: number = Date.now()): string | null {
  if (!stamp) return null;
  const then = Date.parse(stamp);
  if (Number.isNaN(then)) return null;
  const days = Math.floor(Math.max(0, now - then) / 86_400_000);
  if (days < 1) return translate("plugins_view.ago_today");
  if (days === 1) return translate("plugins_view.ago_yesterday");
  return fill(translate("plugins_view.ago_days"), { count: days });
}

/** Why a plugin cannot run here, in the UI language when the backend named
 *  the reason with a code; otherwise its own sentence. */
export function unavailableReasonText(plugin: Plugin): string | undefined {
  if (!plugin.unavailableReason) return undefined;
  return backendMessage(
    translate,
    "plugins_view.unavailable_reason",
    plugin.unavailableReasonCode,
    null,
    plugin.unavailableReason,
  );
}

/** The quiet line on a connected plugin whose CLI counterpart is connected
 *  too: the CLI is used first, so the plugin's tools only appear when the
 *  user names the plugin (#601). Undefined when no CLI stands in front. */
export function cliPrecedenceText(plugin: Plugin): string | undefined {
  if (plugin.status !== "connected" || !plugin.coveredByCli) return undefined;
  return fill(translate("plugins_view.cli_precedence"), {
    cli: plugin.coveredByCli,
    plugin: plugin.name,
  });
}

/** A shipped plugin's longevity note in the UI language (keyed by plugin id);
 *  a marketplace or uploaded plugin's own note is shown as published. */
export function longevityNoteText(plugin: Plugin): string | undefined {
  if (!plugin.longevityNote) return undefined;
  const shipped = !plugin.fromMarketplace && !plugin.selfUploaded;
  return backendMessage(
    translate,
    "plugins_view.longevity_note",
    shipped ? plugin.id : "",
    null,
    plugin.longevityNote,
  );
}

/** Translation keys; translated where rendered so a language switch applies. */
export const LONGEVITY_LABEL: Record<Longevity, string> = {
  permanent: "plugins_view.longevity_permanent",
  self_renewing: "plugins_view.longevity_self_renewing",
  provider_limited: "plugins_view.longevity_provider_limited",
};

/** Translation keys; translated where rendered so a language switch applies. */
export const AUTH_LABELS: Record<AuthMode, string> = {
  instance_browser: "plugins_view.auth_browser_login",
  local: "plugins_view.auth_local",
  oauth_device_flow: "plugins_view.auth_device_flow",
  pat_paste: "plugins_view.auth_access_token",
  hosted_mcp_oauth_dcr: "plugins_view.auth_one_click",
  oauth_pkce_loopback: "plugins_view.auth_browser_login",
  hosted_mcp_allowlist: "plugins_view.auth_allowlist",
  hosted_mcp_open: "plugins_view.auth_no_signin",
};

export function statusTone(status: PluginStatus): "ok" | "off" | "warn" | "error" {
  switch (status) {
    case "connected":
      return "ok";
    case "needs_reauth":
      return "warn";
    case "error":
      return "error";
    default:
      return "off";
  }
}

export function pluginStatusLabel(plugin: Plugin): string {
  if (plugin.unavailableReason) return translate("plugins_view.unsupported_device");
  switch (plugin.status) {
    case "connected":
      return plugin.liveCallable
        ? `${translate("plugins_view.status_connected")} · ${translate("plugins_view.status_live")}`
        : translate("plugins_view.status_connected");
    case "needs_reauth":
      return translate("plugins_view.status_reauth");
    case "error":
      return translate("plugins_view.status_error");
    default:
      return translate("plugins_view.status_not_connected");
  }
}
