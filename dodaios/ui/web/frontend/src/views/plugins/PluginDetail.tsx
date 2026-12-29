import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronDown,
  ExternalLink,
  KeyRound,
  Loader2,
  MoreHorizontal,
  RotateCw,
  Trash2,
  X,
} from "lucide-react";
import { fill, translate } from "@/i18n";
import {
  ActionMenu,
  BackLink,
  FactRows,
  IconButton,
  Panel,
  SoftButton,
} from "@/components/extensions/primitives";
import { FileCard, type CardFile } from "@/components/extensions/FileCard";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { MarketplaceBadge } from "@/components/MarketplaceBadge";
import { openExternalUrl } from "@/lib/openExternal";
import { SlackChatCard } from "@/views/plugins/SlackChatCard";
import { useConnectLock } from "@/views/plugins/connectHooks";
import { oauthClientFamily, supportsOwnClient } from "@/views/plugins/oauthClient";
import { BrandTile, PreviewBadge } from "@/views/plugins/pluginMarks";
import { categoryLabel } from "@/views/plugins/pluginSearch";
import {
  AUTH_LABELS,
  cliPrecedenceText,
  LONGEVITY_LABEL,
  longevityNoteText,
  pluginStatusLabel,
  statusTone,
  unavailableReasonText,
} from "@/views/plugins/pluginText";
import type { ConnectHandlers, Plugin } from "@/views/plugins/pluginTypes";
import { GrantExpiry, ReauthExplanation } from "@/views/plugins/reauthNotes";

// ---------------------------------------------------------------------------
// Detail page
// ---------------------------------------------------------------------------

