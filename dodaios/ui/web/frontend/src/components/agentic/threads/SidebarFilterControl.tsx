import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AlertCircle, BellDot, Check, Clock, Flag, ListFilter, Loader2, RotateCcw, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { useTeamThreads } from "@/lib/teamThreadsApi";
import { useEventStore } from "@/store/events";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import {
  SIDEBAR_STATE_FILTERS,
  activeSidebarFilterCount,
  hasActiveSidebarFilters,
  useSidebarFiltersStore,
  type SidebarStateFilter,
} from "@/store/sidebarFilters";
import {
  THREAD_FLAG_COLOR,
  THREAD_FLAG_KINDS,
  useThreadFlagsStore,
  type ThreadFlagKind,
} from "@/store/threadFlags";
import { useFlagName } from "./ThreadFlags";
import { ThreadMenuHeading, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";
import { countSidebarFilters } from "./sidebarFilterModel";
import { projectIdFor, useThreadChatStore } from "./threadModel";
import { FOCUS_RING } from "./threadTreeParts";

/** Keyboard focus goes back to the filter button when the control that held it unmounts. */
function focusFilterButton() {
  document.querySelector<HTMLElement>('[data-testid="sidebar-filter"]')?.focus();
}

function StateFilterIcon({ kind, className }: { kind: SidebarStateFilter; className?: string }) {
  switch (kind) {
    case "in_progress":
      return <Loader2 aria-hidden className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground", className)} strokeWidth={1.75} />;
    case "waiting_on_you":
      return <AlertCircle aria-hidden className={cn("h-3.5 w-3.5 shrink-0 text-warning", className)} strokeWidth={1.75} />;
    case "attention":
      return <BellDot aria-hidden className={cn("h-3.5 w-3.5 shrink-0 text-accent", className)} strokeWidth={1.75} />;
    case "recent":
      return <Clock aria-hidden className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground", className)} strokeWidth={1.75} />;
  }
}

function SolidFlagIcon({ kind, className }: { kind: ThreadFlagKind; className?: string }) {
  return (
    <Flag
      aria-hidden
      className={cn("h-3.5 w-3.5 shrink-0", THREAD_FLAG_COLOR[kind], className)}
      fill="currentColor"
      strokeWidth={1.75}
    />
  );
}

function FilterCheckRow({
  icon,
  label,
  checked,
  count,
  testId,
  onToggle,
  autoFocus = false,
}: {
  icon: ReactNode;
  label: string;
  checked: boolean;
  count: number;
  testId: string;
  onToggle: () => void;
  autoFocus?: boolean;
}) {
  return (
    <button
      type="button"
      role="menuitemcheckbox"
      aria-checked={checked}
      data-testid={testId}
      autoFocus={autoFocus}
      onClick={onToggle}
      className={cn(
        "flex min-h-8 w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-sm transition-[transform,color,background-color] duration-150 ease-out active:scale-[0.99] motion-reduce:transform-none",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        checked ? "bg-secondary text-foreground-strong" : "text-foreground hover:bg-secondary/70",
      )}
    >
      <span className="flex h-4 w-4 shrink-0 items-center justify-center">{icon}</span>
      <span className="min-w-0 flex-1 truncate">{label}</span>
      <span className="flex shrink-0 items-center gap-1.5">
        {checked && <Check aria-hidden className="h-3.5 w-3.5 text-primary" strokeWidth={2} />}
        <span
          data-testid={`${testId}-count`}
          className="min-w-[1.25rem] text-right text-xs tabular-nums text-muted-foreground"
        >
          {count}
        </span>
      </span>
    </button>
  );
}

function SidebarFilterPopoverBody({ onClose }: { onClose: () => void }) {
  const t = useT();
  const flagLabel = useFlagName();
  const states = useSidebarFiltersStore((s) => s.states);
  const flags = useSidebarFiltersStore((s) => s.flags);
  const toggleState = useSidebarFiltersStore((s) => s.toggleState);
  const toggleAnyFlag = useSidebarFiltersStore((s) => s.toggleAnyFlag);
  const toggleFlagKind = useSidebarFiltersStore((s) => s.toggleFlagKind);
  const clearAll = useSidebarFiltersStore((s) => s.clearAll);

  const projects = useIdeProjectsStore((s) => s.projects);
  const sessions = useThreadChatStore((s) => s.sessions);
  const environment = useSidebarFiltersStore((s) => s.environment);
  const teams = useTeamThreads(false).data;
  const activeSessionId = useThreadChatStore((s) => s.activeSessionId);
  const onCoding = useEventStore((s) => IDE_SECTIONS.includes(s.activeSection));
  const layout = useIdeThreadsStore((s) => s.layout);
  const paneOpen = useIdeThreadsStore((s) => s.pane !== null);
  const selection = useIdeThreadsStore((s) => s.selection);
  const projectOf = useIdeThreadsStore((s) => s.projectOf);
  const seen = useIdeThreadsStore((s) => s.seen);
  const archived = useIdeThreadsStore((s) => s.archived);
  const flagsMap = useThreadFlagsStore((s) => s.flags);

  const counts = useMemo(() => {
    const visibleProjects = projects.filter((p) => !p.archived && !p.scratch);
    const activeSessions = sessions.filter(
      (session) =>
        !session.team_id &&
        (environment === "all" || (environment === "local" ? !session.computer_id : session.computer_id === environment)) &&
        !(session.session_id in archived) &&
        projectIdFor(session, visibleProjects, projectOf) !== null,
    );
    const visibleTeams = (teams ?? []).filter(
      (team) => projectIdFor({ session_id: team.team_id, cwd: team.cwd }, visibleProjects, projectOf) !== null,
    );
    const onStage = layout !== "grid" && onCoding;
    const openSessionId = onStage && !paneOpen ? (selection.sessionId ?? activeSessionId) : null;
    return countSidebarFilters(activeSessions, visibleTeams, flagsMap, seen, openSessionId, Date.now());
  }, [projects, sessions, teams, environment, archived, projectOf, layout, onCoding, paneOpen, selection.sessionId, activeSessionId, flagsMap, seen]);

  const active = hasActiveSidebarFilters({ states, flags });

  return (
    <div role="menu" data-testid="sidebar-filter-menu">
      <ThreadMenuHeading>{t("sidebar.filters.status_heading")}</ThreadMenuHeading>
      {SIDEBAR_STATE_FILTERS.map((kind) => (
        <FilterCheckRow
          key={kind}
          testId={`sidebar-filter-state-${kind}`}
          icon={<StateFilterIcon kind={kind} />}
          label={t(`sidebar.filters.state_${kind}`)}
          checked={states.includes(kind)}
          count={counts.states[kind]}
          onToggle={() => toggleState(kind)}
          autoFocus={kind === SIDEBAR_STATE_FILTERS[0]}
        />
      ))}
      <ThreadMenuSeparator />
      <ThreadMenuHeading>{t("sidebar.filters.flags_heading")}</ThreadMenuHeading>
      <FilterCheckRow
        testId="sidebar-filter-flag-any"
        icon={<Flag aria-hidden className="h-3.5 w-3.5 text-muted-foreground" strokeWidth={1.75} />}
        label={t("sidebar.filters.flag_any")}
        checked={flags === "any"}
        count={counts.anyFlag}
        onToggle={toggleAnyFlag}
      />
      {THREAD_FLAG_KINDS.map((kind) => (
        <FilterCheckRow
          key={kind}
          testId={`sidebar-filter-flag-${kind}`}
          icon={<SolidFlagIcon kind={kind} />}
          label={flagLabel(kind)}
          checked={Array.isArray(flags) && flags.includes(kind)}
          count={counts.flags[kind]}
          onToggle={() => toggleFlagKind(kind)}
        />
      ))}
      {active && (
        <>
          <ThreadMenuSeparator />
          <button
            type="button"
            role="menuitem"
            data-testid="sidebar-filter-clear-menu"
            onClick={() => {
              clearAll();
              onClose();
              focusFilterButton();
            }}
            className={cn(
              "flex min-h-8 w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-sm text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
            )}
          >
            <RotateCcw aria-hidden className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} />
            <span className="truncate">{t("sidebar.filters.clear")}</span>
          </button>
        </>
      )}
    </div>
  );
}

