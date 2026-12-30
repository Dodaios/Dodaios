/**
 * Full GitHub-inspired Pull Request review UI for local projects (projects
 * without a GitHub remote).
 *
 * Mirrors the structure people expect from a pull request web view:
 * - Header with status pill, branch summary, aggregate diff stats and review actions
 * - Tabs: Conversation (description, checks, timeline, merge box + metadata sidebar),
 *   Commits (branch commit history), and Files changed (filterable file list,
 *   Viewed checkboxes, Unified & Split side-by-side diffs).
 */
import { useMemo, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Columns2,
  FileDiff,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  MessageSquare,
  Rows2,
  Search,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { useFolioDiff, type FolioActions } from "@/hooks/useFolio";
import type { FolioDiffCommit, FolioDiffFile, FolioProposal, FolioRun } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { parsePatch, splitHunkLines, type PatchFile, type PatchLine } from "./parsePatch";
import { CODE_BOX, ErrorLine, TextLink } from "./parts";
import { ReviewActionButtons, ReviewActionPanels, neverMerged, useReviewDecision } from "./ReviewActions";
import { Journal, ThreadLink } from "./Runs";
import { AgentBadge } from "./visual";
import { word } from "./words";

type PrTab = "conversation" | "commits" | "files";
type DiffMode = "unified" | "split";

const ADD_INK = "text-[hsl(var(--diff-add))]";
const DEL_INK = "text-[hsl(var(--diff-del))]";
const UNIFIED_LINE = "grid grid-cols-[3rem_3rem_1.25rem_minmax(0,1fr)] leading-5";
const SPLIT_CELL = "grid grid-cols-[2.75rem_1.15rem_minmax(0,1fr)] leading-5 min-w-0";
const NUMBER = "select-none pr-2 text-right text-xs leading-5 tabular-nums text-foreground-faint";
const LINE_TONE: Record<PatchLine["kind"], string> = {
  add: "bg-[hsl(var(--diff-add-bg)/0.18)] text-[hsl(var(--diff-add))]",
  del: "bg-[hsl(var(--diff-del-bg)/0.2)] text-[hsl(var(--diff-del))]",
  ctx: "text-foreground-secondary",
};

const STATUS_BADGE: Record<string, { label: string; className: string }> = {
  added: { label: "A", className: "bg-[hsl(var(--diff-add-bg)/0.25)] text-[hsl(var(--diff-add))]" },
  modified: { label: "M", className: "bg-warning/15 text-warning" },
  deleted: { label: "D", className: "bg-[hsl(var(--diff-del-bg)/0.25)] text-[hsl(var(--diff-del))]" },
  renamed: { label: "R", className: "bg-accent/15 text-accent" },
};

/** Lines of one file rendered before showing the expand button. */
const LINES_AT_ONCE = 400;

function StatusGlyph({ status }: { status: string }) {
  const info = STATUS_BADGE[status] ?? { label: "M", className: "bg-secondary text-muted-foreground" };
  return (
    <span
      className={cn(
        "inline-flex h-4 w-4 shrink-0 items-center justify-center rounded font-mono text-[10px] font-semibold",
        info.className,
      )}
    >
      {info.label}
    </span>
  );
}

function FileDiffBody({ file, mode }: { file: PatchFile; mode: DiffMode }) {
  const t = useT();
  const [all, setAll] = useState(false);
  const total = file.hunks.reduce((sum, hunk) => sum + hunk.lines.length, 0);
  let left = all ? Number.POSITIVE_INFINITY : LINES_AT_ONCE;

  if (file.binary) return <p className="px-3 py-2 text-sm text-muted-foreground">{t("folio.diff.binary")}</p>;
  if (total === 0) return <p className="px-3 py-2 text-sm text-muted-foreground">{t("folio.diff.no_lines")}</p>;

  return (
    <div className="overflow-x-auto font-mono text-xs sm:text-sm" data-testid="folio-diff-code" data-diff-mode={mode}>
      {file.hunks.map((hunk, index) => {
        if (left <= 0) return null;
        const lines = hunk.lines.slice(0, left);
        left -= lines.length;
        const splitRows = mode === "split" ? splitHunkLines(lines) : [];
        return (
          <div key={`${hunk.header}-${index}`}>
            <p className="border-y border-border/60 bg-secondary/70 px-3 py-1 text-xs text-muted-foreground">{hunk.header}</p>
            {mode === "unified"
              ? lines.map((line, row) => (
                  <div key={row} className={cn(UNIFIED_LINE, LINE_TONE[line.kind])} data-kind={line.kind}>
                    <span className={NUMBER} data-cell="no">
                      {line.oldNo ?? ""}
                    </span>
                    <span className={NUMBER} data-cell="no">
                      {line.newNo ?? ""}
                    </span>
                    <span className="select-none text-center" aria-hidden="true">
                      {line.kind === "add" ? "+" : line.kind === "del" ? "−" : ""}
                    </span>
                    <span className="min-w-0 whitespace-pre-wrap break-words pr-3">{line.text || " "}</span>
                  </div>
                ))
              : splitRows.map((pair, row) => (
                  <div key={row} className="grid grid-cols-2 divide-x divide-border/60" data-testid="folio-split-row">
                    <div
                      className={cn(
                        SPLIT_CELL,
                        pair.left ? LINE_TONE[pair.left.kind] : "bg-secondary/30 text-muted-foreground",
                      )}
                      data-kind={pair.left?.kind ?? "empty"}
                    >
                      <span className={NUMBER} data-cell="no">
                        {pair.left?.oldNo ?? ""}
                      </span>
                      <span className="select-none text-center" aria-hidden="true">
                        {pair.left?.kind === "del" ? "−" : ""}
                      </span>
                      <span className="min-w-0 whitespace-pre-wrap break-words pr-2">{pair.left ? pair.left.text || " " : " "}</span>
                    </div>
                    <div
                      className={cn(
                        SPLIT_CELL,
                        pair.right ? LINE_TONE[pair.right.kind] : "bg-secondary/30 text-muted-foreground",
                      )}
                      data-kind={pair.right?.kind ?? "empty"}
                    >
                      <span className={NUMBER} data-cell="no">
                        {pair.right?.newNo ?? ""}
                      </span>
                      <span className="select-none text-center" aria-hidden="true">
                        {pair.right?.kind === "add" ? "+" : ""}
                      </span>
                      <span className="min-w-0 whitespace-pre-wrap break-words pr-2">{pair.right ? pair.right.text || " " : " "}</span>
                    </div>
                  </div>
                ))}
          </div>
        );
      })}
      {!all && total > LINES_AT_ONCE && (
        <TextLink onClick={() => setAll(true)} className="m-3 font-sans">
          {fill(t("folio.diff.more"), { n: total - LINES_AT_ONCE })}
        </TextLink>
      )}
    </div>
  );
}

function CommitsPanel({ commits, loading, error, onRetry, locale }: {
  commits: FolioDiffCommit[];
  loading: boolean;
  error: string;
  onRetry: () => void;
  locale: string;
}) {
  const t = useT();
  if (loading) {
    return (
      <p role="status" className="text-sm text-muted-foreground" data-testid="folio-diff-loading">
        {t("folio.diff.loading")}
      </p>
    );
  }
  if (error) {
    return (
      <ErrorLine data-testid="folio-diff-error">
        {fill(t("folio.diff.error"), { detail: error })}{" "}
        <TextLink onClick={onRetry}>{t("folio.error.retry")}</TextLink>
      </ErrorLine>
    );
  }
  if (commits.length === 0) {
    return (
      <div className="rounded-lg border border-border bg-card p-6 text-body text-muted-foreground" data-testid="folio-local-pr-commits">
        {t("folio.local_pr.commits_empty")}
      </div>
    );
  }
  return (
    <div className="overflow-hidden rounded-lg border border-border bg-card" data-testid="folio-local-pr-commits">
      <ul className="divide-y divide-border">
        {commits.map((commit) => (
          <li key={commit.sha || commit.subject} className="flex flex-wrap items-center gap-3 px-4 py-3">
            <GitCommitHorizontal aria-hidden="true" className="h-4 w-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-body font-medium text-foreground">{commit.subject}</p>
              <p className="text-meta text-muted-foreground">
                {commit.author}
                {commit.ts_ms > 0 ? ` · ${relativeTime(commit.ts_ms, locale)}` : ""}
              </p>
            </div>
            <span className="rounded border border-border bg-secondary px-2 py-0.5 font-mono text-xs text-foreground-secondary">
              {commit.short_sha}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function LocalPrView({
  run,
  title,
  proposal,
  actions,
  locale,
}: {
  run: FolioRun;
  title: string;
  proposal?: FolioProposal;
  actions: FolioActions;
  locale: string;
}) {
  const t = useT();
  const [tab, setTab] = useState<PrTab>("conversation");
  const [diffMode, setDiffMode] = useState<DiffMode>("unified");
  const [filter, setFilter] = useState("");
  const [viewed, setViewed] = useState<Record<string, boolean>>({});
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [promptOpen, setPromptOpen] = useState(false);
  const fileRefs = useRef<Record<string, HTMLElement | null>>({});

  const diff = useFolioDiff(run.id, run.head, true);
  const parsed = useMemo(() => parsePatch(diff.data?.patch ?? ""), [diff.data?.patch]);

  const files: FolioDiffFile[] = useMemo(() => {
    const rawFiles = diff.data?.files ?? [];
    const listed = new Set(rawFiles.map((file) => file.path));
    return [
      ...rawFiles,
      ...parsed
        .filter((file) => file.path && !listed.has(file.path))
        .map((file) => ({ path: file.path, status: "", additions: 0, deletions: 0 })),
    ];
  }, [diff.data?.files, parsed]);

  const parsedByPath = useMemo(() => new Map(parsed.map((f) => [f.path, f])), [parsed]);
  const commits = diff.data?.commits ?? [];
  const totalAdd = files.reduce((sum, f) => sum + f.additions, 0);
  const totalDel = files.reduce((sum, f) => sum + f.deletions, 0);
  const viewedCount = files.filter((f) => viewed[f.path]).length;

  const filteredFiles = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return files;
    return files.filter((f) => f.path.toLowerCase().includes(q));
  }, [files, filter]);

  const decision = useReviewDecision(run, actions);
  const merges = !neverMerged(proposal);
  const objects = run.critic.verdict === "object";

  const toggleViewed = (path: string) => {
    setViewed((prev) => {
      const next = !prev[path];
      setCollapsed((c) => ({ ...c, [path]: next }));
      return { ...prev, [path]: next };
    });
  };

  const focusFile = (path: string) => {
    setCollapsed((prev) => ({ ...prev, [path]: false }));
    fileRefs.current[path]?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  };

  const setAllCollapsed = (next: boolean) => {
    const map: Record<string, boolean> = {};
    for (const f of files) map[f.path] = next;
    setCollapsed(map);
  };

  const anyExpanded = files.some((f) => !collapsed[f.path]);

  return (
    <article
      className="mx-auto flex w-full max-w-[1180px] flex-col gap-5 px-6 pb-16 pt-4"
      data-testid="folio-run-review"
      data-run={run.id}
      data-host={run.host}
    >
      {/* PR Header */}
      <header className="flex flex-col gap-3 border-b border-border pb-4" data-testid="folio-local-pr">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-2">
            <h2 className="text-page font-semibold tracking-tight text-foreground-strong">{title || run.branch}</h2>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-body text-muted-foreground">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-success/15 px-2.5 py-0.5 text-xs font-medium text-success">
                <GitPullRequest aria-hidden="true" className="h-3.5 w-3.5" />
                {t("folio.visual.pr.open")}
              </span>
              <AgentBadge run={run} />
              <span data-testid="folio-local-note" className="inline-flex flex-wrap items-center gap-1.5">
                <span>{t("folio.local.note")}</span>
                <span className="inline-flex items-center gap-1 rounded bg-secondary px-1.5 py-0.5 font-mono text-xs text-foreground-secondary">
                  <GitBranch aria-hidden="true" className="h-3 w-3" />
                  {run.branch}
                </span>
              </span>
              {files.length > 0 && (
                <span className="inline-flex items-center gap-1.5 font-mono text-xs tabular-nums">
                  <span className={ADD_INK}>+{totalAdd}</span>
                  <span className={DEL_INK}>−{totalDel}</span>
                </span>
              )}
            </div>
          </div>

          <ReviewActionButtons decision={decision} local merges={merges} trailing={<ThreadLink run={run} />} />
        </div>

        <ReviewActionPanels decision={decision} local boxed />

        {/* PR Tab Bar */}
        <div role="tablist" aria-label={t("folio.local_pr.tabs_label")} className="-mb-4 mt-1 flex flex-wrap items-center gap-1">
          {(
            [
              { id: "conversation", icon: MessageSquare, label: t("folio.local_pr.tab_conversation"), count: null },
              { id: "commits", icon: GitCommitHorizontal, label: t("folio.local_pr.tab_commits"), count: commits.length },
              { id: "files", icon: FileDiff, label: t("folio.local_pr.tab_files"), count: files.length },
            ] as const
          ).map(({ id, icon: Icon, label, count }) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={`folio-local-pr-tab-${id}`}
                onClick={() => setTab(id)}
                className={cn(
                  "inline-flex items-center gap-2 border-b-2 px-3 py-2 text-body font-medium transition-colors",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active
                    ? "border-accent text-foreground-strong"
                    : "border-transparent text-muted-foreground hover:text-foreground",
                )}
              >
                <Icon aria-hidden="true" className="h-4 w-4" />
                <span>{label}</span>
                {count !== null && (
                  <span className="rounded-full bg-secondary px-1.5 py-0.5 text-xs tabular-nums text-foreground-secondary">
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </header>

      {/* Tab 1: Conversation */}
      {tab === "conversation" && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_260px]">
          <div className="flex min-w-0 flex-col gap-5">
            {/* Description Card */}
            <section className="overflow-hidden rounded-lg border border-border bg-card">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-secondary/40 px-4 py-2.5 text-meta text-muted-foreground">
                <AgentBadge run={run} size="sm" />
                {run.updated_ms > 0 && <span>{relativeTime(run.updated_ms, locale)}</span>}
              </div>
              <div className="flex flex-col gap-4 p-4 text-reading leading-relaxed text-foreground">
                {run.summary ? (
                  <p>{run.summary}</p>
                ) : (
                  <p className="text-muted-foreground">{t("folio.local_pr.no_description")}</p>
                )}
                {proposal?.why && (
                  <div className="border-t border-border/70 pt-3">
                    <h3 className="mb-1 text-meta font-medium text-muted-foreground">{t("folio.proposal.why")}</h3>
                    <p className="text-body text-foreground-secondary">{proposal.why}</p>
                  </div>
                )}
                {proposal?.prompt && (
                  <div className="border-t border-border/70 pt-3">
                    <TextLink aria-expanded={promptOpen} onClick={() => setPromptOpen((open) => !open)}>
                      <ChevronRight aria-hidden="true" className={cn("transition-transform", promptOpen && "rotate-90")} />
                      {t(promptOpen ? "folio.proposal.prompt_hide" : "folio.proposal.prompt_show")}
                    </TextLink>
                    {promptOpen && (
                      <pre className={cn(CODE_BOX, "mt-2 max-h-[360px] overflow-auto whitespace-pre-wrap")}>{proposal.prompt}</pre>
                    )}
                  </div>
                )}
              </div>
            </section>

            {/* Activity / Journal */}
            {run.journal.length > 0 && (
              <section className="flex flex-col gap-2.5">
                <h3 className="text-meta font-medium uppercase tracking-wide text-muted-foreground">{t("folio.journal.title")}</h3>
                <div className="rounded-lg border border-border bg-card p-4">
                  <Journal lines={run.journal} locale={locale} />
                </div>
              </section>
            )}

            {/* Checks & Mergeability Card */}
            <section className="overflow-hidden rounded-lg border border-border bg-card">
              <div className="divide-y divide-border">
                <div className="flex items-start gap-3 px-4 py-3">
                  <Check aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                  <div className="min-w-0 flex-1">
                    <p className="text-body font-medium text-foreground">{t("folio.review.tests")}</p>
                    <p className="text-body text-muted-foreground" data-testid="folio-tests">
                      {run.tests || t("folio.review.tests_none")}
                    </p>
                  </div>
                </div>

                <div
                  className={cn("flex items-start gap-3 px-4 py-3", objects && "bg-warning/5")}
                  data-testid="folio-critic"
                  data-verdict={run.critic.verdict || "none"}
                >
                  {objects ? (
                    <TriangleAlert aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
                  ) : (
                    <ShieldCheck aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                  )}
                  <div className="min-w-0 flex-1">
                    <p className="text-body font-medium text-foreground">{t("folio.critic.title")}</p>
                    <p className="text-body text-muted-foreground">
                      {run.critic.verdict === "pass"
                        ? t("folio.critic.pass")
                        : objects
                          ? t("folio.critic.object")
                          : t("folio.critic.none")}
                    </p>
                    {run.critic.findings.length > 0 && (
                      <ul className="mt-2 flex list-disc flex-col gap-1 pl-5 text-body text-foreground">
                        {run.critic.findings.map((finding, index) => (
                          <li key={`${finding}-${index}`}>{finding}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>

                {merges && (
                  <div className="flex flex-wrap items-center justify-between gap-3 bg-secondary/30 px-4 py-3">
                    <p className="text-body text-foreground-secondary">{t("folio.local_pr.ready_to_merge")}</p>
                    <Button type="button" size="sm" disabled={decision.busy} onClick={decision.approve}>
                      {t("folio.review.approve_local")}
                    </Button>
                  </div>
                )}
              </div>
            </section>
          </div>

          {/* Right Metadata Sidebar */}
          <aside className="flex flex-col gap-4 text-body">
            <div className="flex flex-col gap-1.5 border-b border-border pb-4">
              <h3 className="text-meta font-medium text-muted-foreground">{t("folio.visual.agent")}</h3>
              <AgentBadge run={run} />
            </div>

            <div className="flex flex-col gap-1.5 border-b border-border pb-4">
              <h3 className="text-meta font-medium text-muted-foreground">{t("folio.run.branch")}</h3>
              <span className="break-all font-mono text-xs text-foreground">{run.branch}</span>
              {diff.data?.base && diff.data?.head && (
                <span className="font-mono text-xs text-muted-foreground">
                  {diff.data.base}..{diff.data.head}
                </span>
              )}
            </div>

            <div className="flex flex-col gap-2 border-b border-border pb-4">
              <h3 className="text-meta font-medium text-muted-foreground">{t("folio.local_pr.tab_files")}</h3>
              <div className="flex items-center gap-2 font-mono text-xs tabular-nums">
                <span className="text-foreground">{fill(t("folio.review.changed"), { n: files.length })}</span>
                <span className={ADD_INK}>+{totalAdd}</span>
                <span className={DEL_INK}>−{totalDel}</span>
              </div>
              {files.length > 0 && (
                <TextLink onClick={() => setTab("files")} className="self-start">
                  {t("folio.local_pr.view_files")}
                </TextLink>
              )}
            </div>
          </aside>
        </div>
      )}

      {/* Tab 2: Commits */}
      {tab === "commits" && (
        <CommitsPanel
          commits={commits}
          loading={diff.isPending}
          error={diff.error?.message ?? ""}
          onRetry={() => void diff.refetch()}
          locale={locale}
        />
      )}

      {/* Tab 3: Files changed */}
      {tab === "files" && (
        <div className="flex flex-col gap-4">
          {diff.isPending ? (
            <p role="status" className="text-sm text-muted-foreground" data-testid="folio-diff-loading">
              {t("folio.diff.loading")}
            </p>
          ) : diff.error || !diff.data ? (
            <ErrorLine data-testid="folio-diff-error">
              {fill(t("folio.diff.error"), { detail: diff.error?.message ?? "" })}{" "}
              <TextLink onClick={() => void diff.refetch()}>{t("folio.error.retry")}</TextLink>
            </ErrorLine>
          ) : files.length === 0 ? (
            <p className="text-sm text-muted-foreground" data-testid="folio-diff-empty">
              {t("folio.diff.empty")}
            </p>
          ) : (
            <>
              {/* Files toolbar */}
              <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card px-3 py-2">
                <div className="relative min-w-[180px] flex-1">
                  <Search
                    aria-hidden="true"
                    className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
                  />
                  <input
                    type="search"
                    value={filter}
                    onChange={(event) => setFilter(event.target.value)}
                    placeholder={t("folio.local_pr.filter_files")}
                    aria-label={t("folio.local_pr.filter_files")}
                    data-testid="folio-local-pr-file-filter"
                    className="h-8 w-full rounded-md border border-border bg-background pl-8 pr-2.5 text-sm text-foreground outline-none placeholder:text-muted-foreground focus:border-border-strong"
                  />
                </div>

                <span className="text-xs tabular-nums text-muted-foreground" data-testid="folio-local-pr-viewed-count">
                  {fill(t("folio.local_pr.viewed_progress"), { done: viewedCount, total: files.length })}
                </span>

                <div className="inline-flex rounded-md border border-border bg-secondary/50 p-0.5" role="group" aria-label={t("folio.local_pr.diff_mode")}>
                  <button
                    type="button"
                    aria-pressed={diffMode === "unified"}
                    data-testid="folio-local-pr-diff-unified"
                    onClick={() => setDiffMode("unified")}
                    className={cn(
                      "inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium transition-colors",
                      diffMode === "unified" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <Rows2 aria-hidden="true" className="h-3.5 w-3.5" />
                    {t("folio.local_pr.diff_unified")}
                  </button>
                  <button
                    type="button"
                    aria-pressed={diffMode === "split"}
                    data-testid="folio-local-pr-diff-split"
                    onClick={() => setDiffMode("split")}
                    className={cn(
                      "inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium transition-colors",
                      diffMode === "split" ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <Columns2 aria-hidden="true" className="h-3.5 w-3.5" />
                    {t("folio.local_pr.diff_split")}
                  </button>
                </div>

                <Button type="button" variant="ghost" size="sm" onClick={() => setAllCollapsed(anyExpanded)}>
                  {t(anyExpanded ? "folio.local_pr.collapse_all" : "folio.local_pr.expand_all")}
                </Button>
              </div>

              {/* File tree + diff stream */}
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-[260px_minmax(0,1fr)]" data-testid="folio-diff">
                <aside className="self-start rounded-lg border border-border bg-card p-1.5 lg:sticky lg:top-4 lg:max-h-[70vh] lg:overflow-y-auto">
                  <ul className="flex flex-col gap-0.5" aria-label={t("folio.diff.files")}>
                    {filteredFiles.map((file) => {
                      const isViewed = Boolean(viewed[file.path]);
                      return (
                        <li key={file.path}>
                          <button
                            type="button"
                            data-testid="folio-diff-file"
                            onClick={() => focusFile(file.path)}
                            className={cn(
                              "flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-xs transition-colors hover:bg-secondary",
                              isViewed ? "text-muted-foreground line-through" : "text-foreground-secondary",
                            )}
                          >
                            <StatusGlyph status={file.status} />
                            <span className="min-w-0 flex-1 truncate font-mono" title={file.path}>
                              {file.path}
                            </span>
                            {isViewed ? (
                              <Check aria-hidden="true" className="h-3.5 w-3.5 shrink-0 text-success" />
                            ) : (
                              <span className="shrink-0 font-mono text-[11px] tabular-nums">
                                <span className={ADD_INK}>+{file.additions}</span>{" "}
                                <span className={DEL_INK}>−{file.deletions}</span>
                              </span>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </aside>

                <div className="flex min-w-0 flex-col gap-4">
                  {filteredFiles.map((file) => {
                    const body = parsedByPath.get(file.path);
                    const isCollapsed = Boolean(collapsed[file.path]);
                    const isViewed = Boolean(viewed[file.path]);
                    return (
                      <section
                        key={file.path}
                        ref={(el) => {
                          fileRefs.current[file.path] = el;
                        }}
                        className="overflow-hidden rounded-lg border border-border bg-card"
                      >
                        <div className="flex flex-wrap items-center gap-2 border-b border-border bg-secondary/50 px-3 py-2">
                          <button
                            type="button"
                            aria-expanded={!isCollapsed}
                            onClick={() => setCollapsed((prev) => ({ ...prev, [file.path]: !isCollapsed }))}
                            className="inline-flex min-w-0 flex-1 items-center gap-2 text-left text-xs sm:text-sm"
                          >
                            {isCollapsed ? (
                              <ChevronRight aria-hidden="true" className="h-4 w-4 shrink-0 text-muted-foreground" />
                            ) : (
                              <ChevronDown aria-hidden="true" className="h-4 w-4 shrink-0 text-muted-foreground" />
                            )}
                            <StatusGlyph status={file.status} />
                            <span className="min-w-0 truncate font-mono font-medium text-foreground">{file.path}</span>
                            {file.status && (
                              <span className="hidden text-xs text-muted-foreground sm:inline">
                                {word(t, "diff.status", file.status)}
                              </span>
                            )}
                          </button>

                          <span className="font-mono text-xs tabular-nums">
                            <span className={ADD_INK}>+{file.additions}</span>{" "}
                            <span className={DEL_INK}>−{file.deletions}</span>
                          </span>

                          <label className="inline-flex cursor-pointer select-none items-center gap-1.5 rounded border border-border bg-background px-2 py-0.5 text-xs text-foreground-secondary hover:text-foreground">
                            <input
                              type="checkbox"
                              checked={isViewed}
                              data-testid="folio-local-pr-viewed"
                              onChange={() => toggleViewed(file.path)}
                              className="h-3.5 w-3.5 accent-accent"
                            />
                            {t("folio.local_pr.viewed")}
                          </label>
                        </div>

                        {!isCollapsed &&
                          (body ? (
                            <FileDiffBody file={body} mode={diffMode} />
                          ) : (
                            <p className="px-3 py-2 text-sm text-muted-foreground">{t("folio.diff.no_lines")}</p>
                          ))}
                      </section>
                    );
                  })}

                  {diff.data.truncated && (
                    <p className="rounded-md border border-border bg-card px-3 py-2 text-sm text-muted-foreground" data-testid="folio-diff-truncated">
                      {t("folio.diff.truncated")}
                    </p>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </article>
  );
}
