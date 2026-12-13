// The work summary: every front the person left open, grouped by front
// state — Needs you, Interrupted, Running, Open, Finished — plus All fronts
// with search (docs/features/work-resume/spec.md). Rows open their own
// place; Interrupted fronts offer Resume; any front offers Concluir/Reabrir;
// Resume-all shows the Included/billed split before it runs.
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, ArrowUpRight, CheckCircle2, CircleDot, ListChecks, Loader2, Play, RotateCcw, Search,
} from "lucide-react";

import { PageHeader } from "@/components/layout/PageHeader";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openWorkFront } from "@/lib/workResumeNav";
import {
  concludeFront, fetchResumeAllPreview, fetchSummaryAgents, fetchWorkResumeSettings, fetchWorkSummary,
  putWorkResumeSettings, reopenFront, resumeAllFronts, resumeFront,
  type FrontState, type SummaryAgent, type WorkFront, type WorkResumeSettings, type WorkSummary,
} from "@/lib/workResumeApi";
import { useEventStore } from "@/store/events";

const STATE_ORDER: FrontState[] = ["needs_you", "interrupted", "running", "open", "finished"];

const STATE_ICON: Record<FrontState, typeof CircleDot> = {
  needs_you: AlertTriangle,
  interrupted: RotateCcw,
  running: Loader2,
  open: CircleDot,
  finished: CheckCircle2,
};

/** Reasons the backend can emit; anything else shows no label, never a raw key. */
const KNOWN_REASONS = new Set([
  "question", "approval", "plan", "credential", "limit", "error", "cancelled",
  "stopped_on_close", "idle_out", "concluded", "done", "failed", "paused",
  "interrupted", "exited", "stopped",
]);

function ageLabel(ms: number, now: number, t: (k: string) => string): string {
  const diff = Math.max(0, now - ms);
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 1) return t("work_resume.age_now");
  if (minutes < 60) return fill(t("work_resume.age_minutes"), { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return fill(t("work_resume.age_hours"), { count: hours });
  const days = Math.floor(hours / 24);
  if (days < 30) return fill(t("work_resume.age_days"), { count: days });
  return fill(t("work_resume.age_months"), { count: Math.floor(days / 30) });
}

function FrontRow({
  front, now, busy, onOpen, onResume, onConclude, onReopen,
}: {
  front: WorkFront;
  now: number;
  busy: boolean;
  onOpen: () => void;
  onResume: () => void;
  onConclude: () => void;
  onReopen: () => void;
}) {
  const t = useT();
  const Icon = STATE_ICON[front.state];
  const stateLabel = t(`work_resume.state_${front.state}`);
  const reasonLabel = front.reason && KNOWN_REASONS.has(front.reason) ? t(`work_resume.reason_${front.reason}`) : "";
  const lineIsReason = front.line.startsWith("reason:");
  const lineText = lineIsReason
    ? t(`work_resume.reason_${front.line.slice("reason:".length)}`)
    : front.line;
  const detail = lineIsReason ? lineText : [reasonLabel, lineText].filter(Boolean).join(" — ");
  return (
    <li
      data-testid="work-front"
      data-state={front.state}
      data-key={front.key}
      className="group flex items-center gap-3 rounded-lg px-3 py-2 transition-colors hover:bg-secondary"
    >
      <button
        type="button"
        onClick={onOpen}
        className="flex min-w-0 flex-1 items-center gap-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Icon
          aria-hidden
          strokeWidth={1.75}
          className={cn(
            "h-4 w-4 shrink-0",
            front.state === "needs_you" && "text-primary",
            front.state === "interrupted" && "text-warning",
            front.state === "running" && "text-accent motion-safe:animate-spin",
            front.state === "finished" && "text-muted-foreground",
            front.state === "open" && "text-muted-foreground",
          )}
        />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="truncate text-sm font-medium text-foreground">{front.title || front.key}</span>
            {front.project && <span className="shrink-0 truncate text-xs text-muted-foreground">{front.project}</span>}
          </span>
          {detail && (
            <span className="block truncate text-xs text-muted-foreground">
              {detail}
            </span>
          )}
        </span>
        <span className="shrink-0 text-xs text-muted-foreground">
          {stateLabel}{reasonLabel ? "" : ""} · {ageLabel(front.last_activity_ms, now, t)}
        </span>
      </button>
      <span className="flex shrink-0 items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
        {front.resumable && front.state === "interrupted" && (
          <button
            type="button"
            onClick={onResume}
            disabled={busy}
            data-testid="work-front-resume"
            className="rounded-md px-2 py-1 text-xs font-medium text-accent hover:bg-accent/10 disabled:opacity-50"
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : t("work_resume.resume")}
          </button>
        )}
        {front.state === "finished" && front.concluded_ms > 0 ? (
          <button
            type="button"
            onClick={onReopen}
            className="rounded-md px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-secondary"
          >
            {t("work_resume.reopen")}
          </button>
        ) : (
          <button
            type="button"
            onClick={onConclude}
            className="rounded-md px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-secondary"
          >
            {t("work_resume.conclude")}
          </button>
        )}
        <button
          type="button"
          onClick={onOpen}
          aria-label={t("work_resume.open")}
          className="rounded-md p-1.5 text-muted-foreground hover:bg-secondary hover:text-foreground"
        >
          <ArrowUpRight className="h-4 w-4" />
        </button>
      </span>
    </li>
  );
}