/**
 * Compact icon button in `SidebarHead` beside Search. Stays quiet at 0 extra
 * height while idle and highlights with a count badge when filters are active.
 */
export function SidebarFilterButton() {
  const t = useT();
  const layout = useIdeThreadsStore((state) => state.layout);
  const states = useSidebarFiltersStore((state) => state.states);
  const flags = useSidebarFiltersStore((state) => state.flags);
  const anchor = useRef<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => { if (layout === "grid") setOpen(false); }, [layout]);

  if (layout === "grid") return null;

  const activeCount = activeSidebarFilterCount({ states, flags });
  const label =
    activeCount > 0
      ? fill(t("sidebar.filters.button_active_aria"), { count: activeCount })
      : t("sidebar.filters.button_aria");

  return (
    <>
      <button
        ref={anchor}
        type="button"
        data-testid="sidebar-filter"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={label}
        title={label}
        onClick={() => setOpen((prev) => !prev)}
        className={cn(
          "relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-[transform,color,background-color] duration-150 ease-out active:scale-[0.97] motion-reduce:transform-none",
          activeCount > 0 || open
            ? "bg-secondary text-foreground"
            : "text-muted-foreground hover:bg-secondary hover:text-foreground",
          FOCUS_RING,
        )}
      >
        <ListFilter aria-hidden className="h-4 w-4" strokeWidth={1.75} />
        {activeCount > 0 && (
          <span
            aria-hidden
            data-testid="sidebar-filter-badge"
            className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-semibold leading-none tabular-nums text-primary-foreground ring-2 ring-background"
          >
            {activeCount}
          </span>
        )}
      </button>
      <ThreadPopover
        anchor={anchor}
        open={open}
        onClose={() => setOpen(false)}
        align="end"
        width={252}
        label={t("sidebar.filters.popover_aria")}
      >
        <SidebarFilterPopoverBody onClose={() => setOpen(false)} />
      </ThreadPopover>
    </>
  );
}