async function fetchPluginFiles(pluginId: string): Promise<{ files: CardFile[] }> {
  const res = await fetch(`/api/marketplace/plugins/${encodeURIComponent(pluginId)}/files`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/** The lines of the "Tools" card: the plugin's own description, one line per
 *  clause the catalog separates with a semicolon. The description is the only
 *  statement of what a plugin does that every plugin carries, shipped or added. */
export function capabilityLines(description: string): string[] {
  return description
    .split(";")
    .map((clause) => clause.trim())
    .filter(Boolean)
    .map((clause, index) =>
      // A later clause continued a sentence, so it starts in lower case. A
      // word with its own capitals ("iOS") keeps them.
      index > 0 && /^[a-z]+\b/.test(clause)
        ? clause.charAt(0).toUpperCase() + clause.slice(1)
        : clause,
    );
}

/** How long a sign-in lasts, said before the person connects. A plugin that
 *  needs no sign-in has nothing to say here. */
function lastsText(plugin: Plugin): string | undefined {
  if (plugin.authMode === "local" || plugin.authMode === "hosted_mcp_open") return undefined;
  return translate(
    plugin.longevity === "provider_limited"
      ? "plugins_view.detail_lasts_limited"
      : "plugins_view.detail_lasts_always",
  );
}

export function PluginDetail({
  plugin,
  onBack,
  onConnect,
  onDisconnect,
  onRemove,
  onOwnClient,
  onToggleReadOnly,
  readOnlyBusy = false,
  onPrepareConnect,
  connecting = false,
}: {
  plugin: Plugin;
  onBack: () => void;
  onRemove?: (plugin: Plugin) => void;
  onOwnClient?: (plugin: Plugin) => void;
  onToggleReadOnly?: (plugin: Plugin, readOnly: boolean) => void | Promise<void>;
  readOnlyBusy?: boolean;
  onPrepareConnect?: (plugin: Plugin) => void;
  connecting?: boolean;
} & ConnectHandlers) {
  const { busy, run } = useConnectLock(() => onConnect(plugin));
  const isBusy = busy || connecting;
  const preparedIdRef = useRef<string | null>(null);
  useEffect(() => {
    if (preparedIdRef.current === plugin.id) return;
    preparedIdRef.current = plugin.id;
    if (plugin.status !== "connected") {
      onPrepareConnect?.(plugin);
    }
  }, [onPrepareConnect, plugin]);
  // Sign-in mode, OAuth client and the plugin's files stay folded away: they
  // matter to somebody checking a plugin, not to somebody connecting one.
  const [technicalOpen, setTechnicalOpen] = useState(false);
  const filesQuery = useQuery({
    queryKey: ["marketplace-plugin-files", plugin.id],
    queryFn: () => fetchPluginFiles(plugin.id),
    enabled: technicalOpen,
  });
  const connected = plugin.status === "connected";
  const needsReconnect = plugin.status === "needs_reauth" || plugin.status === "error";
  const unavailable = Boolean(plugin.unavailableReason);
  const family = oauthClientFamily(plugin);
  const ownClientAction = Boolean(
    onOwnClient && supportsOwnClient(plugin) && !unavailable,
  );
  const lines = capabilityLines(plugin.description);
  const lasts = lastsText(plugin);
  const limitedNote =
    plugin.longevity === "provider_limited" && plugin.status !== "needs_reauth"
      ? longevityNoteText(plugin)
      : undefined;

  const menuActions = [
    ...(plugin.sourceUrl
      ? [
          {
            id: "source",
            label: translate("plugins_view.view_source"),
            icon: <ExternalLink className="h-3.5 w-3.5" />,
            onSelect: () => void openExternalUrl(plugin.sourceUrl ?? ""),
          },
        ]
      : []),
    ...(ownClientAction && onOwnClient
      ? [
          {
            id: "own-client",
            label: translate("plugins_view.pkce_own_client_advanced"),
            icon: <KeyRound className="h-3.5 w-3.5" />,
            separatorAbove: Boolean(plugin.sourceUrl),
            onSelect: () => onOwnClient(plugin),
          },
        ]
      : []),
    // The row's one button is the next step: Disconnect while connected,
    // Reconnect while broken. The other of the two waits here.
    ...(connected && !unavailable
      ? [
          {
            id: "reconnect",
            label: translate("plugins_view.reconnect"),
            icon: <RotateCw className="h-3.5 w-3.5" />,
            separatorAbove: Boolean(plugin.sourceUrl) || ownClientAction,
            onSelect: () => void run(),
          },
        ]
      : []),
    ...(needsReconnect
      ? [
          {
            id: "disconnect",
            label: translate("plugins_view.disconnect"),
            icon: <X className="h-3.5 w-3.5" />,
            destructive: true,
            separatorAbove: Boolean(plugin.sourceUrl) || ownClientAction,
            onSelect: () => onDisconnect(plugin.id),
          },
        ]
      : []),
    // A plugin the owner added (URL, folder or community install) can leave
    // again; a built-in one can only be disconnected.
    ...(onRemove && (plugin.selfUploaded || plugin.fromMarketplace)
      ? [
          {
            id: "remove",
            label: translate("custom_connector.remove"),
            icon: <Trash2 className="h-3.5 w-3.5" />,
            destructive: true,
            separatorAbove:
              Boolean(plugin.sourceUrl) || ownClientAction || connected || needsReconnect,
            onSelect: () => onRemove(plugin),
          },
        ]
      : []),
  ];

  const sectionLabel = "px-1 text-sm text-muted-foreground";
  const dot = {
    ok: "bg-success",
    off: "bg-muted-foreground/40",
    warn: "bg-foreground",
    error: "bg-destructive",
  }[statusTone(plugin.status)];

  return (
    <article className="flex flex-col gap-8">
      <div className="flex min-h-9 items-center justify-between gap-4">
        <BackLink label={translate("common.back")} onClick={onBack} />
        {menuActions.length > 0 && (
          <ActionMenu
            label={translate("plugins_view.more_actions")}
            actions={menuActions}
            trigger={({ open, toggle }) => (
              <IconButton label={translate("plugins_view.more_actions")} onClick={toggle} active={open} className="h-9 w-9">
                <MoreHorizontal className="h-4 w-4" />
              </IconButton>
            )}
          />
        )}
      </div>

      <header className="flex items-center gap-4">
        <BrandTile plugin={plugin} size="hero" />
        <div className="min-w-0">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <h3 className="min-w-0 break-words text-xl font-semibold text-foreground-strong">{plugin.name}</h3>
            <PreviewBadge plugin={plugin} />
            {plugin.fromMarketplace && <MarketplaceBadge publisher={plugin.publisher} />}
            {plugin.selfUploaded && (
              <span
                className="rounded-full bg-secondary px-1.5 text-micro font-medium text-foreground"
                title={translate("plugin_upload.unreviewed")}
              >
                {translate("plugin_upload.self_badge")}
              </span>
            )}
          </div>
          <p className="mt-0.5 text-base text-muted-foreground">
            {[
              categoryLabel(plugin.category),
              plugin.publisher
                ? fill(translate("plugins_view.by"), { publisher: plugin.publisher })
                : null,
              lasts,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
      </header>

      <section aria-labelledby="plugin-access" className="flex flex-col gap-2">
        <h4 id="plugin-access" className={sectionLabel}>
          {translate("plugins_view.detail_access")}
        </h4>
        <Panel>
          <div className="flex items-center justify-between gap-4 px-5 py-4">
            <div className="flex min-w-0 flex-col gap-1">
              <p className="flex items-center gap-2 text-base text-foreground">
                <span className={cn("h-2 w-2 shrink-0 rounded-full", dot)} aria-hidden />
                <span className="min-w-0 break-words">{pluginStatusLabel(plugin)}</span>
              </p>
              {unavailable && (
                <p className="text-sm text-muted-foreground">{unavailableReasonText(plugin)}</p>
              )}
              {plugin.status === "needs_reauth" && (
                <div className="min-w-0">
                  <ReauthExplanation plugin={plugin} />
                </div>
              )}
              {limitedNote && <p className="text-sm text-muted-foreground">{limitedNote}</p>}
              <GrantExpiry plugin={plugin} />
              {cliPrecedenceText(plugin) && (
                <p data-testid="plugin-cli-precedence" className="text-sm text-muted-foreground">
                  {cliPrecedenceText(plugin)}
                </p>
              )}
            </div>
            <div
              className="shrink-0"
              title={unavailableReasonText(plugin)}
              onPointerEnter={() => {
                if (!connected && !isBusy && !unavailable) onPrepareConnect?.(plugin);
              }}
              onFocus={() => {
                if (!connected && !isBusy && !unavailable) onPrepareConnect?.(plugin);
              }}
            >
              {connected ? (
                <SoftButton className="min-w-28 justify-center" onClick={() => onDisconnect(plugin.id)}>
                  {translate("plugins_view.disconnect")}
                </SoftButton>
              ) : (
                <SoftButton
                  primary
                  className="min-w-28 justify-center"
                  onClick={() => void run()}
                  disabled={isBusy || unavailable}
                >
                  {isBusy && <Loader2 className="animate-spin" />}
                  {needsReconnect ? translate("plugins_view.reconnect") : translate("plugins_view.connect")}
                </SoftButton>
              )}
            </div>
          </div>
          {plugin.readOnlySupported && onToggleReadOnly && (
            <div className="border-t border-border px-5 py-4" data-testid="plugin-read-only-row">
              <div className="flex items-center justify-between gap-4">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-foreground">
                    {translate("plugins_view.read_only_label")}
                  </p>
                  <p className="mt-0.5 text-sm text-muted-foreground">
                    {translate("plugins_view.read_only_description")}
                  </p>
                </div>
                <Switch
                  checked={Boolean(plugin.readOnly)}
                  disabled={readOnlyBusy}
                  aria-label={translate("plugins_view.read_only_label")}
                  data-testid="plugin-read-only-switch"
                  onCheckedChange={(checked) => void onToggleReadOnly(plugin, checked)}
                />
              </div>
              {connected && plugin.readOnly && plugin.grantReadOnly === false && (
                <p
                  data-testid="plugin-read-only-reconnect-hint"
                  className="mt-2 text-xs text-muted-foreground"
                >
                  {translate("plugins_view.read_only_reconnect_tighten")}
                </p>
              )}
              {connected && !plugin.readOnly && plugin.grantReadOnly === true && (
                <p
                  data-testid="plugin-read-only-reconnect-hint"
                  className="mt-2 text-xs text-muted-foreground"
                >
                  {translate("plugins_view.read_only_reconnect_widen")}
                </p>
              )}
            </div>
          )}
        </Panel>
      </section>

      {/* Slack is also a way to talk to the assistant: the owner's own Slack app. */}
      {plugin.id === "slack" && <SlackChatCard />}

      {lines.length > 0 && (
        <section aria-labelledby="plugin-tools" className="flex flex-col gap-2">
          <h4 id="plugin-tools" className={sectionLabel}>
            {translate("plugins_view.detail_tools")}
          </h4>
          <Panel>
            <ul className="flex flex-col gap-3 px-5 py-4 text-base text-foreground">
              {lines.map((line) => (
                <li key={line} className="break-words">{line}</li>
              ))}
            </ul>
          </Panel>
        </section>
      )}

      <section className="flex flex-col gap-2">
        <button
          type="button"
          aria-expanded={technicalOpen}
          aria-controls="plugin-technical"
          onClick={() => setTechnicalOpen((open) => !open)}
          className={cn(
            sectionLabel,
            "inline-flex w-fit items-center gap-1 rounded-sm transition-colors hover:text-foreground",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          )}
        >
          {translate("plugins_view.detail_technical")}
          <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", technicalOpen && "rotate-180")} aria-hidden />
        </button>
        {technicalOpen && (
          <div id="plugin-technical" className="flex flex-col gap-3">
            <Panel>
              <div className="px-5 py-4">
                <FactRows
                  rows={[
                    { label: translate("plugins_view.fact_signin"), value: translate(AUTH_LABELS[plugin.authMode]) },
                    {
                      label: translate("plugins_view.fact_connection"),
                      value: (
                        <span>
                          {translate(LONGEVITY_LABEL[plugin.longevity])}
                          {plugin.longevityNote ? (
                            <span className="block text-xs text-muted-foreground">{longevityNoteText(plugin)}</span>
                          ) : null}
                        </span>
                      ),
                    },
                    {
                      label: translate("plugins_view.fact_oauth_client"),
                      value: family
                        ? plugin.oauthClientConfigured
                          ? fill(translate("plugins_view.oauth_client_own"), { family: family.label })
                          : translate("plugins_view.err_misconfigured")
                        : null,
                    },
                    {
                      label: translate("custom_connector.fact_server"),
                      value:
                        plugin.selfUploaded && plugin.mcpUrl ? (
                          <code className="break-all font-mono text-meta">{plugin.mcpUrl}</code>
                        ) : null,
                    },
                    { label: translate("plugins_view.fact_publisher"), value: plugin.publisher ?? null },
                    {
                      label: translate("plugins_view.fact_source"),
                      value: plugin.selfUploaded
                        ? translate("plugin_upload.unreviewed")
                        : plugin.fromMarketplace
                          ? translate("marketplace_origin.tooltip")
                          : null,
                    },
                  ]}
                />
              </div>
            </Panel>
            <FileCard
              rootLabel={plugin.id}
              files={filesQuery.data?.files ?? []}
              loading={filesQuery.isPending}
              error={filesQuery.error ? (filesQuery.error as Error).message : null}
            />
          </div>
        )}
      </section>
    </article>
  );
}
