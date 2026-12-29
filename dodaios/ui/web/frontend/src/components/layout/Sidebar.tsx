import { SETTINGS_HUB_IDS } from "@/components/layout/navGroups";
import { useEventStore } from "@/store/events";
import { useSectionPrefetch } from "@/hooks/useSectionPrefetch";
import { useSectionHealth } from "@/hooks/useSectionHealth";
import { usePluginAttention } from "@/hooks/usePluginAttention";
import { cn } from "@/lib/utils";
import { ChevronUp } from "lucide-react";
import { lazy, Suspense, useMemo } from "react";
import { useT } from "@/i18n";
import { LazyIdeProjectTree } from "@/components/agentic/LazyIdeProjectTree";
import { SidebarHead } from "@/components/layout/SidebarHead";
import { useAppInstance } from "@/hooks/useAppInstance";
import { usePublishIdentity } from "@/hooks/usePublishIdentity";
import { useUserName } from "@/hooks/useUserName";
import { apiKeysHealthError } from "@/lib/apiKeysTab";

const UpdateButton = lazy(() =>
  import("@/components/layout/UpdateButton").then((m) => ({ default: m.UpdateButton })),
);

export interface SidebarProps {
  /** Width of the unified sidebar column in px. */
  width?: number;
  /** Whether the sidebar is folded away. */
  collapsed?: boolean;
  /** Kept for compatibility with callers; unified sidebar stays consistent. */
  railOnly?: boolean;
}

/** Default width of the unified single-column sidebar. */
export const SIDEBAR_DEFAULT_WIDTH = 260;

/** localStorage key for the user's dragged sidebar width. */
export const SIDEBAR_WIDTH_STORAGE_KEY = "jarvis.sidebar.width.v5";

/** Width when collapsed (0 = fully hidden, reopened via top-left toggle). */
export const SIDEBAR_RAIL_WIDTH = 0;

/** Minimum width before snapping shut. */
export const SIDEBAR_RAIL_AT_WIDTH = 180;

/**
 * Unified single-column sidebar for the Dodaios Coding-Agent Orchestrator.
 *
 * Structure (top to bottom):
 *  - Mode pill & primary "+ New" action (`SidebarHead`)
 *  - Streamlined navigation: Search, Voice, Nodes, Plugins, Dodaios (`SidebarHead`)
 *  - Scrollable chats & project threads (`LazyIdeProjectTree`)
 *  - Compact profile / settings footer
 */
export function Sidebar({
  width = SIDEBAR_DEFAULT_WIDTH,
  collapsed = false,
}: SidebarProps = {}) {
  const t = useT();
  const profilePrefetch = useSectionPrefetch("profile");
  const active = useEventStore((s) => s.activeSection);
  const setActive = useEventStore((s) => s.setActiveSection);
  const appInstance = useAppInstance();
  const devTag = appInstance?.isDev ? appInstance.name.toUpperCase() : null;
  const stamped = Boolean(document.querySelector("meta#preview-identity"));
  const identity = usePublishIdentity();
  const userName = useUserName();
  const footerName =
    userName?.split(/\s+/)[0] ||
    (identity.data?.signed_in && identity.data.login) ||
    t("nav.profile");

  const { health: sectionHealth } = useSectionHealth();
  const apikeysHasError = useMemo(() => apiKeysHealthError(sectionHealth), [sectionHealth]);
  const pluginAttention = usePluginAttention();
  const pluginsNeedReconnect = pluginAttention.count > 0;
  const localModelsHealth = sectionHealth.local_models;
  const localModelsNeedAttention =
    localModelsHealth?.status === "error" || localModelsHealth?.status === "needs_setup";
  const pluginWarnTitle = pluginAttention.names.length
    ? `${t("sidebar.plugins_reconnect_alert")}: ${pluginAttention.names.join(", ")}`
    : t("sidebar.plugins_reconnect_alert");

  const railed = collapsed || width < SIDEBAR_RAIL_AT_WIDTH;
  const hubActive = (SETTINGS_HUB_IDS as readonly string[]).includes(active);

  if (railed) {
    return null;
  }

  return (
    <aside
      style={{ width }}
      data-testid="sidebar"
      data-railed="false"
      className="jarvis-nav-surface relative z-20 flex h-full shrink-0 flex-col border-r border-border/75 pt-1 select-none"
    >
      {stamped ? <div className="h-6 shrink-0" aria-hidden /> : devTag && (
        <div className="px-3 pb-1">
          <span
            data-testid="sidebar-instance-tag"
            title={t("sidebar.instance_dev_hint")}
            className="inline-block max-w-full truncate rounded-sm bg-accent/20 px-1.5 py-0.5 text-[10px] font-semibold tracking-wider text-accent"
          >
            {devTag}
          </span>
        </div>
      )}

      <div data-testid="sidebar-list" className="flex min-h-0 flex-1 flex-col">
        <SidebarHead />
        <div className="mx-3 my-2 h-px shrink-0 bg-border/60" aria-hidden />
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto sidebar-list-scroller">
          <LazyIdeProjectTree />
        </div>
      </div>

      {/* Bottom user profile & settings bar */}
      <div className="flex shrink-0 items-center gap-1.5 border-t border-border/60 px-2.5 py-2.5">
        <button
          type="button"
          {...profilePrefetch}
          onClick={() => setActive("profile")}
          aria-label={t("nav.profile")}
          data-testid="sidebar-profile-toggle"
          data-tour="settings"
          className={cn(
            "flex h-9 min-w-0 flex-1 items-center gap-2.5 rounded-lg px-2 text-left transition-colors",
            "hover:bg-secondary/75 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            hubActive && "bg-secondary text-foreground-strong",
          )}
        >
          <span className="relative shrink-0">
            <span
              aria-hidden
              data-testid="sidebar-profile-initial"
              className="flex h-7 w-7 items-center justify-center rounded-full bg-secondary text-xs font-semibold uppercase text-foreground ring-1 ring-inset ring-border-strong/60"
            >
              {footerName.trim().charAt(0) || "?"}
            </span>
            {(apikeysHasError || localModelsNeedAttention || pluginsNeedReconnect) && (
              <span
                data-testid="sidebar-profile-attention"
                role="status"
                title={pluginsNeedReconnect ? pluginWarnTitle : undefined}
                aria-label={
                  apikeysHasError || localModelsNeedAttention
                    ? t("sidebar.apikeys_alert")
                    : pluginWarnTitle
                }
                className={cn(
                  "absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full ring-2 ring-sidebar",
                  apikeysHasError ? "bg-destructive" : "bg-warning",
                )}
              />
            )}
          </span>
          <span className="min-w-0 flex-1 truncate text-[13.5px] font-medium text-foreground">
            {footerName}
          </span>
          <ChevronUp aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        </button>
        <Suspense fallback={null}>
          <UpdateButton placement="sidebar" />
        </Suspense>
      </div>
    </aside>
  );
}
