import { SETTINGS_HUB_IDS } from "@/components/layout/navGroups";
import { useEventStore } from "@/store/events";
import { useSectionPrefetch } from "@/hooks/useSectionPrefetch";
import { useSectionHealth } from "@/hooks/useProviders";
import { usePluginAttention } from "@/hooks/usePluginAttention";
import { cn } from "@/lib/utils";
import { lazy, Suspense, useMemo } from "react";
import { useT } from "@/i18n";
import { LazyIdeProjectTree } from "@/components/agentic/LazyIdeProjectTree";
import { AssistantRow } from "@/components/layout/AssistantRow";
import { useQuickSwitchSettings } from "@/store/quickSwitchSettings";
import { useAppInstance } from "@/hooks/useAppInstance";
import { usePublishIdentity } from "@/hooks/usePublishIdentity";
import { MarketplaceIcon } from "@/components/icons/sectionIcons";
import { NavRail, RAIL_BUTTON, RAIL_BUTTON_ON, RAIL_GLYPH } from "@/components/layout/NavRail";
import { QuickTooltip } from "@/components/ui/tooltip";
import { useUserName } from "@/hooks/useUserName";
import { apiKeysHealthError } from "@/lib/apiKeysTab";

// The update button renders nothing on most launches; loaded on its own so
// the title-strip module it lives in stays out of the sidebar's chunk.
const UpdateButton = lazy(() =>
  import("@/components/layout/TopBar").then((m) => ({ default: m.UpdateButton })),
);

export interface SidebarProps {
  /**
   * Width of the LIST column in px, beside the rail. Owned by the app shell,
   * because the seam that changes it lives BETWEEN the sidebar and the main
   * area — see `PaneResizer`. Left optional so the sidebar still renders
   * standalone (tests, storybook-style one-offs) at its designed width.
   */
  width?: number;
  /**
   * Is the list deliberately folded away, so only the rail stands?
   *
   * Separate from `width` because the two answer different questions. The width
   * is a drag preference and survives a collapse — expanding restores the
   * column the user sized, not the designed default. Left optional so the
   * sidebar still renders standalone.
   */
  collapsed?: boolean;
}

/** Width the list column was designed at, and the one a double-click restores.
 *  264 since 2026-12-01 (240 before, the v4 redesign's column): the list is
 *  on every page now and a title shares its row with the thread's marks. A thread's
 *  title and its marks fit; a wider list is one drag away and the dragged
 *  width is remembered. */
export const SIDEBAR_DEFAULT_WIDTH = 264;

/**
 * localStorage key the dragged width is remembered under.
 *
 * `v2` since 2026-08-27. The seam used to stop at 200 px, and a column dragged
 * to that floor back then stayed there through every default since — on the
 * maintainer's desktop the Agentic IDE's session list was still 200 px wide
 * when its rows were redesigned around a two-line title that holds a whole
 * 48-character recap at the designed 320 (`WorkspaceChats`). At 200 the same
 * row holds twelve characters a line, so nothing about the redesign reached
 * the one box it was asked for. A new key seeds every column at the designed
 * width once; a dragged width is remembered again from there.
 *
 * `v3` with the 400 px default (same day): the wider column is the point of
 * the change, so every existing column is re-seeded at it once more.
 *
 * `v4` with the 240 px default (2026-09-02): the redesign's column. It is the
 * list column's width, beside the rail, since the one sidebar (2026-12-01).
 */
export const SIDEBAR_WIDTH_STORAGE_KEY = "jarvis.sidebar.width.v4";

/**
 * The rail: the round icons that stand on every page, and all that is left of
 * the sidebar once the list is folded away or dragged shut.
 *
 * It keeps navigation one click away (each icon says its name on hover) while
 * the list's width goes back to the main area. 44 px icons, so the width
 * leaves 10 px of air on either side of them.
 */
export const SIDEBAR_RAIL_WIDTH = 64;

/**
 * Below this dragged width the list SNAPS shut rather than clipping.
 *
 * Between the two there is no useful layout: a 120 px list shows half a word
 * per row, which reads as a broken column rather than a deliberate one. So the
 * band is skipped — pull past it and only the rail stands, pull back and the
 * list is there again.
 */
export const SIDEBAR_RAIL_AT_WIDTH = 168;

