export type AuthMode =
  | "oauth_device_flow"
  | "pat_paste"
  | "hosted_mcp_oauth_dcr"
  | "oauth_pkce_loopback"
  | "instance_browser"
  | "local"
  | "hosted_mcp_allowlist"
  | "hosted_mcp_open";

export type PluginStatus = "not_connected" | "connected" | "needs_reauth" | "error";
/** Deliberately a plain string, mirroring the backend. The catalog serves the
 *  section order (`category_order`), so adding a category is a backend-only
 *  change and an unknown one renders in its own section instead of crashing
 *  the view — the previous hardcoded record threw on any value it did not
 *  already know. */
export type Category = string;
export type Longevity = "permanent" | "self_renewing" | "provider_limited";
/** Mirrors `Acceptance` in dodaios/marketplace/catalog.py: "verified" only
 *  after a completed end-to-end browser journey, "preview" otherwise. */
export type Acceptance = "verified" | "preview";
/** Mirrors the backend's REAUTH_* codes (dodaios/marketplace/token_store.py). */
export type ReauthReason =
  | "provider_rejected"
  | "client_rejected"
  | "client_missing"
  | "rotation_lost"
  | "refresh_missing";

export interface CatalogPlugin {
  id: string;
  display_name: string;
  description: string;
  category: Category;
  logo_slug: string;
  logo_color?: string | null;
  logo_url?: string | null;
  featured?: boolean;
  longevity?: Longevity;
  longevity_note?: string | null;
  acceptance?: Acceptance;
  oauth_client_family?: string | null;
  oauth_client_configured?: boolean;
  auth: { mode: AuthMode; [key: string]: unknown };
  /** Expert token fallback for a browser-primary plugin (dual-mode).
   *  Present only until the publisher OAuth client is provisioned. */
  fallback_auth?: { mode: AuthMode; [key: string]: unknown } | null;
  /** Browser-standard state for PKCE/device plugins (additive). */
  auth_standard?: { ready: boolean; source: string; fallback: boolean } | null;
  status: PluginStatus;
  live_callable?: boolean;
  /** The connected CLI that is used before this plugin (e.g. "gh"); the brain
   *  hides the plugin's tools unless the user names the plugin. Set only while
   *  the plugin is connected. */
  covered_by_cli?: string | null;
  covered_by_cli_label?: string | null;
  unavailable_reason?: string | null;
  /** Stable code for `unavailable_reason` (dodaios/marketplace/amd_mcp.py
   *  AMD_UNAVAILABLE_REASONS); translated at render, else the English text. */
  unavailable_reason_code?: string | null;
  /** Why the connection is flagged, and since when. Only set while
   *  `status === "needs_reauth"`; `null` when it died before Jarvis recorded
   *  reasons. Never carries provider error text. */
  reauth_reason?: ReauthReason | string | null;
  reauth_at?: string | null;
  refresh_expires_at?: string | null;
  /** "seed" for a plugin the app ships, "community" for one installed from
   *  the marketplace. Drives the Marketplace mark and keeps an installed
   *  community plugin in the Installed tab before it is ever connected. */
  source?: string;
  publisher?: string | null;
  version?: string | null;
  source_url?: string | null;
  /** Transport block; a custom connector's `url` is the server it reaches. */
  mcp_server?: { transport?: string; url?: string; [key: string]: unknown } | null;
  read_only_supported?: boolean;
  read_only?: boolean;
  grant_read_only?: boolean | null;
}

export interface CatalogResponse {
  version: number;
  schema_version: string;
  category_order?: string[];
  plugins: CatalogPlugin[];
  total: number;
  connected: number;
}

export interface PatPasteAuthDetail {
  mode: "pat_paste";
  token_creation_url: string;
  token_prefix: string;
  /** Extra accepted prefixes (e.g. GitHub fine-grained `github_pat_`). */
  token_prefixes?: string[];
  instruction_md: string;
  /** Present for self-hosted services (Home Assistant, Jellyfin, Nextcloud…):
   *  the server address is the user's own, so the catalog can only describe
   *  the field, never fill it. */
  instance_url?: {
    label: string;
    placeholder: string;
    help_md?: string | null;
  } | null;
}

export interface Plugin {
  id: string;
  name: string;
  description: string;
  category: Category;
  logoSlug: string;
  logoColor?: string;
  logoUrl?: string;
  authMode: AuthMode;
  /** Raw auth config from the catalog. The modal needs `instruction_md`,
   *  `token_creation_url`, and `token_prefix` for `pat_paste`-mode plugins. */
  authConfig: { mode: AuthMode; [key: string]: unknown };
  status: PluginStatus;
  featured?: boolean;
  liveCallable?: boolean;
  /** Display name of the connected CLI that is used before this plugin. */
  coveredByCli?: string;
  unavailableReason?: string;
  unavailableReasonCode?: string;
  longevity: Longevity;
  longevityNote?: string;
  /** Undefined only in hand-built fixtures; the catalog always states it. */
  acceptance?: Acceptance;
  oauthClientFamily?: string;
  reauthReason?: ReauthReason | string;
  reauthAt?: string;
  refreshExpiresAt?: string;
  oauthClientConfigured: boolean;
  /** Expert token fallback (browser-primary plugins only). */
  fallbackAuth?: PatPasteAuthDetail | null;
  /** True when the browser flow can start with no user setup. Optional so
   *  older fixtures keep compiling; undefined means "not browser-ready". */
  browserReady?: boolean;
  /** Honest banner shown when the token dialog opens as a fallback. */
  fallbackNotice?: string | null;
  /** True for a plugin installed from the community marketplace. */
  fromMarketplace: boolean;
  /** True for a plugin the owner uploaded here — no registry, no review. */
  selfUploaded: boolean;
  publisher?: string;
  sourceUrl?: string;
  /** Remote MCP address, shown for plugins the owner added by URL. */
  mcpUrl?: string;
  readOnlySupported?: boolean;
  readOnly?: boolean;
  grantReadOnly?: boolean | null;
}

export interface ConnectHandlers {
  // Returns a promise for the in-flight connect so the per-row button can lock
  // itself (spinner + disabled) until the flow has launched — see
  // ConnectIconButton. A void return (e.g. pat_paste opening a modal) is fine.
  onConnect: (p: Plugin) => void | Promise<void>;
  onDisconnect: (id: string) => void;
}
