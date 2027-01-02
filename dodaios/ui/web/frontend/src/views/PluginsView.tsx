import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEventStore } from "@/store/events";
import { CommunityTab } from "@/views/PluginsCommunity";
import { Breadcrumbs, type Crumb, PluginBrowse } from "@/views/plugins/PluginBrowse";
import type { PluginScope } from "@/views/plugins/sections";
import { PluginUploadDialog } from "@/views/PluginUploadDialog";
import { AddConnectorDialog, AddPluginTabs, type AddPluginMode } from "@/views/AddConnectorDialog";
import { PLUGIN_FOCUS_EVENT, takePluginFocus } from "@/lib/customConnector";
import { fill, translate, useLocaleChunk } from "@/i18n";
import { ScrollArea } from "@/components/ui/scroll-area";
import { BackLink } from "@/components/extensions/primitives";
import { warnUnreadableCopy, warnUnreadableStore } from "@/lib/unreadableCopy";
import { clearPluginPrewarm, prewarmPluginConnect } from "@/hooks/useSignIn";
import {
  openExternalTabNow,
  reserveExternalTab,
  safeTabHttpUrl,
  type ReservedExternalTab,
} from "@/lib/openExternalTab";
import { DeviceCodeDialog, OAuthRedirectDialog } from "@/views/plugins/OAuthDialogs";
import { DisconnectConfirmDialog, RemovePluginDialog } from "@/views/plugins/ConfirmDialogs";
import { InstanceBrowserDialog, PatConnectDialog } from "@/views/plugins/PatConnectDialog";
import { PkceConnectDialog } from "@/views/plugins/PkceConnectDialog";
import { PluginDetail } from "@/views/plugins/PluginDetail";
import { oauthClientFamily, supportsOwnClient } from "@/views/plugins/oauthClient";
import {
  adapt,
  cachePluginStatus,
  fetchCatalog,
  orderedCategories,
  usePluginCatalog,
} from "@/views/plugins/pluginCatalog";
import type { CatalogResponse, Plugin, PluginStatus } from "@/views/plugins/pluginTypes";
import { AttentionBanner } from "@/views/plugins/reauthNotes";

// What other files import from this path keeps working.
export type { Plugin } from "@/views/plugins/pluginTypes";
export { PatConnectDialog } from "@/views/plugins/PatConnectDialog";
export { PkceConnectDialog } from "@/views/plugins/PkceConnectDialog";
export { capabilityLines } from "@/views/plugins/PluginDetail";
export { supportsOwnClient } from "@/views/plugins/oauthClient";
export { usePluginCatalog } from "@/views/plugins/pluginCatalog";
export { useConnectLock } from "@/views/plugins/connectHooks";
export { BrandTile, LongevityBadge, PreviewBadge } from "@/views/plugins/pluginMarks";
export {
  categoryLabel,
  matchesNamePrefix,
  matchesQuery,
  searchPlugins,
  sortPluginsByName,
} from "@/views/plugins/pluginSearch";
import { useNavState } from "@/store/viewHistory";
export { cliPrecedenceText, pluginStatusLabel, unavailableReasonText } from "@/views/plugins/pluginText";
export { GrantExpiry, ReauthExplanation } from "@/views/plugins/reauthNotes";

const CustomApisView = lazy(() => import("@/views/CustomApisView").then((module) => ({ default: module.CustomApisView })));

/** The order the directory lists its category sections in. A category the
 *  catalog serves but this list does not name follows in catalog order. */
const DIRECTORY_CATEGORY_ORDER = [
  "Calendar & Mail", "Files & Photos", "Knowledge & Reading", "Messaging",
  "Lists & Tasks", "Developer", "Media & Creativity", "Home & Devices",
];