/**
 * The app's one sidebar, the same on every page.
 *
 * Two columns. The rail on the left carries the pages reached most, what
 * needs the person, and at its foot the marketplace, a waiting update and the
 * person's own button (`NavRail`). The list beside it starts with the
 * assistant, set apart, and under it everything that is a conversation: what
 * one starts from here, the pinned threads, the projects and the threads
 * worked in last (`ThreadTree`). A click on any of them changes what the main
 * area shows and nothing else: the sidebar stays as it is.
 *
 * Until 2026-12-01 the window had two places, picked by a switch in the
 * caption, and this column had a different face for each: a rail of icons
 * beside the conversation, the project tree in the Agentic IDE. Going from
 * the assistant to a coding thread meant changing place first.
 */
export function Sidebar({
  width = SIDEBAR_DEFAULT_WIDTH,
  collapsed = false,
}: SidebarProps = {}) {
  const t = useT();
  const profilePrefetch = useSectionPrefetch("profile");
  const marketplacePrefetch = useSectionPrefetch("marketplace");
  const active = useEventStore((s) => s.activeSection);
  const setActive = useEventStore((s) => s.setActiveSection);
  // Search is one of the rail's icons while the quick switcher is on.
  const searchOn = useQuickSwitchSettings((s) => s.enabled);
  // The dev instance (a second, restartable app beside the live one — see
  // dodaios.core.instance) shows a small tag so the two windows are never
  // confused; the default app shows nothing here.
  const appInstance = useAppInstance();
  const devTag = appInstance?.isDev ? appInstance.name.toUpperCase() : null;
  const identity = usePublishIdentity();
  const userName = useUserName();
  // The person by first name once the Profile knows it, else their
  // marketplace login, else the plain word — never an invented name.
  const footerName =
    userName?.split(/\s+/)[0] ||
    (identity.data?.signed_in && identity.data.login) ||
    t("nav.profile");

  // Per-section provider health (same source as the API-Keys tab dots). The
  // sidebar surfaces only a hard "error" — a provider that is set up but failing
  // — so a broken key is visible from anywhere without opening the page. The
  // amber "needs setup" state is intentionally NOT shown here: on a fresh install
  // every unconfigured section would light up and the bar would never be calm.
  const { health: sectionHealth } = useSectionHealth();
  const apikeysHasError = useMemo(() => apiKeysHealthError(sectionHealth), [sectionHealth]);
  // A connected marketplace plugin whose token was revoked/expired (needs_reauth)
  // — surfaced as an amber dot on the person's button, so a dead connection is
  // visible app-wide, not only on the Plugins page. The names let the tooltip
  // say WHICH plugin, not just "something is off".
  const pluginAttention = usePluginAttention();
  const pluginsNeedReconnect = pluginAttention.count > 0;
  // The Local models health monitor (D7) writes a `local_models` record; a
  // failing or half-configured local setup marks the profile button, the
  // hub's entry point — badge only, never a toast.
  const localModelsHealth = sectionHealth.local_models;
  const localModelsNeedAttention =
    localModelsHealth?.status === "error" || localModelsHealth?.status === "needs_setup";
  // Name the culprit(s) in the hover text so the dot stops being cryptic; the
  // full plain-language banner + jump button live in the Plugins view itself.
  const pluginWarnTitle = pluginAttention.names.length
    ? `${t("sidebar.plugins_reconnect_alert")}: ${pluginAttention.names.join(", ")}`
    : t("sidebar.plugins_reconnect_alert");

  // Two independent ways to fold the list away: the explicit state (a thread's
  // maximize button sets it), and dragging the seam past the snap point. Either
  // one alone is enough. The rail itself never leaves, because losing it would
  // make the folded sidebar a dead end rather than a narrow one.
  const railed = collapsed || width < SIDEBAR_RAIL_AT_WIDTH;

  // Lit while any hub section is on screen — the profile button IS the hub's
  // entry point, so it carries the "you are here" state for all of them.
  const hubActive = (SETTINGS_HUB_IDS as readonly string[]).includes(active);

  return (
    // No right border: the draggable seam beside it draws that line now, and
    // two 1px lines three pixels apart read as a rendering fault.
    // z-20: above the stage column, which carries no z-index of its own so
    // that the overlays inside it are not trapped below this one (App.tsx).
    // That same open stage means a section's own z-20 layer (the IDE's pane
    // chat, say) ties with this column and wins on DOM order — so the rail's
    // hover label, which flies out past the sidebar's edge, does NOT rely on
    // this z-index: `DockRail` portals it to <body> at the tooltip level. The
    // app-wide layers (toasts, docks, dialogs) all sit at z-40 and above and
    // really do cover this column.
    <aside
      style={{ width: railed ? SIDEBAR_RAIL_WIDTH : SIDEBAR_RAIL_WIDTH + width }}
      data-testid="sidebar"
      data-railed={railed ? "true" : "false"}
      className="jarvis-nav-surface relative isolate z-20 flex h-full shrink-0 pt-8"
    >
      {/* The rail is the app's own navigation, the list beside it the conversations: a hairline
          keeps the two apart, and it only stands while there is a list to set off. */}
      <div style={{ width: SIDEBAR_RAIL_WIDTH }} data-testid="sidebar-rail"
        className={cn("flex h-full shrink-0 flex-col", !railed && "border-r border-border/70")}>
        <div className="flex min-h-0 flex-1 flex-col items-center gap-1.5 overflow-y-auto pt-1 scrollbar-jarvis">
          {/* Two windows that look alike are the trap: the dev instance says so. */}
          {devTag && (
            <span data-testid="sidebar-instance-tag" title={t("sidebar.instance_dev_hint")}
              className="max-w-full truncate rounded-sm bg-primary px-1 py-0.5 text-xs font-medium leading-none text-primary-foreground">
              {devTag}
            </span>
          )}
          {/* With the list folded away the assistant leads the rail instead. */}
          {railed && <AssistantRow railed />}
          <NavRail searchOn={searchOn} />
        </div>

        {/* The foot reads bottom-up: the person, the marketplace, a waiting
            update. The person's button opens the Settings hub on the Profile
            tab; the hub carries Profile, {name}.md, Contacts, Spend, Socials,
            API Keys, Local models, Settings and Feedback in its own
            navigation. Its dot stays: a failing provider, or a local setup
            that needs care, must be visible without opening anything. */}
        <div className="flex shrink-0 flex-col-reverse items-center gap-1.5 px-2 pb-3 pt-1.5">
          <QuickTooltip content={footerName} side="right" className="flex">
            <button type="button" {...profilePrefetch} onClick={() => setActive("profile")} aria-label={t("nav.profile")}
              data-testid="sidebar-profile-toggle"
              data-tour="settings"
              className={cn(RAIL_BUTTON, hubActive && cn("jarvis-nav-active", RAIL_BUTTON_ON))}>
              <span className="relative shrink-0">
                <span aria-hidden data-testid="sidebar-profile-initial"
                  className="flex h-9 w-9 items-center justify-center rounded-full bg-secondary text-sm font-medium uppercase text-muted-foreground ring-1 ring-inset ring-border">
                  {footerName.trim().charAt(0) || "?"}
                </span>
                {(apikeysHasError || localModelsNeedAttention || pluginsNeedReconnect) && <span data-testid="sidebar-profile-attention"
                  role="status" title={pluginsNeedReconnect ? pluginWarnTitle : undefined}
                  aria-label={apikeysHasError || localModelsNeedAttention ? t("sidebar.apikeys_alert") : pluginWarnTitle}
                  className={cn("absolute -bottom-0.5 -right-0.5 h-2 w-2 rounded-full ring-2 ring-sidebar", apikeysHasError ? "bg-destructive" : "bg-warning")} />}
              </span>
            </button>
          </QuickTooltip>
          {/* The update lives here, where a desktop app keeps its download
              icon: in sight on every screen, not among the window buttons. */}
          <Suspense fallback={null}><UpdateButton placement="sidebar" /></Suspense>
          <QuickTooltip content={t("nav.marketplace")} side="right" className="flex">
            <button type="button" {...marketplacePrefetch} onClick={() => setActive("marketplace")}
              aria-label={t("nav.marketplace")} data-testid="nav-row-marketplace"
              aria-current={active === "marketplace" ? "page" : undefined}
              className={cn(RAIL_BUTTON, active === "marketplace" && RAIL_BUTTON_ON)}>
              <MarketplaceIcon aria-hidden strokeWidth={1.6} className={RAIL_GLYPH} />
            </button>
          </QuickTooltip>
        </div>
      </div>

      {!railed && (
        <div data-testid="sidebar-list" className="flex h-full min-w-0 flex-1 flex-col">
          {/* The assistant stands first and does not scroll away with the
              chats under it; the hairline sets it apart from them. */}
          <div className="shrink-0 border-b border-border/70 px-2 pb-2 pt-1">
            <AssistantRow />
          </div>
          <div className="flex min-h-0 flex-1 flex-col overflow-y-auto scrollbar-jarvis">
            <LazyIdeProjectTree />
          </div>
        </div>
      )}
    </aside>
  );
}
