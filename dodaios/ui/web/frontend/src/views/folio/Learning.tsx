/**
 * What the assistant learns from its own work in one project, in the reading
 * pane, one entry at a time.
 *
 * A goal it set itself: a sentence that can be counted, the numbers it started
 * from, how far it is ("2 of 5 runs so far"), and the result once the runs are
 * in. A source of proposals: what became of its proposals, and whether it
 * rests. What it knows about each kind of work is in `CellRecord.tsx`. Every
 * number is a count, "x of n"; no percentage is ever shown, and with too few
 * runs the page says so.
 */
import type { ReactNode } from "react";
import { CircleCheck, CircleDot, CircleX, Pause, Target } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioGoal, FolioSourceRecord } from "@/lib/folioApi";
import { Block, DetailHead, PANE, joinFacts, tone } from "./parts";
import { SOURCE_ICON } from "./visual";
import { capital, inkDay, word, type Translate } from "./words";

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

/** A goal's state as an icon: open is a target, met a tick, every other end a cross. */
export function goalIcon(goal: Pick<FolioGoal, "state">): ReactNode {
  if (goal.state === "open") return tone(<Target aria-hidden="true" />, "text-accent");
  if (goal.state === "met") return tone(<CircleCheck aria-hidden="true" />, "text-success");
  return tone(<CircleX aria-hidden="true" />, "text-destructive");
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

/** "1 of 4 proposals": how much of a goal's window is counted, for its row. */
export function goalCounted(t: Translate, goal: FolioGoal): string {
  return fill(t(`folio.goals.row.${goal.unit === "proposals" ? "proposals" : "runs"}`), { counted: goal.progress.counted, span: goal.span });
}

/**
 * One goal: its state, what it asks for, where it stands or how it ended, and what it started from.
 * `worth`: the person's answers on its kind of goal ("worth it: 2 of 3 answers"), beside its state;
 * `children`: what follows from them (`Worth.tsx`).
 */
export function GoalDetail({ goal, locale, worth = "", children }: { goal: FolioGoal; locale: string; worth?: string; children?: ReactNode }) {
  const t = useT();
  const key = `folio.goals.${goal.kind}`;
  const start = goalValues(t, goal, goal.baseline, locale);
  const open = goal.state === "open";
  const said = goalRow(t, goal, locale);
  const asked = t(`${key}.text`);
  return (
    <article className={PANE} data-testid="folio-goal" data-goal={goal.id} data-kind={goal.kind} data-state={goal.state}>
      <DetailHead
        facts={joinFacts([
          t("folio.goals.title"),
          goal.opened_ms > 0 && fill(t("folio.goals.set"), { when: inkDay(goal.opened_ms, locale) }),
          !open && goal.settled_ms > 0 && fill(t("folio.goals.judged"), { when: inkDay(goal.settled_ms, locale) }),
        ])}
        title={said.title}
      >
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-goal-state">
          {goalIcon(goal)}
          {/* The state and its answers are one text, which wraps as one: never two columns. */}
          <span className="min-w-0">
            {capital(t(`folio.goals.state.${goal.state}`), locale)}
            {worth && (
              <span className="font-normal text-muted-foreground" data-testid="folio-goal-worth">
                {` · ${worth}`}
              </span>
            )}
          </span>
        </p>
      </DetailHead>
      <Block>
        <div className="flex flex-col gap-1.5">
          {asked !== `${key}.text` && <p data-testid="folio-goal-text">{fill(asked, goalValues(t, goal, goal.progress, locale))}</p>}
          {said.line && (
            <p className="text-foreground" data-testid="folio-goal-progress">
              {said.line}
            </p>
          )}
          <p className="text-body text-muted-foreground" data-testid="folio-goal-baseline">
            {goal.baseline.counted > 0 ? fill(t(`${key}.baseline`), start) : t("folio.goals.baseline_none")}
          </p>
        </div>
      </Block>
      {children}
    </article>
  );
}

/** A source's icon: two bars while it rests, else what it is (an issue, the code, an idea, ...). */
export function sourceIcon(source: FolioSourceRecord): ReactNode {
  if (source.rest) return tone(<Pause aria-hidden="true" />, "text-muted-foreground");
  return tone(SOURCE_ICON[source.source] ?? <CircleDot aria-hidden="true" />, "text-muted-foreground");
}

/** "1 of 4 started": how many of a source's proposals became a run. */
export function sourceStarted(t: Translate, source: FolioSourceRecord): string {
  return fill(t("folio.record.source.row"), { n: source.started, total: source.proposed });
}

/** One source of proposals: what became of them, and since when and why it rests. */
export function SourceDetail({ source, locale }: { source: FolioSourceRecord; locale: string }) {
  const t = useT();
  const { rest } = source;
  return (
    <article className={PANE} data-testid="folio-source" data-source={source.source} data-rested={rest ? "true" : "false"}>
      <DetailHead facts={t("folio.record.sources")} title={capital(word(t, "source", source.source), locale)}>
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-source-state">
          {sourceIcon(source)}
          {rest ? t("folio.record.state.resting") : sourceStarted(t, source)}
        </p>
      </DetailHead>
      <Block>
        <div className="flex flex-col gap-3">
          <p className="text-foreground" data-testid="folio-source-counts">
            {joinFacts([
              fill(t("folio.record.source.proposed"), { n: source.proposed }),
              fill(t("folio.record.source.started"), { n: source.started }),
              fill(t("folio.record.source.declined"), { n: source.declined }),
              fill(t("folio.record.source.discarded"), { n: source.discarded }),
              fill(t("folio.record.source.merged"), { n: source.merged }),
            ])}
          </p>
          {rest && (
            <p role="status" className="border-l-2 border-warning pl-4 text-foreground" data-testid="folio-rest">
              {fill(t("folio.record.rest"), {
                since: inkDay(rest.since_ms, locale),
                until: inkDay(rest.until_ms, locale),
                n: rest.declined + rest.discarded,
                declined: rest.declined,
                discarded: rest.discarded,
              })}
            </p>
          )}
        </div>
      </Block>
    </article>
  );
}