/**
 * Removable chips + live match count shown at the top of `sidebar-chat-list`
 * whenever at least one filter is active, so hidden threads are never mistaken
 * for missing ones.
 */
export function SidebarActiveFilterBar({
  matchedCount,
  totalCount,
}: {
  matchedCount: number;
  totalCount: number;
}) {
  const t = useT();
  const flagLabel = useFlagName();
  const states = useSidebarFiltersStore((s) => s.states);
  const flags = useSidebarFiltersStore((s) => s.flags);
  const store = useSidebarFiltersStore.getState;
  const removeState = (kind: SidebarStateFilter) => { store().removeState(kind); focusFilterButton(); };
  const removeFlagKind = (kind: ThreadFlagKind) => { store().removeFlagKind(kind); focusFilterButton(); };
  const clearFlagFilter = () => { store().clearFlagFilter(); focusFilterButton(); };
  const clearAll = () => { store().clearAll(); focusFilterButton(); };

  if (!hasActiveSidebarFilters({ states, flags })) return null;

  const chipClass =
    "inline-flex max-w-full items-center gap-1 rounded-full border border-border/80 bg-secondary/90 py-0.5 pl-2 pr-1 text-xs font-medium text-foreground";
  const removeBtnClass = cn(
    "flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-[transform,color,background-color] duration-150 ease-out hover:bg-background/80 hover:text-foreground active:scale-95 motion-reduce:transform-none",
    FOCUS_RING,
  );

  return (
    <div
      data-testid="sidebar-active-filters"
      role="region"
      aria-label={t("sidebar.filters.active_region_aria")}
      className="mx-1 mb-1 mt-1.5 rounded-lg border border-border/70 bg-muted/35 px-2 py-1.5"
    >
      <div className="flex flex-wrap items-center gap-1">
        {states.map((kind) => {
          const text = t(`sidebar.filters.state_${kind}`);
          return (
            <span key={kind} data-testid={`sidebar-active-chip-state-${kind}`} className={chipClass}>
              <StateFilterIcon kind={kind} className="h-3 w-3" />
              <span className="truncate">{text}</span>
              <button
                type="button"
                aria-label={fill(t("sidebar.filters.remove_chip"), { label: text })}
                onClick={() => removeState(kind)}
                className={removeBtnClass}
              >
                <X aria-hidden className="h-3 w-3" strokeWidth={2} />
              </button>
            </span>
          );
        })}
        {flags === "any" && (
          <span data-testid="sidebar-active-chip-flag-any" className={chipClass}>
            <Flag aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground" strokeWidth={1.75} />
            <span className="truncate">{t("sidebar.filters.flag_any")}</span>
            <button
              type="button"
              aria-label={fill(t("sidebar.filters.remove_chip"), { label: t("sidebar.filters.flag_any") })}
              onClick={clearFlagFilter}
              className={removeBtnClass}
            >
              <X aria-hidden className="h-3 w-3" strokeWidth={2} />
            </button>
          </span>
        )}
        {Array.isArray(flags) &&
          flags.map((kind) => {
            const text = flagLabel(kind);
            return (
              <span key={kind} data-testid={`sidebar-active-chip-flag-${kind}`} className={chipClass}>
                <SolidFlagIcon kind={kind} className="h-3 w-3" />
                <span className="truncate">{text}</span>
                <button
                  type="button"
                  aria-label={fill(t("sidebar.filters.remove_chip"), { label: text })}
                  onClick={() => removeFlagKind(kind)}
                  className={removeBtnClass}
                >
                  <X aria-hidden className="h-3 w-3" strokeWidth={2} />
                </button>
              </span>
            );
          })}
      </div>
      <div className="mt-1.5 flex items-center justify-between gap-2 px-0.5 text-xs text-muted-foreground">
        <span data-testid="sidebar-filter-summary" className="tabular-nums">
          {fill(t("sidebar.filters.shown_count"), { shown: matchedCount, total: totalCount })}
        </span>
        <button
          type="button"
          data-testid="sidebar-filter-clear"
          onClick={clearAll}
          className={cn(
            "rounded px-1 py-0.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground",
            FOCUS_RING,
          )}
        >
          {t("sidebar.filters.clear_short")}
        </button>
      </div>
    </div>
  );
}

/** Calm zero-match state inside the thread list with one-click filter reset. */
export function SidebarFilteredEmpty() {
  const t = useT();
  const clearAll = () => { useSidebarFiltersStore.getState().clearAll(); focusFilterButton(); };
  return (
    <div
      data-testid="sidebar-filter-empty"
      role="status"
      className="mx-1 my-2 flex flex-col items-center gap-2 rounded-lg border border-border/70 bg-muted/35 px-3 py-4 text-center"
    >
      <ListFilter aria-hidden className="h-4 w-4 text-muted-foreground/70" strokeWidth={1.75} />
      <p className="text-sm text-muted-foreground">{t("sidebar.filters.empty")}</p>
      <button
        type="button"
        data-testid="sidebar-filter-empty-clear"
        onClick={clearAll}
        className={cn(
          "inline-flex h-7 items-center rounded-md bg-secondary px-2.5 text-xs font-medium text-foreground transition-[transform,background-color] duration-150 ease-out hover:bg-secondary/80 active:scale-[0.97] motion-reduce:transform-none",
          FOCUS_RING,
        )}
      >
        {t("sidebar.filters.clear")}
      </button>
    </div>
  );
}
