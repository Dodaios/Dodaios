/**
 * The navigation column of the Plugins, MCPs & Skills modal: search + its three
 * areas and, below a subtle divider, every plugin the owner connected or added.
 * Clicking one opens its page, so a connection is one click away from any area.
 */
import { useMemo, useState } from "react";
import { translate, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { ConnectorIcon, PluginIcon, SkillIcon } from "@/components/icons/sectionIcons";
import { ModalRailSearch } from "@/components/layout/OverlayModal";
import { ScrollArea } from "@/components/ui/scroll-area";
import type { PluginArea } from "@/views/PluginsDialog";
import { BrandTile, matchesQuery, sortPluginsByName, usePluginCatalog } from "@/views/PluginsView";
import { isInstalled } from "@/views/plugins/sections";

const AREAS = [
  { id: "plugins", labelKey: "nav.plugins", Icon: PluginIcon },
  { id: "mcps", labelKey: "nav.mcps", Icon: ConnectorIcon },
  { id: "skills", labelKey: "nav.skills", Icon: SkillIcon },
] as const;

const ITEM =
  "flex min-w-0 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13.5px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function ExtensionsSidebar({
  area,
  onArea,
  selectedPluginId,
  onOpenPlugin,
  inModal = false,
}: {
  area: PluginArea;
  onArea: (area: PluginArea) => void;
  selectedPluginId: string | null;
  onOpenPlugin: (id: string) => void;
  inModal?: boolean;
}) {
  const t = useT();
  const { plugins, isLoading, error, refetch } = usePluginCatalog();
  const [query, setQuery] = useState("");
  const installed = useMemo(
    () => plugins.filter(isInstalled).sort(sortPluginsByName),
    [plugins],
  );
  const shown = query.trim() ? installed.filter((plugin) => matchesQuery(plugin, query)) : installed;

  return (
    <aside
      data-testid="extensions-sidebar"
      className="flex shrink-0 flex-col border-b border-border/80 bg-card/40 md:w-[220px] md:border-b-0 md:border-r"
    >
      <div className="px-3 pb-2 pt-3">
        {!inModal && (
          <div className="hidden items-center justify-between pb-2.5 md:flex">
            <h2 className="truncate px-1.5 text-[15px] font-semibold tracking-tight text-foreground-strong">
              {t("plugins_view.frame_title")}
            </h2>
          </div>
        )}
        <ModalRailSearch
          testId="extensions-sidebar-search"
          value={query}
          onChange={setQuery}
          placeholder={t("plugins_view.installed_search")}
          clearLabel={t("settings_hub.clear_search")}
          escapeLocal
          inputClassName="text-[12.5px]"
        />
      </div>

      <nav
        aria-label={t("nav.extensions")}
        className="flex gap-1 px-2.5 pb-2 md:flex-col md:gap-0.5 md:pb-2.5"
      >
        {AREAS.map(({ id, labelKey, Icon }) => {
          const active = area === id && !selectedPluginId;
          return (
            <button
              key={id}
              type="button"
              onClick={() => onArea(id)}
              aria-current={active ? "page" : undefined}
              className={cn(
                ITEM,
                "h-8",
                active
                  ? "bg-secondary font-medium text-foreground-strong"
                  : "text-foreground-secondary hover:bg-secondary/65 hover:text-foreground",
              )}
            >
              <Icon
                className={cn(
                  "h-4 w-4 shrink-0",
                  active ? "text-foreground-strong" : "text-muted-foreground",
                )}
                aria-hidden
              />
              <span className="truncate">{t(labelKey)}</span>
            </button>
          );
        })}
      </nav>

      <div className="hidden min-h-0 flex-1 flex-col border-t border-border/60 pt-2.5 md:flex">
        <div className="flex items-center justify-between px-4 pb-1.5">
          <h3 className="text-[11px] font-medium text-muted-foreground">
            {t("plugins_view.installed_heading")}
          </h3>
        </div>
        <ScrollArea className="min-h-0 flex-1">
          <ul aria-label={t("plugins_view.installed_heading")} className="flex flex-col gap-0.5 px-2.5 pb-4">
            {shown.map((plugin) => {
              const broken = plugin.status === "needs_reauth" || plugin.status === "error";
              const active = area === "plugins" && selectedPluginId === plugin.id;
              return (
                <li key={plugin.id}>
                  <button
                    type="button"
                    onClick={() => onOpenPlugin(plugin.id)}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      ITEM,
                      "h-8 w-full",
                      active
                        ? "bg-secondary font-medium text-foreground-strong"
                        : "text-foreground-secondary hover:bg-secondary/65 hover:text-foreground",
                    )}
                  >
                    <BrandTile plugin={plugin} size="xs" />
                    <span className="min-w-0 flex-1 truncate">{plugin.name}</span>
                    {broken && (
                      <span
                        role="img"
                        aria-label={translate("plugins_view.status_reauth")}
                        title={translate("plugins_view.status_reauth")}
                        className="h-1.5 w-1.5 shrink-0 rounded-full bg-warning"
                      />
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
          {shown.length === 0 && (
            <div className="px-4 pb-4 text-xs text-muted-foreground">
              {isLoading ? (
                <p role="status">{t("plugins_view.loading")}</p>
              ) : error ? (
                <>
                  <p role="alert">{t("plugins_view.unreachable")}</p>
                  <button
                    type="button"
                    onClick={() => void refetch()}
                    className="mt-2 underline underline-offset-4 hover:text-foreground"
                  >
                    {t("common.retry")}
                  </button>
                </>
              ) : (
                <p>{t(query.trim() ? "plugins_view.installed_no_match" : "plugins_view.installed_empty")}</p>
              )}
            </div>
          )}
        </ScrollArea>
      </div>
    </aside>
  );
}