export function PluginsView({
  selectedId: controlledId,
  onSelect,
}: {
  /** The open plugin page, when the surrounding frame owns the selection (its
   *  sidebar opens installed plugins). Left out, the view keeps its own. */
  selectedId?: string | null;
  onSelect?: (id: string | null) => void;
} = {}) {
  const qc = useQueryClient();
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const [view, setView] = useState<"list" | "community" | "custom-apis">("list");
  const [ownSelectedId, setOwnSelectedId] = useNavState<string | null>("settings", "settings-plugin-open", null);
  const selectedId = controlledId !== undefined ? controlledId : ownSelectedId;
  const setSelectedId = (id: string | null) => {
    setOwnSelectedId(id);
    onSelect?.(id);
  };
  const [scope, setScope] = useState<PluginScope>("catalog");
  // The section whose full list is open; null on the directory's home page.
  const [sectionId, setSectionId] = useNavState<string | null>("plugins", "plugins-section", null);
  // The installed list with its connection states, instead of the directory.
  const [managing, setManaging] = useState(false);
  // Which half of the "Add a plugin" dialog is open: a server URL or a folder.
  const [addMode, setAddMode] = useState<AddPluginMode | null>(null);
  const [removingPlugin, setRemovingPlugin] = useState<Plugin | null>(null);
  const pushToast = useEventStore((s) => s.pushToast);
  useLocaleChunk("marketplace");
  // Another surface (the composer's Add menu, a rail notice) asked for one plugin's page.
  useEffect(() => {
    const applyFocus = () => {
      const focus = takePluginFocus();
      if (!focus) return;
      setView("list");
      setSelectedId(focus);
    };
    applyFocus();
    window.addEventListener(PLUGIN_FOCUS_EVENT, applyFocus);
    return () => window.removeEventListener(PLUGIN_FOCUS_EVENT, applyFocus);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [query, setQuery] = useState("");
  const [connectingPlugin, setConnectingPlugin] = useState<Plugin | null>(null);
  const [instancePlugin, setInstancePlugin] = useState<Plugin | null>(null);
  // Browser plugin awaiting publisher readiness or an optional expert override.
  const [connectFailure, setConnectFailure] = useState<string | null>(null);
  const [pkceSetupPlugin, setPkceSetupPlugin] = useState<Plugin | null>(null);
  // True when the pre-connect dialog was opened on purpose to enter an own
  // OAuth client, so the client form starts expanded even for a ready flow.
  const [pkceOwnClient, setPkceOwnClient] = useState(false);
  // Why the pre-connect dialog opened, when the backend already told us (the
  // provider stopped accepting the built-in client). Null keeps the default.
  const [pkceNotice, setPkceNotice] = useState<string | null>(null);
  // Plugin awaiting a "really disconnect?" confirmation. Removing a plugin is
  // destructive (tokens dropped, brain tools re-expanded), so it must ask first.
  const [disconnectingPlugin, setDisconnectingPlugin] = useState<Plugin | null>(null);
  const { data, isLoading, error, refetch, isFetching, plugins: allPlugins } =
    usePluginCatalog();

  const publishPluginStatus = (pluginId: string, status: PluginStatus) => {
    cachePluginStatus(qc, pluginId, status);
    void qc.refetchQueries({ queryKey: ["marketplace-plugins"] });
  };

  const connectMutation = useMutation({
    mutationFn: async ({
      pluginId,
      token,
      allowedUserId,
      instanceUrl,
    }: {
      pluginId: string;
      token: string;
      allowedUserId?: number | null;
      instanceUrl?: string | null;
    }) => {
      const body: {
        token: string;
        allowed_user_id?: number;
        instance_url?: string;
      } = { token };
      if (allowedUserId != null) body.allowed_user_id = allowedUserId;
      if (instanceUrl) body.instance_url = instanceUrl;
      const res = await fetch(`/api/marketplace/plugins/${pluginId}/connect/pat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        if (res.status === 500) void warnUnreadableStore();
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `connect failed (HTTP ${res.status})`);
      }
      return res.json();
    },
    onSuccess: (_result, variables) => {
      publishPluginStatus(variables.pluginId, "connected");
      setConnectingPlugin(null);
    },
  });

  const disconnectMutation = useMutation({
    mutationFn: async (pluginId: string) => {
      const res = await fetch(`/api/marketplace/plugins/${pluginId}`, { method: "DELETE" });
      if (res.status === 500) void warnUnreadableStore();
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail ?? `HTTP ${res.status}`);
      return warnUnreadableCopy(body);
    },
    onSuccess: (_result, pluginId) => {
      publishPluginStatus(pluginId, "not_connected");
      setDisconnectingPlugin(null);
    },
  });

  const readOnlyMutation = useMutation({
    mutationFn: async ({ pluginId, readOnly }: { pluginId: string; readOnly: boolean }) => {
      const res = await fetch(`/api/marketplace/plugins/${encodeURIComponent(pluginId)}/read-only`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ read_only: readOnly }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      return res.json() as Promise<{ ok: boolean; plugin_id: string; read_only: boolean }>;
    },
    onSuccess: (_result, { pluginId, readOnly }) => {
      qc.setQueryData<CatalogResponse>(["marketplace-plugins"], (catalog) => {
        if (!catalog) return catalog;
        return {
          ...catalog,
          plugins: catalog.plugins.map((item) =>
            item.id === pluginId ? { ...item, read_only: readOnly } : item,
          ),
        };
      });
      void qc.invalidateQueries({ queryKey: ["marketplace-plugins"] });
    },
    onError: (err) => {
      pushToast(
        "error",
        err instanceof Error ? err.message : translate("plugins_view.err_save_settings"),
      );
    },
  });

  // OAuth-redirect flow (DCR): kick off /connect/start, open URL in browser,
  // long-poll /connect/poll until done.
  const oauthStart = useMutation({
    mutationFn: async ({ pluginId, instanceUrl }: { pluginId: string; instanceUrl?: string }) => {
      const res = await fetch(
        `/api/marketplace/plugins/${pluginId}/connect/start`,
        instanceUrl
          ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ instance_url: instanceUrl }) }
          : { method: "POST" },
      );
      if (!res.ok) {
        const err = (await res.json().catch(() => ({ detail: `HTTP ${res.status}` }))) as {
          error_code?: string;
          error?: string;
          detail?: string;
        };
        // The backend serves `{detail}` for HTTP errors; OAuth handlers use
        // `{error_code}`. Prefer the code for known flows so the dialog can
        // map it, otherwise surface the human-readable detail instead of a
        // bare "unknown" (e.g. the 409 publisher-provisioning message).
        throw new Error(err.error_code ?? err.error ?? err.detail ?? `HTTP ${res.status}`);
      }
      return res.json() as Promise<{
        flow_id: string;
        plugin_id: string;
        kind: "browser_redirect" | "device_flow" | "local";
        open_url: string | null;
        redirect_uri: string | null;
        user_code?: string | null;
        verification_uri?: string | null;
        verification_uri_complete?: string | null;
        expires_at_ms: number | null;
      }>;
    },
  });

  const [oauthSession, setOauthSession] = useState<{
    flowId: string;
    pluginId: string;
    pluginName: string;
    openUrl: string;
    redirectUri: string | null;
  } | null>(null);

  const [pendingBrowserIds, setPendingBrowserIds] = useState<Set<string>>(() => new Set());
  const pollTimersRef = useRef<Map<string, number>>(new Map());

  useEffect(() => {
    const timers = pollTimersRef.current;
    return () => {
      for (const timer of timers.values()) {
        window.clearTimeout(timer);
      }
      timers.clear();
    };
  }, []);

  const stopBackgroundOAuthFlow = useCallback((pluginId: string) => {
    const timer = pollTimersRef.current.get(pluginId);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      pollTimersRef.current.delete(pluginId);
    }
    setPendingBrowserIds((prev) => {
      if (!prev.has(pluginId)) return prev;
      const next = new Set(prev);
      next.delete(pluginId);
      return next;
    });
  }, []);

  const startBackgroundOAuthFlow = useCallback(
    ({ flowId, pluginId, pluginName }: { flowId: string; pluginId: string; pluginName: string }) => {
      stopBackgroundOAuthFlow(pluginId);
      setPendingBrowserIds((prev) => {
        const next = new Set(prev);
        next.add(pluginId);
        return next;
      });
      const startedAt = Date.now();
      const pollOnce = async () => {
        try {
          const res = await fetch(
            `/api/marketplace/plugins/${encodeURIComponent(pluginId)}/connect/poll/${encodeURIComponent(flowId)}`,
            { cache: "no-store" },
          );
          if (res.status === 404) {
            stopBackgroundOAuthFlow(pluginId);
            return;
          }
          if (res.ok) {
            const data = (await res.json()) as {
              state?: "pending" | "connected" | "error";
              error?: string;
            };
            if (data.state === "connected") {
              stopBackgroundOAuthFlow(pluginId);
              cachePluginStatus(qc, pluginId, "connected");
              void qc.refetchQueries({ queryKey: ["marketplace-plugins"] });
              pushToast(
                "success",
                fill(translate("plugins_view.plugin_connected"), { plugin: pluginName }),
              );
              return;
            }
            if (data.state === "error") {
              stopBackgroundOAuthFlow(pluginId);
              setConnectFailure(data.error ?? translate("plugins_view.unknown_error"));
              return;
            }
          }
        } catch {
          // Transient poll error; retry on the next tick.
        }
        if (Date.now() - startedAt > 15 * 60_000) {
          stopBackgroundOAuthFlow(pluginId);
          return;
        }
        const nextTimer = window.setTimeout(() => void pollOnce(), 1000);
        pollTimersRef.current.set(pluginId, nextTimer);
      };
      const initialTimer = window.setTimeout(() => void pollOnce(), 0);
      pollTimersRef.current.set(pluginId, initialTimer);
    },
    [pushToast, qc, stopBackgroundOAuthFlow],
  );

  const canPrewarmConnect = useCallback(
    (p: Plugin) =>
      p.status !== "connected" &&
      !p.unavailableReason &&
      !p.fromMarketplace &&
      !p.selfUploaded &&
      (p.authMode === "hosted_mcp_oauth_dcr" ||
        (p.authMode === "oauth_device_flow" &&
          Boolean(p.browserReady ?? p.oauthClientConfigured))),
    [],
  );

  const prepareConnect = useCallback(
    (p: Plugin) => {
      if (!canPrewarmConnect(p)) return;
      prewarmPluginConnect(p.id);
    },
    [canPrewarmConnect],
  );

  const [deviceSession, setDeviceSession] = useState<{
    flowId: string;
    pluginId: string;
    pluginName: string;
    userCode: string;
    verificationUri: string;
    verificationUriComplete: string | null;
    expiresAtMs: number | null;
  } | null>(null);

  // Kick off the real OAuth handshake: /connect/start, open the URL, then the
  // dialog long-polls /connect/poll. Shared by the DCR/device path (called
  // directly) and the PKCE path (called by the pre-connect dialog's Continue).
  const startOAuthFlow = async (
    p: Plugin,
    instanceUrl?: string,
    reservedTab?: ReservedExternalTab,
  ): Promise<boolean> => {
    setConnectFailure(null);
    clearPluginPrewarm(p.id);
    const expectsBrowser = p.authMode !== "local" && p.authMode !== "hosted_mcp_open";
    const pendingTab = reservedTab ?? (expectsBrowser ? reserveExternalTab() : null);
    const openUrl = (url: string) => (pendingTab ? pendingTab.open(url) : openExternalTabNow(url));
    try {
      const r = await oauthStart.mutateAsync({ pluginId: p.id, instanceUrl });
      if (r.kind === "local") {
        pendingTab?.cancel();
        await qc.invalidateQueries({ queryKey: ["marketplace-plugins"] });
        return true;
      }
      if (r.kind === "device_flow") {
        // GitHub-style: open the verification page right away (preferring
        // verification_uri_complete when supplied, otherwise verification_uri
        // so providers like GitHub that omit the complete URI still open the
        // browser) and show the user_code dialog so the user can enter it.
        const verifyUrl = r.verification_uri || r.open_url || "";
        const verifyUrlComplete = r.verification_uri_complete || null;
        const userCode = r.user_code || "";
        if (!verifyUrl || !userCode) {
          pendingTab?.cancel();
          setConnectFailure(translate("plugins_view.err_session_failed"));
          return false;
        }
        setDeviceSession({
          flowId: r.flow_id,
          pluginId: r.plugin_id,
          pluginName: p.name,
          userCode,
          verificationUri: verifyUrl,
          verificationUriComplete: verifyUrlComplete,
          expiresAtMs: r.expires_at_ms,
        });
        await openUrl(verifyUrlComplete || verifyUrl);
        return true;
      }
      if (!r.open_url) {
        pendingTab?.cancel();
        setConnectFailure(translate("plugins_view.err_signin_page_unavailable"));
        return false;
      }
      // Open the provider sign-in page straight in the browser with no
      // intermediate modal popup. Poll in the background and flip the plugin to
      // Connected as soon as the callback lands. Only show OAuthRedirectDialog
      // when the browser could not be launched (headless host / blocked popup)
      // so the user still gets a copyable link and manual retry button.
      const opened = await openUrl(r.open_url);
      if (opened) {
        startBackgroundOAuthFlow({
          flowId: r.flow_id,
          pluginId: r.plugin_id,
          pluginName: p.name,
        });
      } else {
        setOauthSession({
          flowId: r.flow_id,
          pluginId: r.plugin_id,
          pluginName: p.name,
          openUrl: r.open_url,
          redirectUri: r.redirect_uri ?? null,
        });
      }
      return true;
    } catch (e) {
      pendingTab?.cancel();
      const code = e instanceof Error ? e.message : "connect_failed";
      if (code === "client_rejected") {
        // The provider no longer knows the built-in client, so retrying the
        // browser sign-in can never work. Offer what does: the person's own
        // client, and the token fallback when the plugin has one.
        if (supportsOwnClient(p) || p.fallbackAuth) {
          const family = oauthClientFamily(p)?.label ?? translate("plugins_view.provider_fallback");
          setPkceOwnClient(true);
          setPkceNotice(fill(translate("plugins_view.client_rejected_notice"), { plugin: p.name, family }));
          setPkceSetupPlugin({ ...p, browserReady: false, oauthClientConfigured: false });
        } else {
          setConnectFailure(translate("plugins_view.err_client_rejected"));
        }
        return false;
      }
      const messages: Record<string, string> = {
        denied: translate("plugins_view.err_denied"),
        timeout: translate("plugins_view.err_timeout"),
        provider_unreachable: translate("plugins_view.err_provider_unreachable"),
        port_in_use: translate("plugins_view.err_port_in_use"),
        misconfigured: translate("plugins_view.err_misconfigured"),
      };
      // Known OAuth codes map to a short sentence; anything else is already a
      // backend-provided human-readable detail (e.g. the 409 provisioning
      // note) and is shown verbatim instead of a generic fallback.
      setConnectFailure(messages[code] ?? code);
      return false;
    } finally {
      pendingTab?.cancel();
    }
  };

  const cancelOAuthSession = (session: {
    flowId: string;
    pluginId: string;
  }) => {
    void fetch(
      `/api/marketplace/plugins/${session.pluginId}/connect/${session.flowId}`,
      { method: "DELETE" },
    )
      .catch(() => undefined)
      .finally(() => {
        qc.invalidateQueries({ queryKey: ["marketplace-plugins"] });
      });
  };

  /** Open the expert token fallback for a browser-primary plugin. The
   *  browser flow stays the default everywhere else; this is only the
   *  collapsed alternative while the publisher client is pending. */
  const openFallback = (p: Plugin, notice?: string) => {
    if (!p.fallbackAuth) return;
    setConnectingPlugin({
      ...p,
      authMode: "pat_paste",
      authConfig: { ...p.fallbackAuth, mode: "pat_paste" },
      fallbackNotice:
        notice ?? translate("plugins_view.fallback_notice"),
    });
  };

  const handleConnect = async (p: Plugin, opts?: { autoOpenPat?: boolean }) => {
    setConnectFailure(null);
    if (p.unavailableReason) return;
    if (p.authMode === "instance_browser") {
      setInstancePlugin(p);
      return;
    }
    if (p.authMode === "pat_paste") {
      const tokenUrl =
        typeof p.authConfig.token_creation_url === "string"
          ? safeTabHttpUrl(p.authConfig.token_creation_url)
          : null;
      const autoOpenPat = opts?.autoOpenPat ?? true;
      const isBuiltIn = !p.fromMarketplace && !p.selfUploaded;
      if (tokenUrl && autoOpenPat && isBuiltIn) {
        void openExternalTabNow(tokenUrl);
      }
      setConnectingPlugin(p);
      return;
    }
    // The pre-connect dialog is only for browser flows whose shared client is
    // still pending (!browserReady): it explains the wait and offers the
    // collapsed expert token fallback. A provisioned browser flow (PKCE or
    // device) goes straight to /connect/start so the provider opens at once —
    // the standard is "Connect → provider opens", not "Connect → setup form".
    // An already-stored own OAuth client is still picked up by the backend's
    // resolve step, so skipping the form loses no expert path.
    if (
      (p.authMode === "oauth_pkce_loopback" || p.authMode === "oauth_device_flow") &&
      !p.browserReady
    ) {
      setPkceOwnClient(false);
      setPkceSetupPlugin(p);
      return;
    }
    if (
      p.authMode === "hosted_mcp_oauth_dcr" ||
      p.authMode === "hosted_mcp_open" ||
      p.authMode === "local" ||
      p.authMode === "oauth_device_flow" ||
      p.authMode === "oauth_pkce_loopback"
    ) {
      await startOAuthFlow(p);
      return;
    }
    // hosted_mcp_allowlist (Vercel v2) — needs cloud proxy, deferred.
    setConnectFailure(translate("plugins_view.err_pending_publisher"));
  };

  // Expert path to run a browser flow through the user's own OAuth client.
  // Connect skips the pre-connect dialog when the publisher client is ready,
  // so this is the way to reach the client form in that case (#1217).
  const handleOwnClient = (p: Plugin) => {
    setConnectFailure(null);
    if (p.unavailableReason || !supportsOwnClient(p)) return;
    setPkceOwnClient(true);
    setPkceSetupPlugin(p);
  };

  const handleDisconnect = (id: string) =>
    setDisconnectingPlugin(allPlugins.find((p) => p.id === id) ?? null);

  // A fresh install is never usable yet — installed ≠ connected. Bring the
  // new card into view and immediately run its connect flow, so the provider
  // opens in the browser and the card stays "Not connected" until the OAuth
  // callback completes AND the verification check passes. Never marks the
  // card connected optimistically.
  const handleFreshInstall = async (pluginId: string) => {
    setView("list");
    setScope("yours");
    setSectionId(null);
    setManaging(false);
    setQuery("");
    try {
      const fresh = await fetchCatalog();
      qc.setQueryData<CatalogResponse>(["marketplace-plugins"], fresh);
      const found = fresh.plugins.map(adapt).find((p) => p.id === pluginId);
      if (found) {
        await handleConnect(found, { autoOpenPat: false });
        return;
      }
    } catch {
      // Fall through to a plain refetch: the card still lands in Installed.
    }
    void qc.refetchQueries({ queryKey: ["marketplace-plugins"] });
  };
  const categoryOrder = useMemo(() => {
    const served = orderedCategories(data, allPlugins);
    const ranked = DIRECTORY_CATEGORY_ORDER.filter((c) => served.includes(c));
    return [...ranked, ...served.filter((c) => !ranked.includes(c))];
  }, [data, allPlugins]);
  // Every plugin that needs a reconnect (revoked/expired token) or errored —
  // the ones the "needs attention" banner names.
  const attentionPlugins = useMemo(
    () =>
      allPlugins.filter(
        (p) => p.status === "needs_reauth" || p.status === "error",
      ),
    [allPlugins],
  );

  const selectedPlugin = selectedId
    ? allPlugins.find((p) => p.id === selectedId) ?? null
    : null;

  const dialogs = (
    <>
      {connectFailure && (
        <div role="alertdialog" aria-modal="true" aria-label={translate("plugins_view.connection_unavailable")} className="fixed inset-0 z-[60] flex items-center justify-center bg-scrim/70">
          <div className="max-w-md rounded-lg bg-popover p-5 text-sm text-foreground shadow-float">
            <h2 className="font-semibold">{translate("plugins_view.connection_unavailable")}</h2>
            <p className="mt-2">{connectFailure}</p>
            <button type="button" onClick={() => setConnectFailure(null)} className="mt-4 rounded-md border border-border px-3 py-1.5">{translate("common.close")}</button>
          </div>
        </div>
      )}
      <AddConnectorDialog
        open={addMode === "connector"}
        onClose={() => setAddMode(null)}
        tabs={<AddPluginTabs mode="connector" onChange={setAddMode} />}
        onAdded={(result) => {
          setAddMode(null);
          pushToast(
            "success",
            fill(translate("plugins_view.plugin_added"), { plugin: result.plugin.display_name }),
          );
          void handleFreshInstall(result.plugin.id);
        }}
      />
      <PluginUploadDialog
        open={addMode === "folder"}
        onClose={() => setAddMode(null)}
        tabs={<AddPluginTabs mode="folder" onChange={setAddMode} />}
        onInstalled={(id) => {
          setAddMode(null);
          void handleFreshInstall(id);
        }}
      />

      {removingPlugin && (
        <RemovePluginDialog
          plugin={removingPlugin}
          onCancel={() => setRemovingPlugin(null)}
          onRemoved={() => {
            const name = removingPlugin.name;
            setRemovingPlugin(null);
            setSelectedId(null);
            pushToast("success", fill(translate("plugins_view.plugin_removed"), { plugin: name }));
            void qc.refetchQueries({ queryKey: ["marketplace-plugins"] });
          }}
        />
      )}

      {connectingPlugin && (
        <PatConnectDialog
          plugin={connectingPlugin}
          notice={connectingPlugin.fallbackNotice ?? null}
          onClose={() => {
            setConnectingPlugin(null);
            connectMutation.reset();
          }}
          onSubmit={(token, allowedUserId, instanceUrl) =>
            connectMutation.mutate({
              pluginId: connectingPlugin.id,
              token,
              allowedUserId,
              instanceUrl,
            })
          }
          isPending={connectMutation.isPending}
          errorMessage={
            connectMutation.error instanceof Error
              ? connectMutation.error.message
              : null
          }
        />
      )}

      {instancePlugin && (
        <InstanceBrowserDialog
          plugin={instancePlugin}
          isPending={oauthStart.isPending}
          onClose={() => setInstancePlugin(null)}
          onSubmit={async (url) => {
            if (await startOAuthFlow(instancePlugin, url)) setInstancePlugin(null);
          }}
        />
      )}

      {pkceSetupPlugin && (
        <PkceConnectDialog
          plugin={pkceSetupPlugin}
          ownClientOpen={pkceOwnClient}
          notice={pkceNotice}
          onClose={() => {
            setPkceSetupPlugin(null);
            setPkceNotice(null);
          }}
          onProceed={(tab) => startOAuthFlow(pkceSetupPlugin, undefined, tab)}
          onUseFallback={
            pkceSetupPlugin.fallbackAuth
              ? () => {
                  const cur = pkceSetupPlugin;
                  setPkceSetupPlugin(null);
                  setPkceNotice(null);
                  openFallback(cur);
                }
              : null
          }
        />
      )}

      {disconnectingPlugin && (
        <DisconnectConfirmDialog
          plugin={disconnectingPlugin}
          isPending={disconnectMutation.isPending}
          onCancel={() => {
            setDisconnectingPlugin(null);
            disconnectMutation.reset();
          }}
          onConfirm={() => disconnectMutation.mutate(disconnectingPlugin.id)}
          errorMessage={
            disconnectMutation.error instanceof Error
              ? disconnectMutation.error.message
              : null
          }
        />
      )}

      {oauthSession && (
        <OAuthRedirectDialog
          flowId={oauthSession.flowId}
          pluginId={oauthSession.pluginId}
          pluginName={oauthSession.pluginName}
          openUrl={oauthSession.openUrl}
          redirectUri={oauthSession.redirectUri}
          onClose={() => {
            cancelOAuthSession(oauthSession);
            setOauthSession(null);
          }}
          onSuccess={() => {
            setOauthSession(null);
          }}
        />
      )}

      {deviceSession && (
        <DeviceCodeDialog
          flowId={deviceSession.flowId}
          pluginId={deviceSession.pluginId}
          pluginName={deviceSession.pluginName}
          userCode={deviceSession.userCode}
          verificationUri={deviceSession.verificationUri}
          verificationUriComplete={deviceSession.verificationUriComplete}
          expiresAtMs={deviceSession.expiresAtMs}
          onClose={() => {
            cancelOAuthSession(deviceSession);
            setDeviceSession(null);
          }}
          onSuccess={() => {
            setDeviceSession(null);
          }}
        />
      )}
    </>
  );

  // Each page of the section starts at the top: the scroll area is keyed on
  // what it shows, so opening a plugin never lands mid-page.
  const pageKey = view !== "list"
    ? view
    : selectedId ? `plugin:${selectedId}` : managing ? "manage" : sectionId ?? "home";
  const shell = (content: React.ReactNode) => (
    <div className="flex h-full min-h-0 flex-col bg-transparent">
      <ScrollArea key={pageKey} className="flex-1">
        <div className="mx-auto w-full max-w-[1040px] px-6 pb-14 pt-10 sm:px-10">{content}</div>
      </ScrollArea>
      {dialogs}
    </div>
  );
  const directoryCrumb: Crumb = {
    label: translate("plugins_view.title"),
    onClick: () => {
      setView("list");
      setSelectedId(null);
      setSectionId(null);
      setManaging(false);
      setQuery("");
    },
  };

  // ---- Plugin page ---------------------------------------------------------
  // Checked before the community and API pages: the sidebar opens a plugin
  // from wherever the directory currently is.
  if (selectedId) {
    // Back returns to the list the page was opened from, as it was left: a
    // section, the installed list, or the results of a search.
    const back = () => setSelectedId(null);
    return shell(
      selectedPlugin ? (
        <PluginDetail
          key={selectedPlugin.id}
          plugin={selectedPlugin}
          onBack={back}
          onConnect={handleConnect}
          onDisconnect={handleDisconnect}
          onRemove={setRemovingPlugin}
          onOwnClient={handleOwnClient}
          onToggleReadOnly={(plugin, readOnly) =>
            readOnlyMutation.mutate({ pluginId: plugin.id, readOnly })
          }
          readOnlyBusy={readOnlyMutation.isPending}
          onPrepareConnect={prepareConnect}
          connecting={pendingBrowserIds.has(selectedPlugin.id)}
        />
      ) : (
        <>
          <BackLink label={translate("common.back")} onClick={back} />
          <p className="mt-6 text-sm text-muted-foreground">
            {isLoading ? translate("plugins_view.loading") : translate("plugins_view.not_found")}
          </p>
        </>
      ),
    );
  }

  // ---- Own HTTP APIs and the community marketplace -------------------------
  if (view === "custom-apis") {
    return shell(<Suspense fallback={<p>{translate("custom_apis.loading")}</p>}>
      <CustomApisView onBack={() => setView("list")} />
    </Suspense>);
  }

  if (view === "community") {
    return shell(
      <>
        <Breadcrumbs crumbs={[directoryCrumb, { label: translate("plugins_view.add_community") }]} />
        <div className="mt-6">
          <CommunityTab onInstalled={(name) => void handleFreshInstall(name)} />
        </div>
      </>,
    );
  }

  // ---- Directory -----------------------------------------------------------
  return shell(
    <PluginBrowse
      plugins={allPlugins}
      categoryOrder={categoryOrder}
      loading={isLoading}
      error={error instanceof Error ? error.message : null}
      refreshing={isFetching}
      onRefresh={() => void refetch()}
      scope={scope}
      onScope={setScope}
      sectionId={sectionId}
      onSection={setSectionId}
      query={query}
      onQuery={setQuery}
      managing={managing}
      onManage={setManaging}
      onAdd={setAddMode}
      onCommunity={() => setView("community")}
      onMarketplace={() => setActiveSection("marketplace")}
      onCustomApis={() => setView("custom-apis")}
      onOpen={setSelectedId}
      onConnect={handleConnect}
      onDisconnect={handleDisconnect}
      onRemove={setRemovingPlugin}
      onPrepareConnect={prepareConnect}
      connectingPluginIds={pendingBrowserIds}
      banner={
        <AttentionBanner
          plugins={attentionPlugins}
          onJump={() => {
            const target = attentionPlugins[0];
            if (target) setSelectedId(target.id);
          }}
        />
      }
    />,
  );
}
