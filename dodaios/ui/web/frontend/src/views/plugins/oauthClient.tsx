import { translate } from "@/i18n";
import type { Plugin } from "@/views/plugins/pluginTypes";

// Provider families supporting an optional expert OAuth client override: use their
// OWN production client here (the durable fix for provider-side refresh-token
// expiry — e.g. Google revokes a "Testing" app's token after 7 days). The Google
// family shares ONE client pair; slack and asana each have their own. Mirrors
// The catalog now declares this per plugin (`oauth_client_family`), so a new
// plugin no longer needs a frontend release to get the "use your own OAuth
// client" affordance — the omission that silently removed it before. This table
// only supplies the human label for a family and stays as the fallback for a
// user's `data/` catalog written before the field existed.
export const OAUTH_CLIENT_FAMILY_FALLBACK: Record<string, string> = {
  gmail: "google",
  google_drive: "google",
  google_calendar: "google",
  slack: "slack",
  asana: "asana",
};

export const OAUTH_FAMILY_LABEL: Record<string, string> = {
  google: "Google",
  slack: "Slack",
  asana: "Asana",
  microsoft: "Microsoft",
  spotify: "Spotify",
  github: "GitHub",
  gitlab: "GitLab",
  figma: "Figma",
  hubspot: "HubSpot",
};

/** Render a translated sentence with one `{slot}` replaced by a React node,
 *  so links and emphasised terms can sit anywhere the language needs them. */
export function withSlot(text: string, slot: string, node: React.ReactNode): React.ReactNode {
  const marker = `{${slot}}`;
  const at = text.indexOf(marker);
  if (at < 0) return text;
  return (
    <>
      {text.slice(0, at)}
      {node}
      {text.slice(at + marker.length)}
    </>
  );
}

export function oauthClientFamily(
  plugin: Plugin,
): { family: string; label: string } | undefined {
  const family = plugin.oauthClientFamily ?? OAUTH_CLIENT_FAMILY_FALLBACK[plugin.id];
  if (!family) return undefined;
  return {
    family,
    label: OAUTH_FAMILY_LABEL[family] ?? family[0].toUpperCase() + family.slice(1),
  };
}

// Where the user creates/manages their own OAuth client per family.
export const OAUTH_CLIENT_CONSOLE: Record<string, string> = {
  microsoft: "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
  x: "https://developer.x.com/portal/dashboard",
  linkedin: "https://www.linkedin.com/developers/apps",
  zoom: "https://marketplace.zoom.us/develop/create",
  salesforce: "https://help.salesforce.com/s/articleView?id=sf.external_client_apps.htm&type=5",
  google: "https://console.cloud.google.com/auth/clients",
  slack: "https://api.slack.com/apps",
  asana: "https://app.asana.com/0/my-apps",
  spotify: "https://developer.spotify.com/dashboard",
  github: "https://github.com/settings/applications/new",
  gitlab: "https://gitlab.com/-/profile/applications",
  figma: "https://www.figma.com/developers/apps",
  hubspot: "https://developers.hubspot.com/",
};

// What a client id actually looks like, per provider. The field used to show
// Google's `…apps.googleusercontent.com` to everyone, which reads as "you are
// in the wrong place" when the provider is Spotify or Slack.
// Literal example values stay as they are; prose hints are translation keys
// (prefixed "plugins_view.") and are translated where rendered.
export const OAUTH_CLIENT_ID_PLACEHOLDER: Record<string, string> = {
  google: "…apps.googleusercontent.com",
  spotify: "plugins_view.client_id_hint_spotify",
  slack: "1234567890123.1234567890123",
  asana: "1234567890123456",
  github: "plugins_view.client_id_hint_github",
  gitlab: "plugins_view.client_id_hint_gitlab",
  figma: "plugins_view.client_id_hint_figma",
  hubspot: "plugins_view.client_id_hint_hubspot",
};

/** Render an OAUTH_CLIENT_ID_PLACEHOLDER entry: a key is translated, a
 *  literal example value is returned as is. */
export function clientIdPlaceholder(value: string): string {
  return value.startsWith("plugins_view.") ? translate(value) : value;
}

// Providers whose PKCE flow needs no secret at all. Saying so beats an empty
// box captioned "optional for some providers", which leaves the reader to
// guess whether they are one of them.
export const OAUTH_NO_SECRET_NEEDED: Record<string, string> = {
  microsoft: "plugins_view.secret_not_needed_public",
  x: "plugins_view.secret_not_needed_native",
  spotify: "plugins_view.secret_not_needed_empty",
  google: "plugins_view.secret_usually_not_needed",
  github: "plugins_view.secret_not_needed_empty",
  gitlab: "plugins_view.secret_usually_not_needed",
  figma: "plugins_view.secret_usually_not_needed",
};

/** The redirect URI the provider must have registered for the login to work.
 *
 *  Built from the catalog entry rather than written out per provider, so this
 *  hint and the loopback listener that actually binds cannot drift apart. Only
 *  meaningful for a plugin with a FIXED port; one with an ephemeral port has
 *  nothing stable to register.
 *
 *  An absent `callback_path` means the backend default (`/oauth/callback` in
 *  `OAuthPkceLoopbackAuth`) — NOT an empty path. Showing the bare
 *  `http://127.0.0.1:PORT` made users register exactly that address while the
 *  listener waited one level deeper, so the provider either rejected the
 *  login as a redirect mismatch or called back into a 404 and the dialog spun
 *  forever.
 *
 *  Worth surfacing because a mismatch here is the single most common reason a
 *  first connect fails, and the provider's error ("INVALID_CLIENT: Invalid
 *  redirect URI") names neither the expected value nor where to put it. */
export function loopbackRedirectUri(plugin: Plugin): string | undefined {
  if (plugin.authMode !== "oauth_pkce_loopback") return undefined;
  const auth = plugin.authConfig as {
    callback_port?: unknown;
    callback_path?: unknown;
  };
  const port = typeof auth?.callback_port === "number" ? auth.callback_port : 0;
  if (!port) return undefined;
  const path = typeof auth?.callback_path === "string" ? auth.callback_path : "/oauth/callback";
  return `http://127.0.0.1:${port}${path}`;
}

/** Browser flows whose OAuth client the user can swap for their own. */
export function supportsOwnClient(p: Plugin): boolean {
  return (
    (p.authMode === "oauth_pkce_loopback" || p.authMode === "oauth_device_flow") &&
    oauthClientFamily(p) != null
  );
}
