import { QueryClientContext } from "@tanstack/react-query";
import { lazy, Suspense, useCallback, useContext, useEffect, useMemo, useState, type ComponentType, type LazyExoticComponent } from "react";
import { ArrowUpRight, Loader2, Video } from "lucide-react";
import { useSectionPrefetch } from "@/hooks/useSectionPrefetch";
import { boardSummaryQuery } from "@/hooks/useBoard";
import { boardInsightsQuery } from "@/hooks/useBoardInsights";
import { fetchJson, type ProfileResponse } from "@/views/profile/api";
import { ModalRailSearch, OverlayModal } from "@/components/layout/OverlayModal";
import {
  HUB_GROUPS,
  HUB_PAGES,
  PAGE_ENTRIES,
  entryKey,
  entryTestId,
  pageForTarget,
  resolveHubTab,
  type HubContent,
  type HubEntry,
  type HubPageKey,
  type HubTabId,
} from "@/views/settings/hubNav";
import {
  NAV_FOOTER_ITEMS,
  NAV_GROUPS,
  SETTINGS_HUB_ONLY_ITEMS,
  resolveNavLabel,
  type NavItem,
} from "@/components/layout/navGroups";
import { useEventStore, type SectionId } from "@/store/events";
import { useSettingsJump } from "@/store/settingsJump";
import { useSectionHealth } from "@/hooks/useProviders";
import { useT, useUiLanguage } from "@/i18n";
import {
  searchSettingsOptions,
  searchSettingsPages,
  useSettingsSearchLocale,
} from "@/views/settings/settingsSearch";
import { apiKeysHealthError } from "@/lib/apiKeysTab";
import { cn } from "@/lib/utils";
import { useNavState } from "@/store/viewHistory";

/**
 * The Settings & Plugins hub — centered floating modal over the dimmed main
 * app (or standalone view in a detached solo window), with a compact left
 * navigation rail (search + grouped icon+label items covering all Settings
 * sections and Plugins) and a scrollable right content pane.
 *
 * Tab contents stay code-split behind one `lazy` boundary per view, so opening
 * the modal only pays for the shell plus the active tab.
 */

const SettingsTab = lazy(() =>
  import("@/views/SettingsView").then((m) => ({ default: m.SettingsView })),
);
const ProfileTab = lazy(() =>
  import("@/views/ProfileView").then((m) => ({ default: m.ProfileView })),
);
const AssistantTab = lazy(() =>
  import("@/views/AssistantProfileView").then((m) => ({ default: m.AssistantProfileView })),
);
const SocialsTab = lazy(() =>
  import("@/views/socials/SocialsView").then((m) => ({
    default: m.SocialsView,
  })),
);
const ApiKeysTab = lazy(() =>
  import("@/views/ApiKeysView").then((m) => ({ default: m.ApiKeysView })),
);
const TelephonySetupTab = lazy(() =>
  import("@/views/TelephonyView").then((m) => ({
    default: m.TelephonySetupView,
  })),
);
const ComputersTab = lazy(() =>
  import("@/views/ComputersView").then((m) => ({ default: m.ComputersView })),
);
const SubscriptionsTab = lazy(() =>
  import("@/views/SubscriptionsView").then((m) => ({ default: m.SubscriptionsView })),
);
const AppshotsTab = lazy(() =>
  import("@/views/AppshotsView").then((m) => ({ default: m.AppshotsView })),
);
const ShortcutsTab = lazy(() =>
  import("@/views/ShortcutsView").then((m) => ({ default: m.ShortcutsView })),
);
const DesignsTab = lazy(() =>
  import("@/views/DesignsView").then((m) => ({ default: m.DesignsView })),
);
const PhoneTab = lazy(() =>
  import("@/views/PhoneView").then((m) => ({ default: m.PhoneView })),
);
const NotificationsTab = lazy(() =>
  import("@/views/NotificationsView").then((m) => ({ default: m.NotificationsView })),
);
const CostsTab = lazy(() =>
  import("@/views/CostsView").then((m) => ({ default: m.CostsView })),
);
const TrustTab = lazy(() =>
  import("@/views/TrustView").then((m) => ({ default: m.TrustView })),
);
const FeedbackTab = lazy(() =>
  import("@/views/feedback/FeedbackView").then((m) => ({
    default: m.FeedbackView,
  })),
);
const PluginsTab = lazy(() =>
  import("@/views/settings/SettingsPluginsTab").then((m) => ({
    default: m.SettingsPluginsTab,
  })),
);

