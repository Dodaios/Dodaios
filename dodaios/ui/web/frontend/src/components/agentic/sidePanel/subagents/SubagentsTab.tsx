import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  GitBranch,
  Info,
  Layers,
  List,
  Network,
  Search,
  Wrench,
  X,
} from "lucide-react";
import { traceDuration } from "@/components/agentchat/traceEntries";
import { AgentMark } from "@/components/agentic/AgentMark";
import { shortCount, type SubagentEntry } from "@/components/agentic/threads/subagents";
import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import { LiveClock, SubagentMark, SubagentProgress } from "@/components/agentic/threads/ThreadSubagents";
import { useSubagentIntent } from "@/components/agentic/threads/useSubagentDiscovery";
import { fill, useT } from "@/i18n";
import type { AgentChatProvider } from "@/lib/agentChatCatalogTypes";
import { cn } from "@/lib/utils";
import { useThreadSubagentsStore } from "@/store/threadSubagents";
import { SubagentDetailView } from "./SubagentDetailView";
import {
  SUBAGENT_PAGE_SIZE,
  aggregateMetrics,
  capabilityModeKey,
  cliCapabilityOf,
  codingCliCapabilityRows,
  filterSubagents,
  flatOrderSubagents,
  groupSubagents,
  workflowLabelKey,
  type SubagentFilterStatus,
  type SubagentGroupSection,
  type SubagentViewMode,
} from "./subagentsModel";

