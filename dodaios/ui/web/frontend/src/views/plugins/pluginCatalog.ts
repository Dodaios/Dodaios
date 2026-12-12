import { useMemo } from "react";
import { type QueryClient, useQuery } from "@tanstack/react-query";
import type {
  CatalogPlugin,
  CatalogResponse,
  PatPasteAuthDetail,
  Plugin,
  PluginStatus,
} from "@/views/plugins/pluginTypes";

/** Publish the status that a connect/disconnect endpoint has already committed.
 *
 * OAuth completion used to only invalidate the catalog query. That leaves the
 * old card visible while an embedded WebView waits for the follow-up request,
 * so a successful Gmail login can still look disconnected long enough for the
 * user to start a second login. Update the canonical query cache immediately,
 * then let a background refetch reconcile the remaining runtime metadata.
 */
export function cachePluginStatus(
  queryClient: QueryClient,
  pluginId: string,
  status: PluginStatus,
): void {
  queryClient.setQueryData<CatalogResponse>(
    ["marketplace-plugins"],
    (catalog) => {
      if (!catalog) return catalog;
      let found = false;
      const plugins = catalog.plugins.map((plugin) => {
        if (plugin.id !== pluginId) return plugin;
        found = true;
        return {
          ...plugin,
          status,
          reauth_reason: null,
          reauth_at: null,
          refresh_expires_at: null,
          ...(status === "not_connected" ? { live_callable: false } : {}),
        };
      });
      if (!found) return catalog;
      return {
        ...catalog,
        plugins,
        connected: plugins.filter((plugin) => plugin.status === "connected").length,
      };
    },
  );
}

export function adapt(p: CatalogPlugin): Plugin {
  return {
    id: p.id,
    name: p.display_name,
    description: p.description,
    category: p.category,
    logoSlug: p.logo_slug,
    logoColor: p.logo_color ?? undefined,
    logoUrl: p.logo_url ?? undefined,
    authMode: p.auth.mode,
    authConfig: p.auth,
    status: p.status,
    featured: p.featured ?? false,
    liveCallable: p.live_callable ?? false,
    coveredByCli: p.covered_by_cli ? (p.covered_by_cli_label || p.covered_by_cli) : undefined,
    unavailableReason: p.unavailable_reason ?? undefined,
    unavailableReasonCode: p.unavailable_reason_code ?? undefined,
    longevity: p.longevity ?? "self_renewing",
    longevityNote: p.longevity_note ?? undefined,
    acceptance: p.acceptance ?? "preview",
    oauthClientFamily: p.oauth_client_family ?? undefined,
    reauthReason: p.reauth_reason ?? undefined,
    reauthAt: p.reauth_at ?? undefined,
    refreshExpiresAt: p.refresh_expires_at ?? undefined,
    oauthClientConfigured: p.oauth_client_configured ?? false,
    fallbackAuth:
      p.fallback_auth != null && typeof p.fallback_auth === "object"
        ? (p.fallback_auth as unknown as PatPasteAuthDetail)
        : null,
    browserReady: p.auth_standard?.ready ?? p.oauth_client_configured ?? false,
    fromMarketplace: p.source === "community",
    selfUploaded: p.source === "local",
    publisher: p.publisher ?? undefined,
    sourceUrl: p.source_url ?? undefined,
    mcpUrl: typeof p.mcp_server?.url === "string" ? p.mcp_server.url : undefined,
    readOnlySupported: p.read_only_supported ?? false,
    readOnly: p.read_only ?? false,
    grantReadOnly: p.grant_read_only ?? null,
  };
}

/** The plugin catalog as one shared, polled query. Every surface of the section
 *  reads it through this hook, so a connection made on one page is seen by the
 *  sidebar and the directory at the same moment. */
export function usePluginCatalog() {
  const query = useQuery({
    queryKey: ["marketplace-plugins"],
    queryFn: fetchCatalog,
    refetchInterval: 30_000,
  });
  const plugins = useMemo<Plugin[]>(
    () => query.data?.plugins.map(adapt) ?? [],
    [query.data],
  );
  return { ...query, plugins };
}

export async function fetchCatalog(): Promise<CatalogResponse> {
  // `cache: "no-store"` forces the embedded WebView2 (desktop app) to bypass
  // its HTTP cache on every fetch. The server already sends
  // `Cache-Control: no-store`, but that only stops NEW caching — it does not
  // evict an entry WebView2 had already frozen. Result: the desktop window kept
  // serving a stale plugin list (a freshly-connected plugin still showed as
  // "not connected") while a normal browser tab showed the truth. Bypassing the
  // client cache here is the half that actually clears the residual entry.
  const res = await fetch("/api/marketplace/plugins", { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}


/** Section order for the store, straight from the catalog. Any category the
 *  backend serves that the order does not mention is appended, so a new
 *  category needs no frontend release. */
export function orderedCategories(
  catalog: CatalogResponse | undefined,
  plugins: Plugin[],
): string[] {
  const declared = catalog?.category_order ?? [];
  const present = new Set(plugins.map((p) => p.category));
  const known = declared.filter((c) => present.has(c));
  const extra = [...present].filter((c) => !declared.includes(c)).sort();
  return [...known, ...extra];
}