const TAB_CONTENT: Record<HubContent, LazyExoticComponent<ComponentType>> = {
  settings: SettingsTab,
  profile: ProfileTab,
  "agent-instructions": AssistantTab,
  socials: SocialsTab,
  apikeys: ApiKeysTab,
  "telephony-setup": TelephonySetupTab,
  computers: ComputersTab,
  subscriptions: SubscriptionsTab,
  phone: PhoneTab,
  appshots: AppshotsTab,
  shortcuts: ShortcutsTab,
  designs: DesignsTab,
  notifications: NotificationsTab,
  trust: TrustTab,
  costs: CostsTab,
  feedback: FeedbackTab,
  plugins: PluginsTab,
};

const ALL_NAV_ITEMS: readonly NavItem[] = [
  ...NAV_GROUPS.flat(),
  ...NAV_FOOTER_ITEMS,
  ...SETTINGS_HUB_ONLY_ITEMS,
];

function findNavItem(id: HubTabId | "recordings"): NavItem {
  if (id === "recordings") return { id: "appshots", labelKey: "nav.recordings", icon: Video };
  const item = ALL_NAV_ITEMS.find((row) => row.id === id);
  if (!item) throw new Error(`Settings hub nav item missing: ${id}`);
  return item;
}

function HubLoadingFallback() {
  return (
    <div
      className="flex h-full w-full items-center justify-center"
      role="status"
      aria-busy="true"
      data-testid="settings-hub-loading"
    >
      <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-hidden />
    </div>
  );
}

/** Views that manage their own inner scroll container so the modal pane does not double-scroll. */
const SELF_SCROLLING_TABS: ReadonlySet<HubContent> = new Set([
  "appshots",
  "plugins",
  "apikeys",
  "trust",
  "profile",
  "agent-instructions",
  "costs",
  "computers",
]);

