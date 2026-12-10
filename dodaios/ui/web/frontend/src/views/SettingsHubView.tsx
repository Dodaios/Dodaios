import * as Dialog from "@radix-ui/react-dialog";
import { QueryClientContext } from "@tanstack/react-query";
import { isTourEvent } from "@/components/onboarding/tourEvents";
import { lazy, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState, type ComponentType, type LazyExoticComponent } from "react";
import { ArrowUpRight, Loader2, Search, X } from "lucide-react";
import { boardSummaryQuery } from "@/hooks/useBoard";
import { boardInsightsQuery } from "@/hooks/useBoardInsights";
import { fetchJson, type ProfileResponse } from "@/views/profile/api";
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
import { useEventStore } from "@/store/events";
import { useSettingsJump } from "@/store/settingsJump";
import { useSectionHealth } from "@/hooks/useProviders";
import { useT, useUiLanguage } from "@/i18n";
import { isComboboxPanelEvent } from "@/components/ui/combobox";
import {
  searchSettingsOptions,
  searchSettingsPages,
  useSettingsSearchLocale,
} from "@/views/settings/settingsSearch";
import { apiKeysHealthError } from "@/lib/apiKeysTab";
import { cn } from "@/lib/utils";

/**
 * The Settings hub — essential personal and app settings behind one full-window
 * page over the user's current section, with a searchable left navigation in
 * three groups (You · Voice · Assistant, see views/settings/hubNav) and the
 * selected section on the right.
 *
 * Same merged-section pattern as VoiceHubView / ClisHubView: the active
 * section id IS the tab state, so deep links, voice commands ("open the API
 * keys"), the deck and detached windows keep landing on the right tab with no
 * extra routing. The merged-in ids ("telephony", "taskbar", "languages",
 * "telephony-setup") resolve to the tab that hosts their content today,
 * exactly like MainView used to map them to standalone views.
 *
 * Tab labels and icons resolve from `NAV_GROUPS` (via `resolveNavLabel`, so
 * every locale behaves exactly like the sidebar rows did) — no second
 * hand-written list to drift (AP-4). The General page has no entry of its
 * own: each of its rendered groups sits in exactly one slice ("Language & app",
 * "Voice & wake word"), so no setting is listed twice.
 *
 * Tab contents stay code-split one `lazy` boundary per view, so opening the
 * hub still only pays for the shell plus the visible tab.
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
const AppshotsTab = lazy(() =>
  import("@/views/AppshotsView").then((m) => ({ default: m.AppshotsView })),
);
const ShortcutsTab = lazy(() =>
  import("@/views/ShortcutsView").then((m) => ({ default: m.ShortcutsView })),
);
const PetsTab = lazy(() =>
  import("@/views/PetsView").then((m) => ({ default: m.PetsView })),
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

const TAB_CONTENT: Record<HubContent, LazyExoticComponent<ComponentType>> = {
  settings: SettingsTab,
  profile: ProfileTab,
  "agent-instructions": AssistantTab,
  socials: SocialsTab,
  apikeys: ApiKeysTab,
  "telephony-setup": TelephonySetupTab,
  computers: ComputersTab,
  phone: PhoneTab,
  appshots: AppshotsTab,
  shortcuts: ShortcutsTab,
  pets: PetsTab,
  designs: DesignsTab,
  notifications: NotificationsTab,
  trust: TrustTab,
  costs: CostsTab,
  feedback: FeedbackTab,
};

// `NAV_GROUPS` plus the footer: "feedback" lives in `NAV_FOOTER_ITEMS`, not in
// a group (same lookup as TopBar/DockRail) — without it the hub cannot resolve
// its own tenth entry.
const ALL_NAV_ITEMS: readonly NavItem[] = [
  ...NAV_GROUPS.flat(),
  ...NAV_FOOTER_ITEMS,
  ...SETTINGS_HUB_ONLY_ITEMS,
];

function findNavItem(id: HubTabId): NavItem {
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

export function SettingsHubView() {
  const t = useT();
  const language = useUiLanguage();
  useSettingsSearchLocale(language);
  const active = useEventStore((s) => s.activeSection);
  const setActive = useEventStore((s) => s.setActiveSection);
  const [query, setQuery] = useState("");
  const [searchTarget, setSearchTargetState] = useState<string | null>(null);
  // The slice of the General page picked in the nav ("Voice & wake word" …);
  // null shows the first one. View state only: the section stays "settings".
  const [pickedPage, setPickedPage] = useState<HubPageKey | null>(null);
  const { health: sectionHealth } = useSectionHealth();
  // A search hit or a jump opens the slice that holds its anchor.
  const setSearchTarget = (target: string | null) => {
    if (target) setPickedPage(pageForTarget(target));
    setSearchTargetState(target);
  };

  // A group picked in the quick switcher while the hub was closed (or open on
  // another tab) — take it over once; see store/settingsJump.
  const pendingJump = useSettingsJump((s) => s.target);
  useEffect(() => {
    if (pendingJump === null) return;
    const target = useSettingsJump.getState().take();
    if (target) {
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
    });
    void queryClient.prefetchQuery(boardSummaryQuery);
    void queryClient.prefetchQuery(boardInsightsQuery);
  }, [queryClient]);

  // Warm the Profile chunk and stats as soon as Settings opens so clicking
  // Profile renders immediately without waiting on a cold round-trip.
  useEffect(() => {
    prefetchProfile();
  }, [prefetchProfile]);

  // Leaving the General page forgets the slice; coming back shows the first.
  useEffect(() => {
    if (active !== "settings") setPickedPage(null);
  }, [active]);

  const { content, highlight, page } = resolveHubTab(active, pickedPage);
  const Content = TAB_CONTENT[content];

  const labelOf = (entry: HubEntry) => {
    if (entry.kind !== "tab") return t(entry.labelKey);
    return resolveNavLabel(t, findNavItem(entry.id));
  };
  const iconOf = (entry: HubEntry) => (entry.kind === "tab" ? findNavItem(entry.id).icon : entry.icon);
  const needle = query.trim().toLowerCase();
  const matches = (entry: HubEntry) =>
    needle === "" || labelOf(entry).toLowerCase().includes(needle);

  // Under twenty entries — filtered inline; no memo needed at this size.
  const visibleGroups = HUB_GROUPS.map((group) => ({
    ...group,
    items: group.entries.filter(matches),
  })).filter((group) => group.items.length > 0);
  const optionMatches = searchSettingsOptions(language, query, t);
  const pageMatches = searchSettingsPages(language, query, t)
    .filter((match) => !visibleGroups.some((group) =>
      group.items.some((entry) => entry.kind === "tab" && entry.id === match.id)))
    .map((match) => ({ ...match, label: labelOf({ kind: "tab", id: match.id }) }));

  // The health signal the sidebar row used to carry, now on the hub's own
  // nav: a hard provider error on API Keys. Badge only, never a toast.
  const apikeysHasError = useMemo(() => apiKeysHealthError(sectionHealth), [sectionHealth]);

  const pick = (entry: HubEntry) => {
    setQuery("");
    setSearchTarget(null);
    if (entry.kind === "page") {
      setPickedPage(entry.key);
      setActive("settings");
      return;
    }
    setPickedPage(null);
    // A link leaves the hub: its section is not a hub id, so the router
    // closes Settings and opens that page.
    setActive(entry.id);
  };

  const renderNavItem = (entry: HubEntry) => {
    const Icon = iconOf(entry);
    const key = entryKey(entry);
    const isActive = key === highlight;
    const showAlert = entry.kind === "tab" && entry.id === "apikeys" && apikeysHasError;
    const hint = showAlert ? t("sidebar.apikeys_alert") : entry.kind === "link" ? t("design.settings.opens_page") : undefined;
    return (
      <li key={key}>
        <button
          type="button"
          data-testid={entryTestId(entry)}
          data-kind={entry.kind}
          onClick={() => pick(entry)}
          onMouseEnter={entry.kind === "tab" && entry.id === "profile" ? prefetchProfile : undefined}
          onFocus={entry.kind === "tab" && entry.id === "profile" ? prefetchProfile : undefined}
          title={hint}
          aria-current={isActive ? "page" : undefined}
          className={cn(
            "group flex h-8 w-full items-center gap-2.5 rounded-md px-2.5 text-sm transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            isActive
              ? "bg-secondary font-medium text-foreground-strong"
              : "text-foreground-secondary hover:bg-secondary hover:text-foreground",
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

  return (
    <div data-testid="settings-hub" className="flex h-full min-h-0 flex-col md:flex-row">
      <aside
        data-testid="settings-hub-sidebar"
        className="jarvis-nav-surface flex max-h-72 w-full shrink-0 flex-col border-b border-border md:max-h-none md:w-60 md:border-b-0"
      >
        <div className="px-3 pb-1 pt-3">
          {/* No way-out row of its own: the caption's back arrow and Escape
              leave the page, so the heading opens the nav. */}
          <div className="flex flex-wrap items-center justify-between gap-1 pb-3">
            <p className="px-2.5 pt-1 font-display text-lg font-semibold text-foreground-strong">
              {t("nav.settings")}
            </p>
          </div>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <input type="text" role="searchbox" data-testid="settings-hub-search" value={query} onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Escape") setQuery(""); }}
              placeholder={t("settings_hub.search_placeholder")}
              aria-label={t("settings_hub.search_placeholder")}
              className="h-8 w-full rounded-md border border-transparent bg-secondary pl-8 pr-8 text-sm text-foreground placeholder:text-foreground-faint focus:border-accent focus:outline-none focus:ring-2 focus:ring-ring"
            />
            {query && <button type="button" onClick={() => setQuery("")}
              aria-label={t("settings_hub.clear_search")}
              className="absolute right-1 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <X className="h-3.5 w-3.5" aria-hidden />
            </button>}
          </div>
        </div>
        <nav aria-label={t("nav.settings")}
          className="min-h-0 flex-1 overflow-y-auto px-3 pb-5 scrollbar-jarvis">
          <ul>
            {visibleGroups.map((group) => (
              <li key={group.id} data-testid={`settings-hub-group-${group.id}`}>
                <p className="px-2.5 pb-1.5 pt-5 text-xs font-medium text-muted-foreground">
                  {t(group.labelKey)}
                </p>
                <ul className="space-y-0.5">{group.items.map(renderNavItem)}</ul>
              </li>
            ))}
          </ul>
          {pageMatches.length > 0 && (
            <div data-testid="settings-hub-page-results">
              <p className="px-2.5 pb-1.5 pt-5 text-xs font-medium text-muted-foreground">
                {t("settings_hub.search_pages")}
              </p>
              <ul className="space-y-0.5">
                {pageMatches.map((match) => (
                  <li key={match.id}>
                    <button type="button" data-testid={`settings-hub-page-${match.id}`}
                      onClick={() => {
                        setSearchTarget(null);
                        setQuery("");
                        setActive(match.id);
                      }}
                      className="flex w-full flex-col rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                      <span className="text-sm font-medium text-foreground">{match.label}</span>
                      {match.detail && <span className="w-full truncate text-xs text-muted-foreground" title={match.detail}>{match.detail}</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {optionMatches.length > 0 && (
            <div data-testid="settings-hub-option-results">
              <p className="px-2.5 pb-1.5 pt-5 text-xs font-medium text-muted-foreground">
                {t("settings_hub.search_results")}
              </p>
              <ul className="space-y-0.5">
                {optionMatches.map((match) => (
                  <li key={match.id}>
                    <button type="button" data-testid={`settings-hub-option-${match.id}`}
                      onClick={() => {
                        setSearchTarget(match.id);
                        setQuery("");
                        setActive("settings");
                      }}
                      className="flex w-full flex-col rounded-md px-2.5 py-1.5 text-left transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                      <span className="text-sm font-medium text-foreground">{match.label}</span>
                      {match.detail && <span className="w-full truncate text-xs text-muted-foreground" title={match.detail}>{match.detail}</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {needle && visibleGroups.length === 0 && pageMatches.length === 0 && optionMatches.length === 0 && (
            <p role="status" className="px-2.5 py-5 text-sm text-muted-foreground">
              {t("settings_hub.no_results")}
            </p>
          )}
        </nav>
      </aside>
      <div className="jarvis-sheet relative flex min-h-0 min-w-0 flex-1 flex-col">
        <div data-testid="settings-hub-content" className="min-h-0 flex-1 overflow-y-auto scrollbar-jarvis">
          {/* One measure for every tab: each page runs the full width of this
              column with its header and body on the same left edge, and the
              column centres once a very wide window would stretch rows apart. */}
          <div
            data-testid="settings-hub-column"
            className="mx-auto h-full w-full max-w-[1440px]"
          >
            <Suspense fallback={<HubLoadingFallback />}>
              {content === "settings"
                ? <SettingsTab
                    searchTarget={searchTarget}
                    onSearchTargetHandled={() => setSearchTargetState(null)}
                    sections={page ? HUB_PAGES[page] : undefined}
                    title={page ? labelOf(PAGE_ENTRIES[page]) : undefined}
                  />
                : <Content />}
            </Suspense>
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * The hub as a full-window page over the current section: it covers the app
 * sidebar and the stage, wears the same gray ground + rounded reading sheet as
 * the app shell, and starts BELOW the 32 px window caption, so back/forward,
 * the drag strip and the window controls stay visible and live. The app root
 * is `isolate`, so the caption's own z-index cannot lift it over this portal;
 * leaving the strip uncovered is the only way it shows. Closing it — the
 * caption's back arrow or Escape — returns to the section behind it.
 *
 * Positioned with fixed insets rather than a transform: a transform would turn
 * the dialog into the containing block of every `position: fixed` layer a tab
 * renders inline (an image preview, view-level dialogs) and trap them inside
 * the page instead of covering the screen.
 */
export function SettingsHubDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
  const content = useRef<HTMLDivElement>(null);
  const opener = useRef(document.activeElement);
  // A nested modal inside a tab (credential dialogs, pickers) owns outside
  // clicks and Escape while it is open; so does an open combobox panel.
  // The first-run guide dims the window over this dialog and points into it;
  // a click on its card or its dim must not read as "outside" and close the
  // very page it is pointing at.
  // The window caption stays live above the page: its controls minimise,
  // maximise or drag the window, which must not close the hub.
  const nestedOwnsEvent = (event: Event) =>
    isComboboxPanelEvent(event) ||
    (event.target instanceof Element && event.target.closest('[data-testid="window-caption"]') != null) ||
    content.current?.querySelector('[aria-modal="true"]') != null ||
    isTourEvent(event);
  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-x-0 bottom-0 top-8 z-40 jarvis-nav-surface" />
        <Dialog.Content
          data-testid="settings-hub-dialog"
          ref={content}
          aria-describedby={undefined}
          onCloseAutoFocus={(event) => {
            const previous = opener.current;
            const target = previous instanceof HTMLElement && previous.isConnected && previous !== document.body
              ? previous
              : document.querySelector<HTMLElement>("main");
            if (!target) return;
            // This route-driven dialog has no Radix Trigger to restore focus to.
            event.preventDefault();
            const needsTabIndex = target.tagName === "MAIN" && !target.hasAttribute("tabindex");
            if (needsTabIndex) target.setAttribute("tabindex", "-1");
            target.focus({ preventScroll: true });
            if (needsTabIndex) target.removeAttribute("tabindex");
          }}
          onPointerDownOutside={(event) => { if (nestedOwnsEvent(event)) event.preventDefault(); }}
          onFocusOutside={(event) => { if (nestedOwnsEvent(event)) event.preventDefault(); }}
          onInteractOutside={(event) => { if (nestedOwnsEvent(event)) event.preventDefault(); }}
          onEscapeKeyDown={(event) => {
            if (content.current?.querySelector('[aria-modal="true"]')) {
              event.preventDefault();
              return;
            }
            // Escape in a filled search box clears the search first.
            const target = event.target;
            if (target instanceof HTMLInputElement && target.dataset.testid === "settings-hub-search" && target.value) {
              event.preventDefault();
            }
          }}
          className="jarvis-nav-surface fixed inset-x-0 bottom-0 top-8 z-40 flex flex-col overflow-hidden text-foreground outline-none"
        >
          <Dialog.Title className="sr-only">{t("nav.settings")}</Dialog.Title>
          <SettingsHubView />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
