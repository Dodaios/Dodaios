/**
 * What the assistant learns from its own work in one project, in the reading
 * pane.
 *
 * The goals it set itself: each one a sentence that can be counted, the numbers
 * it started from, how far it is ("2 of 5 runs so far"), and the result once
 * the runs are in. And where its proposals come from: per source what became
 * of them, and which sources are rested. What it knows about each kind of work
 * is in `CellRecord.tsx`. Every number is a count, "x of n"; no percentage is
 * ever shown, and with too few runs the page says so.
 *
 * Entries are separated by space and a hairline, never boxed.
 */
import { fill, useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import type { FolioGoal, FolioSourceRecord } from "@/lib/folioApi";
import { DetailHead, PANE, joinFacts } from "./parts";
import { inkDay, word, type Translate } from "./words";

/** A list of entries: each one a few lines, a hairline between them. */
const LIST = "flex flex-col divide-y divide-border";
const ENTRY = "flex flex-col gap-1.5 py-4 first:pt-2";

/** A count or a median: whole numbers plain, a half with one decimal. */
function plain(value: number, locale: string): string {
  return Number.isInteger(value) ? String(value) : value.toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** The values a goal's sentences are filled with. */
function goalValues(t: Translate, goal: FolioGoal, numbers: FolioGoal["progress"], locale: string) {
  const level = Number(goal.subject) || 1;
  return {
    level,
    next: level + 1,
    source: goal.kind === "source" ? word(t, "source", goal.subject) : "",
    target: goal.target,
    span: goal.span,
    counted: numbers.counted,
    value: plain(numbers.value, locale),
  };
}

/** The open goals first, then the settled ones, the newest first. */
export function orderedGoals(goals: FolioGoal[]): FolioGoal[] {
  return [...goals].sort(
    (a, b) =>
      Number(a.state !== "open") - Number(b.state !== "open") ||
      (b.settled_ms || b.opened_ms) - (a.settled_ms || a.opened_ms),
  );
}

function GoalEntry({ goal, locale }: { goal: FolioGoal; locale: string }) {
  const t = useT();
  const key = `folio.goals.${goal.kind}`;
  const now = goalValues(t, goal, goal.progress, locale);
  const start = goalValues(t, goal, goal.baseline, locale);
  const open = goal.state === "open";
  // A median over no run at all is not a number: say only how many runs are in.
  const progressKey = goal.kind === "nudges" && goal.progress.counted === 0 ? "progress_none" : "progress";
  return (
    <li className={ENTRY} data-testid="folio-goal" data-goal={goal.id} data-kind={goal.kind} data-state={goal.state}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <h3 className="text-title font-semibold text-foreground-strong">{fill(t(`${key}.name`), now)}</h3>
        <Badge variant={open ? "default" : goal.state === "met" ? "success" : "destructive"} data-testid="folio-goal-state">
          {t(`folio.goals.state.${goal.state}`)}
        </Badge>
      </div>
      <p className="text-reading text-foreground-secondary">{fill(t(`${key}.text`), now)}</p>
      <p className="text-reading text-foreground" data-testid="folio-goal-progress">
        {open ? fill(t(`${key}.${progressKey}`), now) : fill(t(`${key}.result`), now)}
      </p>
      <p className="text-meta text-muted-foreground">
        <span data-testid="folio-goal-baseline">
          {goal.baseline.counted > 0 ? fill(t(`${key}.baseline`), start) : t("folio.goals.baseline_none")}
        </span>
        {goal.opened_ms > 0 && <> · {fill(t("folio.goals.set"), { when: inkDay(goal.opened_ms, locale) })}</>}
        {!open && goal.settled_ms > 0 && <> · {fill(t("folio.goals.judged"), { when: inkDay(goal.settled_ms, locale) })}</>}
      </p>
    </li>
  );
}

export function GoalsDetail({ goals, locale }: { goals: FolioGoal[]; locale: string }) {
  const t = useT();
  const ordered = orderedGoals(goals);
  return (
    <article className={PANE} data-testid="folio-goals">
      <DetailHead title={t("folio.goals.title")}>
        {ordered.length > 0 && <p className="text-reading text-muted-foreground">{t("folio.goals.about")}</p>}
      </DetailHead>
      {ordered.length === 0 ? (
        <p className="text-reading text-muted-foreground" data-testid="folio-goals-empty">
          {t("folio.goals.empty")}
        </p>
      ) : (
        <ul className={LIST}>
          {ordered.map((goal) => (
            <GoalEntry key={goal.id} goal={goal} locale={locale} />
          ))}
        </ul>
      )}
    </article>
  );
}

function SourceEntry({ source, locale }: { source: FolioSourceRecord; locale: string }) {
  const t = useT();
  const { rest } = source;
  return (
    <li className={ENTRY} data-testid="folio-source" data-source={source.source} data-rested={rest ? "true" : "false"}>
      <h4 className="text-body font-semibold text-foreground">{word(t, "source", source.source)}</h4>
      <p className="text-reading text-foreground-secondary" data-testid="folio-source-counts">
        {joinFacts([
          fill(t("folio.record.source.started"), { n: source.started }),
          fill(t("folio.record.source.declined"), { n: source.declined }),
          fill(t("folio.record.source.discarded"), { n: source.discarded }),
          fill(t("folio.record.source.merged"), { n: source.merged }),
        ])}
      </p>
      {rest && (
        <p role="status" className="border-l-2 border-warning pl-4 text-reading text-foreground" data-testid="folio-rest">
          {fill(t("folio.record.rest"), {
            since: inkDay(rest.since_ms, locale),
            until: inkDay(rest.until_ms, locale),
            n: rest.declined + rest.discarded,
            declined: rest.declined,
            discarded: rest.discarded,
          })}
        </p>
      )}
    </li>
  );
}

/** Where the proposals come from: per source what was started, declined, discarded and merged, and whether it rests. */
export function SourcesDetail({ sources, locale }: { sources: FolioSourceRecord[]; locale: string }) {
  const t = useT();
  return (
    <article className={PANE} data-testid="folio-sources">
      <DetailHead title={t("folio.record.sources")} />
      {sources.length === 0 ? (
        <p className="text-reading text-muted-foreground" data-testid="folio-sources-empty">
          {t("folio.record.sources_empty")}
        </p>
      ) : (
        <ul className={LIST}>
          {sources.map((source) => (
            <SourceEntry key={source.source} source={source} locale={locale} />
          ))}
        </ul>
      )}
    </article>
  );
}

/** A goal's name and its line of progress or result, for its row in the list. */
export function goalRow(t: Translate, goal: FolioGoal, locale: string): { title: string; line: string } {
  const key = `folio.goals.${goal.kind}`;
  const now = goalValues(t, goal, goal.progress, locale);
  const progressKey = goal.kind === "nudges" && goal.progress.counted === 0 ? "progress_none" : "progress";
  const said = (name: string) => {
    const text = t(`${key}.${name}`);
    // A kind of goal this build has no words for reads as a goal, never as a key.
    return text === `${key}.${name}` ? "" : fill(text, now);
  };
  return { title: said("name") || t("folio.goals.title"), line: said(goal.state === "open" ? progressKey : "result") };
}