export function SettingsHubView({ inModal = false }: { inModal?: boolean } = {}) {
  const t = useT();
  const language = useUiLanguage();
  useSettingsSearchLocale(language);
  const active = useEventStore((s) => s.activeSection);
  const setActive = useEventStore((s) => s.setActiveSection);
  const [query, setQuery] = useState("");
  const [searchTarget, setSearchTargetState] = useState<string | null>(null);
  // The slice of the General page picked in the nav ("Voice & wake word" …);
  // null shows the first one. View state only: the section stays "settings".
  const [pickedPage, setPickedPage] = useNavState<HubPageKey | null>("settings", "settings-page", null);
  // Clicking Plugins inside Settings stays inside the Settings modal so the
  // Settings rail remains visible for effortless switching back and forth.
  // Holds the section it was opened over, so any other section hides it.
  const [localPluginsOn, setLocalPluginsOn] = useNavState<SectionId | null>("settings", "settings-plugins", null);
  const localPluginsOpen = localPluginsOn === active;
  const setLocalPluginsOpen = (open: boolean) => setLocalPluginsOn(open ? active : null);
  const [openedOnCapture] = useState(active === "appshots");
  const [recordings, setRecordings] = useNavState<boolean>("settings", "settings-recordings", () =>
    openedOnCapture && new URLSearchParams(window.location.search).get("tab") === "recordings",
  );
  const prefetchCapture = useSectionPrefetch("appshots");
  const { health: sectionHealth } = useSectionHealth();

  const setSearchTarget = (target: string | null) => {
    if (target) {
      setLocalPluginsOpen(false);
      setPickedPage(pageForTarget(target));
    }
    setSearchTargetState(target);
  };

  // A group picked in the quick switcher while the hub was closed (or open on
  // another tab) — take it over once; see store/settingsJump.
  const pendingJump = useSettingsJump((s) => s.target);
  useEffect(() => {
    if (pendingJump === null) return;
    const target = useSettingsJump.getState().take();
    if (target) {
      setLocalPluginsOpen(false);
      setPickedPage(pageForTarget(target));
      setSearchTargetState(target);
    }
  }, [pendingJump]);

  const queryClient = useContext(QueryClientContext);
  const prefetchProfile = useCallback(() => {
    void import("@/views/ProfileView");
    if (!queryClient) return;
    void queryClient.prefetchQuery({
      queryKey: ["profile"],
      queryFn: () => fetchJson<ProfileResponse>("/api/profile"),
      retry: false,
    });
    void queryClient.prefetchQuery(boardSummaryQuery);
    void queryClient.prefetchQuery(boardInsightsQuery);
  }, [queryClient]);

  // Capture deep links should not compete with the unrelated profile and board requests.
  useEffect(() => {
    if (!openedOnCapture) prefetchProfile();
  }, [openedOnCapture, prefetchProfile]);

  // Leaving the General page forgets the slice; any external section change
  // forgets the inline Plugins tab.
  useEffect(() => {
    if (active !== "settings") setPickedPage(null);
    if (active !== "appshots") setRecordings(false);
    setLocalPluginsOn((on) => (on === active ? on : null));
  }, [active]);

  const resolved = localPluginsOpen
    ? { content: "plugins" as HubContent, highlight: "plugins", page: null as HubPageKey | null }
    : resolveHubTab(active, pickedPage);
  const { content, page } = resolved;
  const highlight = content === "appshots" && recordings ? "recordings" : resolved.highlight;
  const Content = TAB_CONTENT[content];

  const labelOf = (entry: HubEntry) => {
    if (entry.kind !== "tab") return t(entry.labelKey);
    if (entry.id === "plugins") {
      const pluginsLabel = t("nav.plugins");
      return pluginsLabel === "nav.plugins" ? "Plugins" : pluginsLabel;
    }
    return resolveNavLabel(t, findNavItem(entry.id));
  };
  const iconOf = (entry: HubEntry) => (entry.kind === "tab" ? findNavItem(entry.id).icon : entry.icon);
  const needle = query.trim().toLowerCase();
  const matches = (entry: HubEntry) =>
    needle === "" || labelOf(entry).toLowerCase().includes(needle);

  const visibleGroups = HUB_GROUPS.map((group) => ({
    ...group,
    items: group.entries.filter(matches),
  })).filter((group) => group.items.length > 0);
  const optionMatches = searchSettingsOptions(language, query, t);
  const pageMatches = searchSettingsPages(language, query, t)
    .filter((match) => !visibleGroups.some((group) =>
      group.items.some((entry) => entry.kind === "tab" && entry.id === match.id)))
    .map((match) => ({ ...match, label: labelOf({ kind: "tab", id: match.id }) }));

  const apikeysHasError = useMemo(() => apiKeysHealthError(sectionHealth), [sectionHealth]);

  const pick = (entry: HubEntry) => {
    setQuery("");
    setSearchTargetState(null);
    if (entry.kind === "page") {
      setLocalPluginsOpen(false);
      setPickedPage(entry.key);
      setActive("settings");
      return;
    }
    if (entry.kind === "tab" && entry.id === "plugins") {
      setPickedPage(null);
      setLocalPluginsOpen(true);
      return;
    }
    setLocalPluginsOpen(false);
    setPickedPage(null);
    // A link leaves the hub: its section is not a hub id, so the router
    // closes Settings and opens that page.
    setRecordings(entry.id === "recordings");
    setActive(entry.id === "recordings" ? "appshots" : entry.id);
  };

  const renderNavItem = (entry: HubEntry) => {
    const Icon = iconOf(entry);
    const key = entryKey(entry);
    const isActive = key === highlight;
    const prefetch = key === "appshots" || key === "recordings"
      ? prefetchCapture
      : key === "profile" ? { onMouseEnter: prefetchProfile, onFocus: prefetchProfile } : {};
    const showAlert = entry.kind === "tab" && entry.id === "apikeys" && apikeysHasError;
    const hint = showAlert
      ? t("sidebar.apikeys_alert")
      : entry.kind === "link"
        ? t("design.settings.opens_page")
        : undefined;
    return (
      <li key={key}>
        <button
          type="button"
          data-testid={entryTestId(entry)}
          data-kind={entry.kind}
          onClick={() => pick(entry)}
          {...prefetch}
          title={hint}
          aria-current={isActive ? "page" : undefined}
          className={cn(
            "group flex h-8 w-full items-center gap-2.5 rounded-lg px-2.5 text-[13.5px] transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            isActive
              ? "bg-secondary font-medium text-foreground-strong"
              : "text-foreground-secondary hover:bg-secondary/65 hover:text-foreground",
          )}
        >
          <Icon
            aria-hidden
            className={cn(
              "h-4 w-4 shrink-0 transition-colors",
              isActive ? "text-foreground-strong" : "text-muted-foreground group-hover:text-foreground",
            )}
          />
          <span className="min-w-0 flex-1 truncate text-left">{labelOf(entry)}</span>
          {entry.kind === "link" && (
            <ArrowUpRight aria-hidden className="h-3.5 w-3.5 shrink-0 text-foreground-faint" />
          )}
          {showAlert && (
            <span
              data-testid="settings-hub-alert-apikeys"
              role="status"
              aria-label={t("sidebar.apikeys_alert")}
              className="h-2 w-2 shrink-0 rounded-full bg-destructive"
            />
          )}
        </button>
      </li>
    );
  };

  const selfScroll = SELF_SCROLLING_TABS.has(content);

  return (
    <div data-testid="settings-hub" className="flex h-full min-h-0 flex-col bg-background md:flex-row">
      <aside
        data-testid="settings-hub-sidebar"
        className="flex max-h-60 w-full shrink-0 flex-col border-b border-border/80 bg-card/40 md:max-h-none md:w-[220px] md:border-b-0 md:border-r"
      >
        <div className="px-3 pb-2 pt-3">
          {!inModal && (
            <div className="flex flex-wrap items-center justify-between gap-1 pb-2.5">
              <p className="px-1.5 font-display text-[15px] font-semibold text-foreground-strong">
                {t("nav.settings")}
              </p>
            </div>
          )}
          <ModalRailSearch
            role="searchbox"
            testId="settings-hub-search"
            value={query}
            onChange={setQuery}
            placeholder={t("settings_hub.search_placeholder")}
            clearLabel={t("settings_hub.clear_search")}
          />
        </div>
        <nav
          aria-label={t("nav.settings")}
          className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-4 pt-1 scrollbar-jarvis"
        >
          <ul className="space-y-0">
            {visibleGroups.map((group, index) => (
              <li
                key={group.id}
                data-testid={`settings-hub-group-${group.id}`}
                className={cn(index > 0 && "mt-2.5 border-t border-border/60 pt-2.5")}
              >
                <ul aria-label={t(group.labelKey)} className="space-y-0.5">
                  {group.items.map(renderNavItem)}
                </ul>
              </li>
            ))}
          </ul>
          {pageMatches.length > 0 && (
            <div
              data-testid="settings-hub-page-results"
              className="mt-2.5 border-t border-border/60 pt-2.5"
            >
              <p className="px-2.5 pb-1 text-[11px] font-medium text-muted-foreground">
                {t("settings_hub.search_pages")}
              </p>
              <ul className="space-y-0.5">
                {pageMatches.map((match) => (
                  <li key={match.id}>
                    <button
                      type="button"
                      data-testid={`settings-hub-page-${match.id}`}
                      {...(match.id === "appshots" || match.id === "recordings" ? prefetchCapture : {})}
                      onClick={() => pick({ kind: "tab", id: match.id })}
                      className="flex w-full flex-col rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <span className="text-[13px] font-medium text-foreground">{match.label}</span>
                      {match.detail && (
                        <span className="w-full truncate text-xs text-muted-foreground" title={match.detail}>
                          {match.detail}
                        </span>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {optionMatches.length > 0 && (
            <div
              data-testid="settings-hub-option-results"
              className="mt-2.5 border-t border-border/60 pt-2.5"
            >
              <p className="px-2.5 pb-1 text-[11px] font-medium text-muted-foreground">
                {t("settings_hub.search_results")}
              </p>
              <ul className="space-y-0.5">
                {optionMatches.map((match) => (
                  <li key={match.id}>
                    <button
                      type="button"
                      data-testid={`settings-hub-option-${match.id}`}
                      onClick={() => {
                        setSearchTarget(match.id);
                        setQuery("");
                        setActive("settings");
                      }}
                      className="flex w-full flex-col rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <span className="text-[13px] font-medium text-foreground">{match.label}</span>
                      {match.detail && (
                        <span className="w-full truncate text-xs text-muted-foreground" title={match.detail}>
                          {match.detail}
                        </span>
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {needle &&
            visibleGroups.length === 0 &&
            pageMatches.length === 0 &&
            optionMatches.length === 0 && (
              <p role="status" className="px-2.5 py-5 text-sm text-muted-foreground">
                {t("settings_hub.no_results")}
              </p>
            )}
        </nav>
      </aside>
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col bg-background">
        <div
          data-testid="settings-hub-content"
          className={cn(
            "min-h-0 flex-1",
            selfScroll ? "overflow-hidden" : "overflow-y-auto scrollbar-jarvis",
          )}
        >
          <div data-testid="settings-hub-column" className="h-full w-full">
            <Suspense fallback={<HubLoadingFallback />}>
              {content === "settings" ? (
                <SettingsTab
                  searchTarget={searchTarget}
                  onSearchTargetHandled={() => setSearchTargetState(null)}
                  sections={page ? HUB_PAGES[page] : undefined}
                  title={page ? labelOf(PAGE_ENTRIES[page]) : undefined}
                />
              ) : content === "appshots" ? (
                <AppshotsTab recordingsOnly={recordings} onOpenRecordings={() => setRecordings(true)} />
              ) : (
                <Content />
              )}
            </Suspense>
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * Centered floating Settings & Plugins modal dialog over a dimmed backdrop.
 */
export function SettingsHubDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
  return (
    <OverlayModal
      title={t("nav.settings")}
      onClose={onClose}
      testId="settings-hub-dialog"
      closeTestId="settings-hub-close"
      shouldBlockEscape={(event) => {
        const target = event.target;
        return (
          target instanceof HTMLInputElement &&
          target.dataset.testid === "settings-hub-search" &&
          Boolean(target.value)
        );
      }}
    >
      <SettingsHubView inModal />
    </OverlayModal>
  );
}