export function WorkResumeView() {
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const [summary, setSummary] = useState<WorkSummary | null>(null);
  const [error, setError] = useState(false);
  const [query, setQuery] = useState("");
  const [showAll, setShowAll] = useState(false);
  const [busyKey, setBusyKey] = useState("");
  const [confirmAll, setConfirmAll] = useState<null | { included: number; billed: number; unknown: number; scheduled: number; count: number }>(null);
  const [aiLines, setAiLines] = useState(false);
  const [aiSource, setAiSource] = useState<WorkResumeSettings["ai_front_lines"] | null>(null);
  const [aiDisclosure, setAiDisclosure] = useState(false);
  const [aiAgents, setAiAgents] = useState<SummaryAgent[] | null>(null);
  const [aiAgent, setAiAgent] = useState("");
  const [now] = useState(() => Date.now());

  const reload = useCallback((refresh = false) => {
    fetchWorkSummary(refresh)
      .then((data) => {
        setSummary(data);
        setError(false);
      })
      .catch(() => setError(true));
  }, []);

  useEffect(() => {
    reload();
    fetchWorkResumeSettings()
      .then((s) => {
        setAiLines(s.ai_front_lines.enabled);
        setAiSource(s.ai_front_lines);
      })
      .catch(() => undefined);
  }, [reload]);

  useEffect(() => {
    if (!summary?.ai_line_pending) return;
    const timer = window.setInterval(() => reload(true), 2000);
    return () => window.clearInterval(timer);
  }, [summary?.ai_line_pending, reload]);

  const act = useCallback(
    async (key: string, fn: () => Promise<unknown>, okKey: string) => {
      setBusyKey(key);
      try {
        await fn();
        pushToast("success", t(okKey));
        reload();
      } catch (exc) {
        pushToast("error", exc instanceof Error ? exc.message : t("work_resume.action_failed"));
      } finally {
        setBusyKey("");
      }
    },
    [pushToast, reload, t],
  );

  const filteredAll = useMemo(() => {
    const all = summary?.all ?? [];
    const q = query.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
      (f) =>
        f.title.toLowerCase().includes(q) ||
        f.line.toLowerCase().includes(q) ||
        f.project.toLowerCase().includes(q),
    );
  }, [summary, query]);

  const resumeAll = useCallback(async () => {
    setConfirmAll(null);
    setBusyKey("__all__");
    try {
      const result = await resumeAllFronts();
      pushToast(
        result.failed?.length ? "error" : "success",
        fill(t("work_resume.resume_all_done"), { count: result.resumed ?? 0 }),
      );
      reload();
    } catch (exc) {
      pushToast("error", exc instanceof Error ? exc.message : t("work_resume.action_failed"));
    } finally {
      setBusyKey("");
    }
  }, [pushToast, reload, t]);

  const openAiChooser = useCallback(() => {
    setAiDisclosure(true);
    setAiAgents(null);
    fetchSummaryAgents()
      .then(({ agents }) => {
        setAiAgents(agents);
        const current = agents.find((a) => a.id === aiSource?.provider);
        setAiAgent(current?.id ?? agents[0]?.id ?? "");
      })
      .catch(() => setAiAgents([]));
  }, [aiSource?.provider]);

  const toggleAiLines = useCallback(async () => {
    if (!aiLines) {
      openAiChooser();
      return;
    }
    try {
      const s = await putWorkResumeSettings(false);
      setAiLines(s.ai_front_lines.enabled);
      setAiSource(s.ai_front_lines);
    } catch {
      pushToast("error", t("work_resume.action_failed"));
    }
  }, [aiLines, openAiChooser, pushToast, t]);

  const confirmAiLines = useCallback(async () => {
    setAiDisclosure(false);
    try {
      const s = await putWorkResumeSettings(true, aiAgent);
      setAiLines(s.ai_front_lines.enabled);
      setAiSource(s.ai_front_lines);
    } catch (exc) {
      pushToast("error", exc instanceof Error ? exc.message : t("work_resume.action_failed"));
    }
  }, [aiAgent, pushToast, t]);

  const chosenAgent = aiAgents?.find((a) => a.id === aiAgent) ?? null;
  const agentLabel = (id: string) => aiAgents?.find((a) => a.id === id)?.label ?? id;

  const openConfirmAll = useCallback(async () => {
    try {
      const preview = await fetchResumeAllPreview();
      if (preview.count === 0) {
        pushToast("info", t("work_resume.resume_all_none"));
        return;
      }
      setConfirmAll({
        included: preview.included,
        billed: preview.billed,
        unknown: preview.unknown_cost,
        scheduled: preview.scheduled_out,
        count: preview.count,
      });
    } catch {
      pushToast("error", t("work_resume.action_failed"));
    }
  }, [pushToast, t]);

  const interruptedCount = summary?.counts.interrupted ?? 0;

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="work-resume-view">
      <PageHeader
        icon={<ListChecks className="h-5 w-5" />}
        title={t("work_resume.title")}
        description={t("work_resume.description")}
        actions={
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={aiLines}
                onChange={() => void toggleAiLines()}
                data-testid="work-resume-ai-lines"
              />
              {t("work_resume.ai_lines")}
            </label>
            {aiLines && aiSource && (
              <button
                type="button"
                onClick={openAiChooser}
                data-testid="work-resume-ai-agent"
                title={t("work_resume.ai_lines_agent_change")}
                className="rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-secondary"
              >
                {agentLabel(aiSource.provider)}
              </button>
            )}
            <button
              type="button"
              onClick={() => void openConfirmAll()}
              disabled={busyKey === "__all__" || interruptedCount === 0}
              data-testid="work-resume-resume-all"
              className="flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              {busyKey === "__all__" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {t("work_resume.resume_all")}
            </button>
          </div>
        }
      />
      <div className="mx-auto flex w-full max-w-3xl min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 pb-8">
        {error && <p className="text-sm text-muted-foreground">{t("work_resume.load_failed")}</p>}
        {!summary && !error && <Loader2 className="mx-auto mt-8 h-6 w-6 animate-spin text-muted-foreground" />}
        {summary && (
          <>
            {summary.unreadable.length > 0 && (
              <p className="rounded-md border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-warning">
                {fill(t("work_resume.unreadable"), { kinds: summary.unreadable.join(", ") })}
              </p>
            )}
            <div className="relative">
              <Search className="absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t("work_resume.search_placeholder")}
                data-testid="work-resume-search"
                className="w-full rounded-md border border-border bg-secondary py-1.5 pl-8 pr-3 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>
            {STATE_ORDER.map((state) => {
              const fronts = state === "finished" && !showAll
                ? summary.sections.recently_finished
                : summary.sections[state];
              if (fronts.length === 0 && state !== "open") return null;
              return (
                <section key={state} data-testid={`work-resume-section-${state}`}>
                  <h2 className="mb-1 flex items-center gap-2 px-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    {t(`work_resume.section_${state}`)}
                    <span className="rounded-full bg-secondary px-1.5 py-0.5 text-[10px]">{fronts.length}</span>
                  </h2>
                  {fronts.length === 0 ? (
                    <p className="px-3 py-2 text-xs text-muted-foreground">{t("work_resume.section_empty")}</p>
                  ) : (
                    <ul className="flex flex-col gap-0.5">
                      {fronts.map((front) => (
                        <FrontRow
                          key={front.key}
                          front={front}
                          now={now}
                          busy={busyKey === front.key}
                          onOpen={() => openWorkFront(front)}
                          onResume={() => void act(front.key, () => resumeFront(front.key), "work_resume.resumed")}
                          onConclude={() => void act(front.key, () => concludeFront(front.key), "work_resume.concluded")}
                          onReopen={() => void act(front.key, () => reopenFront(front.key), "work_resume.reopened")}
                        />
                      ))}
                    </ul>
                  )}
                </section>
              );
            })}
            <section data-testid="work-resume-section-all">
              <button
                type="button"
                onClick={() => setShowAll((v) => !v)}
                className="mb-1 flex items-center gap-2 px-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground hover:text-foreground"
              >
                {t("work_resume.section_all")}
                <span className="rounded-full bg-secondary px-1.5 py-0.5 text-[10px]">{filteredAll.length}</span>
              </button>
              {showAll && (
                <ul className="flex flex-col gap-0.5">
                  {filteredAll.slice(0, 200).map((front) => (
                    <FrontRow
                      key={front.key}
                      front={front}
                      now={now}
                      busy={busyKey === front.key}
                      onOpen={() => openWorkFront(front)}
                      onResume={() => void act(front.key, () => resumeFront(front.key), "work_resume.resumed")}
                      onConclude={() => void act(front.key, () => concludeFront(front.key), "work_resume.concluded")}
                      onReopen={() => void act(front.key, () => reopenFront(front.key), "work_resume.reopened")}
                    />
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>

      {confirmAll && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" role="dialog" aria-modal="true">
          <div className="w-80 rounded-xl border border-border bg-popover p-4 text-popover-foreground shadow-float">
            <h3 className="text-sm font-semibold">{t("work_resume.resume_all_title")}</h3>
            <p className="mt-2 text-sm text-muted-foreground">
              {fill(t("work_resume.resume_all_body"), { count: confirmAll.count })}
            </p>
            <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
              <li>{fill(t("work_resume.resume_all_included"), { count: confirmAll.included })}</li>
              <li>{fill(t("work_resume.resume_all_billed"), { count: confirmAll.billed })}</li>
              {confirmAll.unknown > 0 && (
                <li>{fill(t("work_resume.resume_all_unknown"), { count: confirmAll.unknown })}</li>
              )}
              {confirmAll.scheduled > 0 && (
                <li>{fill(t("work_resume.resume_all_scheduled"), { count: confirmAll.scheduled })}</li>
              )}
            </ul>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmAll(null)}
                className="rounded-md px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary"
              >
                {t("common.cancel")}
              </button>
              <button
                type="button"
                onClick={() => void resumeAll()}
                data-testid="work-resume-resume-all-confirm"
                className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:opacity-90"
              >
                {t("work_resume.resume_all_confirm")}
              </button>
            </div>
          </div>
        </div>
      )}

      {aiDisclosure && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" role="dialog" aria-modal="true">
          <div className="w-80 rounded-xl border border-border bg-popover p-4 text-popover-foreground shadow-float">
            <h3 className="text-sm font-semibold">{t("work_resume.ai_lines_title")}</h3>
            <p className="mt-2 text-sm text-muted-foreground">{t("work_resume.ai_lines_body")}</p>
            <p className="mt-2 text-xs text-muted-foreground">{t("work_resume.ai_lines_limit")}</p>
            <label className="mt-3 block text-xs font-medium" htmlFor="work-resume-ai-agent-select">
              {t("work_resume.ai_lines_agent")}
            </label>
            {aiAgents === null ? (
              <p className="mt-1 flex items-center gap-1.5 text-xs text-muted-foreground">
                <Loader2 className="h-3 w-3 animate-spin" />
                {t("work_resume.ai_lines_agent_loading")}
              </p>
            ) : aiAgents.length === 0 ? (
              <p className="mt-1 text-xs text-muted-foreground">{t("work_resume.ai_lines_agent_none")}</p>
            ) : (
              <select
                id="work-resume-ai-agent-select"
                value={aiAgent}
                onChange={(e) => setAiAgent(e.target.value)}
                data-testid="work-resume-ai-agent-select"
                className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              >
                {aiAgents.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.label}
                  </option>
                ))}
              </select>
            )}
            <p className="mt-1 text-xs text-muted-foreground">{t("work_resume.ai_lines_agent_hint")}</p>
            {chosenAgent && (
              <p className="mt-2 break-words text-xs text-muted-foreground">
                {fill(t("work_resume.ai_lines_disclosure"), {
                  provider: chosenAgent.label,
                  model: chosenAgent.model,
                  billing: t(`work_resume.ai_lines_billing_${chosenAgent.billing}`),
                })}
              </p>
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setAiDisclosure(false)}
                className="rounded-md px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary"
              >
                {t("common.cancel")}
              </button>
              <button
                type="button"
                onClick={() => void confirmAiLines()}
                disabled={!chosenAgent}
                data-testid="work-resume-ai-lines-confirm"
                className="rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:opacity-90"
              >
                {t("work_resume.ai_lines_enable")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