function previewLine(entry: SubagentEntry, runningLabel: string): string {
  if (entry.status === "running") {
    return entry.activity || entry.lastTool || runningLabel;
  }
  const source = entry.summary || entry.prompt || "";
  return source.split(/\r?\n/).map((line) => line.replace(/^[#>*\-\s]+/, "").trim()).find(Boolean) ?? "";
}

function CliMatrixDrawer({
  providers,
  activeRunner,
  onClose,
}: {
  providers: readonly AgentChatProvider[];
  activeRunner: string;
  onClose: () => void;
}) {
  const t = useT();
  const cliRows = useMemo(() => codingCliCapabilityRows(providers), [providers]);

  return (
    <div
      data-testid="subagents-cli-matrix"
      className="flex min-h-0 flex-1 flex-col overflow-hidden bg-background"
    >
      <div className="flex shrink-0 items-center justify-between border-b border-border px-3 py-2">
        <div className="flex items-center gap-2 text-xs font-medium text-foreground-strong">
          <Info className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
          <span>{t("ide_side_panel.subagents.cli_matrix_title")}</span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label={t("common.close")}
          className="flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground"
        >
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      </div>
      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3 scrollbar-jarvis">
        <p className="text-xs leading-relaxed text-muted-foreground">
          {t("ide_side_panel.subagents.cli_matrix_intro")}
        </p>
        {cliRows.map((row) => {
          const cap = cliCapabilityOf(row)!;
          const runnerKey = row.cli_runner || row.runner;
          const isCurrent = row.runner === activeRunner || runnerKey === activeRunner;
          return (
            <div
              key={runnerKey}
              data-testid={`subagents-cli-row-${runnerKey}`}
              className={cn(
                "rounded-lg border p-2.5 text-xs",
                isCurrent ? "border-ring/60 bg-secondary/40" : "border-border bg-card",
              )}
            >
              <div className="flex items-center gap-2">
                <AgentMark agent={row.agent || ""} label={row.label} size="sm" />
                <span className="font-medium text-foreground-strong">{row.label}</span>
                <span
                  className={cn(
                    "ml-auto rounded px-1.5 py-0.5 text-[10.5px] font-medium",
                    cap.supported
                      ? "bg-success/15 text-success"
                      : "bg-warning/15 text-warning",
                  )}
                >
                  {t(capabilityModeKey(cap))}
                </span>
              </div>
              {cap.workflows.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {cap.workflows.map((wf) => {
                    const key = workflowLabelKey(wf);
                    return (
                      <span
                        key={wf}
                        className="rounded border border-border bg-secondary/50 px-1.5 text-[10.5px] leading-4 text-foreground-secondary"
                      >
                        {key ? t(key) : wf}
                      </span>
                    );
                  })}
                  {cap.max_depth !== null && (
                    <span className="rounded border border-border px-1.5 text-[10.5px] leading-4 text-muted-foreground">
                      {fill(t("ide_side_panel.subagents.max_depth"), { depth: cap.max_depth })}
                    </span>
                  )}
                </div>
              )}
              {(cap.limits || cap.reason) && (
                <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
                  {cap.limits || cap.reason}
                </p>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function SubagentListItem({
  entry,
  indented,
  onSelect,
  warm,
}: {
  entry: SubagentEntry;
  indented: boolean;
  onSelect: (id: string) => void;
  warm: (threadId?: string) => Record<string, unknown>;
}) {
  const t = useT();
  const running = entry.status === "running";
  const subtitle = previewLine(entry, t("ide_threads.sub_status_running"));
  const threadId = entry.block.subagent?.threadId || entry.taskId || undefined;
  const padLeft = indented && entry.depth > 0 ? Math.min(entry.depth, 4) * 14 + 10 : 10;

  return (
    <button
      type="button"
      {...warm(threadId)}
      onClick={() => onSelect(entry.id)}
      data-testid="subagents-tab-row"
      data-agent-id={entry.id}
      data-status={entry.status}
      style={{ paddingLeft: padLeft }}
      className={cn(
        "group flex w-full min-w-0 items-start gap-2 rounded-lg border border-transparent px-2.5 py-2 text-left transition-colors",
        "hover:border-border/80 hover:bg-secondary/55 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        entry.waiting && running && "border-warning/35 bg-warning/5",
        entry.status === "failed" && "border-destructive/25 bg-destructive/5",
      )}
    >
      <span className="mt-0.5 shrink-0">
        <SubagentMark status={entry.status} waiting={entry.waiting} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="min-w-0 truncate text-[13px] font-medium text-foreground-strong">
            {entry.title}
          </span>
          {entry.agentType && (
            <span className="shrink-0 rounded border border-border px-1 text-[10.5px] leading-4 text-muted-foreground">
              {entry.agentType}
            </span>
          )}
          {entry.model && (
            <span className="shrink-0 rounded bg-secondary px-1.5 text-[10.5px] leading-4 text-foreground-secondary">
              {entry.model}
            </span>
          )}
          {entry.isolation && (
            <span className="inline-flex shrink-0 items-center gap-0.5 rounded border border-border px-1 text-[10.5px] leading-4 text-muted-foreground">
              <GitBranch className="h-2.5 w-2.5" aria-hidden />
              {entry.isolation}
            </span>
          )}
        </span>
        {subtitle && (
          <span
            className={cn(
              "mt-0.5 block truncate text-xs text-muted-foreground",
              running && !entry.waiting && "live-tool-shine",
              entry.waiting && "text-warning",
              entry.status === "failed" && "text-destructive",
            )}
          >
            {subtitle}
          </span>
        )}
        <span className="mt-1 flex flex-wrap items-center gap-2.5 text-[11px] text-muted-foreground tabular-nums">
          {entry.toolUses !== null && entry.toolUses > 0 && (
            <span className="inline-flex items-center gap-1">
              <Wrench className="h-2.5 w-2.5" aria-hidden />
              {entry.toolUses}
            </span>
          )}
          {entry.tokens !== null && entry.tokens > 0 && (
            <span className="inline-flex items-center gap-1">
              <Cpu className="h-2.5 w-2.5" aria-hidden />
              {shortCount(entry.tokens)}
            </span>
          )}
          <span>
            {running ? (
              <LiveClock since={entry.startedMs} />
            ) : entry.durationMs ? (
              traceDuration(entry.durationMs)
            ) : entry.finishedMs && entry.finishedMs > entry.startedMs ? (
              traceDuration(entry.finishedMs - entry.startedMs)
            ) : null}
          </span>
          {entry.background && (
            <span className="text-[10.5px] text-muted-foreground/80">
              {t("ide_side_panel.subagents.background")}
            </span>
          )}
        </span>
      </span>
      <ChevronRight
        aria-hidden
        className="mt-1 h-3.5 w-3.5 shrink-0 text-muted-foreground/50 transition-colors group-hover:text-foreground"
      />
    </button>
  );
}

function GroupBlock({
  section,
  collapsed,
  showHeader,
  onToggle,
  onSelect,
  warm,
}: {
  section: SubagentGroupSection;
  collapsed: boolean;
  showHeader: boolean;
  onToggle: () => void;
  onSelect: (id: string) => void;
  warm: (threadId?: string) => Record<string, unknown>;
}) {
  const t = useT();
  const [limit, setLimit] = useState(SUBAGENT_PAGE_SIZE);
  const visible = section.entries.slice(0, limit);
  const remaining = section.entries.length - visible.length;

  return (
    <section data-testid={`subagents-group-${section.label}`} className="space-y-1">
      {showHeader && (
        <button
          type="button"
          onClick={onToggle}
          data-testid="subagents-group-toggle"
          className="flex w-full min-w-0 items-center gap-2 rounded-md bg-secondary/45 px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-secondary/75"
        >
          {collapsed ? (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          ) : (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          )}
          <Layers className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
          <span className="min-w-0 flex-1 truncate font-medium text-foreground-strong">
            {section.label}
          </span>
          <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
            {section.running > 0
              ? fill(t("ide_side_panel.subagents.group_running_of"), {
                running: section.running,
                total: section.entries.length,
              })
              : `${section.done}/${section.entries.length}`}
          </span>
          <SubagentProgress entries={section.entries} className="w-14 shrink-0" />
        </button>
      )}
      {!collapsed && (
        <div className="space-y-0.5">
          {visible.map((entry) => (
            <SubagentListItem
              key={entry.id}
              entry={entry}
              indented
              onSelect={onSelect}
              warm={warm}
            />
          ))}
          {remaining > 0 && (
            <button
              type="button"
              onClick={() => setLimit((n) => n + SUBAGENT_PAGE_SIZE)}
              data-testid="subagents-show-more"
              className="w-full rounded-md border border-dashed border-border py-1.5 text-center text-xs text-muted-foreground transition-colors hover:bg-secondary/50 hover:text-foreground"
            >
              {fill(t("ide_side_panel.subagents.show_more"), { count: remaining })}
            </button>
          )}
        </div>
      )}
    </section>
  );
}

/**
 * Dedicated Agentic IDE side-panel tab listing every sub-agent spawned by the
 * active coding agent across all coding CLIs, including large multi-agent
 * workflows (Ultra Code dynamic workflows, Agent Teams, and Antigravity /swarm).
 */
export function SubagentsTab() {
  const t = useT();
  const context = useThreadSubagentsStore((state) => state.context);
  const entries = useThreadSubagentsStore((state) => state.entries);
  const catalog = useThreadChatStore((state) => state.catalog);

  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<SubagentFilterStatus>("all");
  const [viewMode, setViewMode] = useState<SubagentViewMode>("grouped");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const [flatLimit, setFlatLimit] = useState(SUBAGENT_PAGE_SIZE);
  const [showMatrix, setShowMatrix] = useState(false);

  const warm = useSubagentIntent(context?.prepare);

  // Reset inspector and pagination when switching coding threads.
  useEffect(() => {
    setSelectedId(null);
    setCollapsedGroups({});
    setFlatLimit(SUBAGENT_PAGE_SIZE);
  }, [context?.sessionId]);

  const metrics = useMemo(() => aggregateMetrics(entries), [entries]);
  const filtered = useMemo(
    () => filterSubagents(entries, query, statusFilter),
    [entries, query, statusFilter],
  );
  const groups = useMemo(
    () => groupSubagents(filtered, t("ide_side_panel.subagents.ungrouped")),
    [filtered, t],
  );
  const flatRows = useMemo(() => flatOrderSubagents(filtered), [filtered]);
  const selectedEntry = useMemo(
    () => (selectedId ? entries.find((item) => item.id === selectedId) ?? null : null),
    [entries, selectedId],
  );
  const selectedChildren = useMemo(
    () => (selectedEntry ? entries.filter((item) => item.parentId === selectedEntry.id) : []),
    [entries, selectedEntry],
  );

  if (showMatrix) {
    return (
      <CliMatrixDrawer
        providers={catalog?.providers ?? []}
        activeRunner={context?.runner ?? ""}
        onClose={() => setShowMatrix(false)}
      />
    );
  }

  if (selectedEntry && context) {
    return (
      <SubagentDetailView
        sessionId={context.sessionId}
        entry={selectedEntry}
        children={selectedChildren}
        capability={context.capability}
        onBack={() => setSelectedId(null)}
        onSelectChild={setSelectedId}
        onOpenInThread={(id) => useThreadSubagentsStore.getState().openAgent(context.sessionId, id)}
      />
    );
  }

  const capability = context?.capability ?? null;
  const unsupported = Boolean(capability && !capability.supported);
  const hasMultipleGroups = groups.length > 1 || (groups.length === 1 && groups[0].key !== "group:__ungrouped__");

  const statusChips: { id: SubagentFilterStatus; label: string; count: number }[] = [
    { id: "all", label: t("ide_side_panel.subagents.filter_all"), count: metrics.total },
    { id: "running", label: t("ide_threads.sub_status_running"), count: metrics.running },
    ...(metrics.waiting > 0
      ? [{ id: "waiting" as const, label: t("ide_side_panel.subagents.filter_waiting"), count: metrics.waiting }]
      : []),
    ...(metrics.done > 0
      ? [{ id: "done" as const, label: t("ide_threads.sub_status_done"), count: metrics.done }]
      : []),
    ...(metrics.failed > 0
      ? [{ id: "failed" as const, label: t("ide_threads.sub_status_failed"), count: metrics.failed }]
      : []),
    ...(metrics.stopped > 0
      ? [{ id: "stopped" as const, label: t("ide_threads.sub_status_stopped"), count: metrics.stopped }]
      : []),
  ];

  const allCollapsed = hasMultipleGroups && groups.every((g) => collapsedGroups[g.key]);
  const toggleAllGroups = () => {
    const next: Record<string, boolean> = {};
    for (const group of groups) next[group.key] = !allCollapsed;
    setCollapsedGroups(next);
  };

  return (
    <div
      data-testid="ide-side-panel-subagents"
      className="flex h-full min-h-0 flex-col bg-background text-foreground"
    >
      {/* Active coding thread header + capability badge */}
      <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-2">
        {context ? (
          <>
            <AgentMark agent={context.agentKey} label={context.providerLabel} size="sm" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-xs font-medium text-foreground-strong">
                {context.title}
              </div>
              <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <span className="truncate">{context.providerLabel}</span>
                {capability && (
                  <>
                    <span aria-hidden>·</span>
                    <span
                      data-testid="subagents-capability-badge"
                      className={cn(
                        "shrink-0 rounded px-1 leading-4",
                        capability.supported
                          ? "bg-secondary text-foreground-secondary"
                          : "bg-warning/15 text-warning",
                      )}
                    >
                      {t(capabilityModeKey(capability))}
                    </span>
                  </>
                )}
              </div>
            </div>
          </>
        ) : (
          <div className="flex min-w-0 flex-1 items-center gap-2 text-xs text-muted-foreground">
            <Network className="h-4 w-4 shrink-0" aria-hidden />
            <span className="truncate">{t("ide_side_panel.subagents.no_active_thread")}</span>
          </div>
        )}
        <button
          type="button"
          onClick={() => setShowMatrix(true)}
          data-testid="subagents-cli-matrix-button"
          title={t("ide_side_panel.subagents.cli_matrix_title")}
          className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-border px-2 text-[11px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Info className="h-3.5 w-3.5" aria-hidden />
          <span>{t("ide_side_panel.subagents.cli_support")}</span>
        </button>
      </div>

      {/* Live summary bar & filter toolbar when spawned agents exist */}
      {entries.length > 0 && (
        <div className="shrink-0 space-y-2 border-b border-border/70 bg-secondary/20 px-3 py-2.5">
          <div className="flex items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2 font-medium text-foreground-strong tabular-nums">
              <span>{fill(t(metrics.total === 1 ? "ide_threads.subagents_one" : "ide_threads.subagents_other"), { count: metrics.total })}</span>
              {metrics.running > 0 && (
                <span className="rounded-full bg-secondary px-1.5 text-[11px] font-normal text-foreground">
                  {fill(t("ide_threads.count_working"), { count: metrics.running })}
                </span>
              )}
              {metrics.failed > 0 && (
                <span className="rounded-full bg-destructive/15 px-1.5 text-[11px] font-normal text-destructive">
                  {fill(t("ide_threads.count_failed"), { count: metrics.failed })}
                </span>
              )}
            </div>
            <div className="flex shrink-0 items-center gap-2.5 text-[11px] text-muted-foreground tabular-nums">
              {metrics.toolUses > 0 && (
                <span className="inline-flex items-center gap-1">
                  <Wrench className="h-3 w-3" aria-hidden />
                  {metrics.toolUses}
                </span>
              )}
              {metrics.tokens > 0 && (
                <span className="inline-flex items-center gap-1">
                  <Cpu className="h-3 w-3" aria-hidden />
                  {shortCount(metrics.tokens)}
                </span>
              )}
            </div>
          </div>
          <SubagentProgress entries={entries} className="h-1.5 w-full" />

          <div className="flex items-center gap-1.5">
            <div className="relative min-w-0 flex-1">
              <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
              <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={t("ide_side_panel.subagents.search_placeholder")}
                aria-label={t("ide_side_panel.subagents.search_placeholder")}
                data-testid="subagents-search-input"
                className="h-7 w-full rounded-md border border-border bg-background pl-7 pr-6 text-xs text-foreground placeholder:text-muted-foreground focus:border-ring focus:outline-none"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery("")}
                  aria-label={t("ide_side_panel.subagents.clear_search")}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                >
                  <X className="h-3 w-3" aria-hidden />
                </button>
              )}
            </div>
            <div
              role="group"
              aria-label={t("ide_side_panel.subagents.view_mode")}
              className="inline-flex shrink-0 rounded-md border border-border bg-background p-0.5"
            >
              <button
                type="button"
                onClick={() => setViewMode("grouped")}
                data-testid="subagents-view-grouped"
                aria-pressed={viewMode === "grouped"}
                title={t("ide_side_panel.subagents.view_grouped")}
                className={cn(
                  "flex h-6 w-6 items-center justify-center rounded text-muted-foreground transition-colors",
                  viewMode === "grouped" ? "bg-secondary text-foreground" : "hover:text-foreground",
                )}
              >
                <Layers className="h-3.5 w-3.5" aria-hidden />
              </button>
              <button
                type="button"
                onClick={() => setViewMode("flat")}
                data-testid="subagents-view-flat"
                aria-pressed={viewMode === "flat"}
                title={t("ide_side_panel.subagents.view_flat")}
                className={cn(
                  "flex h-6 w-6 items-center justify-center rounded text-muted-foreground transition-colors",
                  viewMode === "flat" ? "bg-secondary text-foreground" : "hover:text-foreground",
                )}
              >
                <List className="h-3.5 w-3.5" aria-hidden />
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1">
            {statusChips.map((chip) => (
              <button
                key={chip.id}
                type="button"
                onClick={() => setStatusFilter(chip.id)}
                data-testid={`subagents-filter-${chip.id}`}
                aria-pressed={statusFilter === chip.id}
                className={cn(
                  "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition-colors",
                  statusFilter === chip.id
                    ? "border-ring/60 bg-secondary font-medium text-foreground-strong"
                    : "border-border/70 bg-background text-muted-foreground hover:bg-secondary/50 hover:text-foreground",
                )}
              >
                <span>{chip.label}</span>
                <span className="tabular-nums opacity-75">{chip.count}</span>
              </button>
            ))}
            {viewMode === "grouped" && hasMultipleGroups && (
              <button
                type="button"
                onClick={toggleAllGroups}
                className="ml-auto text-[11px] text-muted-foreground hover:text-foreground"
              >
                {allCollapsed
                  ? t("ide_side_panel.subagents.expand_all")
                  : t("ide_side_panel.subagents.collapse_all")}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Main list / empty / unsupported state */}
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 py-2.5 scrollbar-jarvis">
        {!context ? (
          <div className="flex h-full flex-col items-center justify-center px-4 text-center">
            <Network className="mb-2 h-8 w-8 text-muted-foreground/50" aria-hidden />
            <div className="text-sm font-medium text-foreground-strong">
              {t("ide_side_panel.subagents.empty_no_thread_title")}
            </div>
            <p className="mt-1 max-w-xs text-xs leading-relaxed text-muted-foreground">
              {t("ide_side_panel.subagents.empty_no_thread_hint")}
            </p>
          </div>
        ) : unsupported ? (
          <div
            data-testid="subagents-unsupported-banner"
            className="mx-1 mt-2 rounded-xl border border-warning/40 bg-warning/5 p-3.5 text-xs"
          >
            <div className="flex items-center gap-2 font-medium text-foreground-strong">
              <AlertCircle className="h-4 w-4 shrink-0 text-warning" aria-hidden />
              <span>{t("ide_side_panel.subagents.unsupported_title")}</span>
            </div>
            <p className="mt-1.5 leading-relaxed text-muted-foreground">
              {capability?.reason || capability?.limits || t("ide_side_panel.subagents.unsupported_fallback")}
            </p>
          </div>
        ) : entries.length === 0 ? (
          <div className="mx-1 mt-2 space-y-3 rounded-xl border border-border bg-card p-3.5 text-xs">
            <div className="flex items-center gap-2 font-medium text-foreground-strong">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-success" aria-hidden />
              <span>{t("ide_side_panel.subagents.empty_thread_title")}</span>
            </div>
            <p className="leading-relaxed text-muted-foreground">
              {t("ide_side_panel.subagents.empty_thread_hint")}
            </p>
            {capability && capability.workflows.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {capability.workflows.map((wf) => {
                  const key = workflowLabelKey(wf);
                  return (
                    <span
                      key={wf}
                      className="rounded border border-border bg-secondary/60 px-1.5 py-0.5 text-[10.5px] text-foreground-secondary"
                    >
                      {key ? t(key) : wf}
                    </span>
                  );
                })}
              </div>
            )}
            {capability?.limits && (
              <p className="border-t border-border/60 pt-2 text-[11px] leading-relaxed text-muted-foreground">
                {capability.limits}
              </p>
            )}
          </div>
        ) : filtered.length === 0 ? (
          <div className="py-10 text-center text-xs text-muted-foreground">
            {t("ide_side_panel.subagents.no_matches")}
          </div>
        ) : viewMode === "grouped" ? (
          <div className="space-y-2.5">
            {groups.map((section) => (
              <GroupBlock
                key={section.key}
                section={section}
                collapsed={Boolean(collapsedGroups[section.key])}
                showHeader={hasMultipleGroups}
                onToggle={() =>
                  setCollapsedGroups((prev) => ({ ...prev, [section.key]: !prev[section.key] }))
                }
                onSelect={setSelectedId}
                warm={warm}
              />
            ))}
          </div>
        ) : (
          <div className="space-y-0.5">
            {flatRows.slice(0, flatLimit).map((entry) => (
              <SubagentListItem
                key={entry.id}
                entry={entry}
                indented={false}
                onSelect={setSelectedId}
                warm={warm}
              />
            ))}
            {flatRows.length > flatLimit && (
              <button
                type="button"
                onClick={() => setFlatLimit((n) => n + SUBAGENT_PAGE_SIZE)}
                data-testid="subagents-show-more"
                className="w-full rounded-md border border-dashed border-border py-1.5 text-center text-xs text-muted-foreground transition-colors hover:bg-secondary/50 hover:text-foreground"
              >
                {fill(t("ide_side_panel.subagents.show_more"), { count: flatRows.length - flatLimit })}
              </button>
            )}
          </div>
        )}
      </div>

      {/* Transparent CLI limits footer when agents are displayed */}
      {entries.length > 0 && capability?.limits && (
        <div
          data-testid="subagents-limits-footer"
          className="shrink-0 border-t border-border/70 bg-secondary/20 px-3 py-1.5 text-[11px] leading-snug text-muted-foreground"
        >
          {capability.limits}
        </div>
      )}
    </div>
  );
}
