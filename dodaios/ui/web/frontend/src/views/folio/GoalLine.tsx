/**
 * The line of a project's goals, as rows: no chart, no lane. A goal is a row
 * (its state as the icon, its name, what it expected and what it reached),
 * the newest first by the time its row shows: when it was judged, or when it
 * opened while it is open. Its detail opens over the list and holds the rest of the
 * line as rows too: the runs or proposals its window counted, the goals it
 * came from, the goals that came from it, and the lessons of its time.
 *
 * A row here looks like every row of the Folio page: an icon that carries the
 * state, a title on one line, one quiet line of facts that ends with the time.
 * Nothing stands at its right. Every number is a count, "x of n".
 */
import { useState, type ReactNode } from "react";
import {
  BookOpen,
  CircleCheck,
  CircleX,
  GitMerge,
  GitPullRequestClosed,
  Lightbulb,
  LightbulbOff,
  Target,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioLineGoal, FolioLineItem, FolioLineLesson } from "@/lib/folioCalibration";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { CONTAINER, ROW_BUTTON, ROW_SHAPE, RowBody, SECTION_HEAD, type RowLook } from "./Inbox";
import { Block, DetailHead, PANE, TextLink, joinFacts, tone } from "./parts";
import { capital, inkDay, word, type Translate } from "./words";

/** The key a goal of the line opens under, over the list. */
export const lineKey = (id: string) => `line:goal:${id}`;

/** A count or a sum of counts: whole numbers plain, a half with one decimal. */
export function plain(value: number, locale: string): string {
  return Number.isInteger(value) ? String(value) : value.toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** A count of goals: "1 goal", "5 goals". */
export function goalCount(t: Translate, goals: number): string {
  return goals === 1 ? t("folio.calibration.goal_one") : fill(t("folio.calibration.goals"), { goals });
}

/** Goals the newest first by the time their rows show, so a row's time agrees with its place. */
export function newestFirst(goals: FolioLineGoal[]): FolioLineGoal[] {
  return [...goals].sort((a, b) => b.at_ms - a.at_ms);
}

/** "updated 3 hours ago": the time a row's line ends with; "" without one. */
export function rowTime(t: Translate, ms: number, locale: string, key: "created" | "updated" = "updated"): string {
  return ms > 0 ? fill(t(`folio.row.${key}`), { when: relativeTime(ms, locale) }) : "";
}

// ------------------------------------------------------------------ a row

export interface LineRowLook extends RowLook {
  key: string;
  /** What a click opens; a row without it only says what it holds. */
  onOpen?: () => void;
}

/** One row: a button when it opens something, plain text when it does not. */
export function LineRow({ look, testid }: { look: LineRowLook; testid: string }) {
  return (
    <li>
      {look.onOpen ? (
        <button type="button" data-testid={testid} data-key={look.key} onClick={look.onOpen} className={ROW_BUTTON}>
          <RowBody look={look} />
        </button>
      ) : (
        <div data-testid={testid} data-key={look.key} className={ROW_SHAPE}>
          <RowBody look={look} />
        </div>
      )}
    </li>
  );
}

/**
 * A section of rows: a quiet label on the left, "View all" on the right once
 * there are more than six, and one bordered container with hairlines.
 */
export function RowSection({
  id,
  label,
  rows,
  testid,
  rowTestid,
  focusKey,
}: {
  id: string;
  label: string;
  rows: LineRowLook[];
  testid: string;
  rowTestid: string;
  /** A row the person came back from stands in view, whatever its place. */
  focusKey?: string | null;
}) {
  const t = useT();
  const [whole, setWhole] = useState(false);
  if (rows.length === 0) return null;
  const open = whole || rows.slice(SECTION_HEAD).some((row) => row.key === focusKey);
  const shown = open ? rows : rows.slice(0, SECTION_HEAD);
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2.5" data-testid={testid}>
      <div className="flex items-baseline justify-between gap-3 px-1">
        <h3 id={id} className="text-body font-medium text-muted-foreground">
          {label}
        </h3>
        {rows.length > SECTION_HEAD && (
          <TextLink aria-expanded={open} onClick={() => setWhole(!open)} data-testid="folio-view-all" data-group={testid}>
            {t(open ? "folio.inbox.view_fewer" : "folio.inbox.view_all")}
          </TextLink>
        )}
      </div>
      <ul className={cn(CONTAINER, "divide-y divide-border")}>
        {shown.map((row) => (
          <LineRow key={row.key} look={row} testid={rowTestid} />
        ))}
      </ul>
    </section>
  );
}

// ------------------------------------------------------------------ a goal on the line

/** A goal's state as its icon: open a target, met a tick, every other end a cross. */
export function lineGoalIcon(goal: Pick<FolioLineGoal, "state">): ReactNode {
  if (goal.state === "open") return tone(<Target aria-hidden="true" />, "text-accent");
  if (goal.state === "met") return tone(<CircleCheck aria-hidden="true" />, "text-success");
  if (goal.state === "given_up" || goal.state === "superseded") return tone(<CircleX aria-hidden="true" />, "text-muted-foreground");
  return tone(<CircleX aria-hidden="true" />, "text-destructive");
}

/** A goal's name: "Reach level 2", "Propose better work", ... */
export function lineGoalName(t: Translate, goal: FolioLineGoal): string {
  const level = Number(goal.subject) || 1;
  const key = `folio.goals.${goal.kind}.name`;
  const said = t(key);
  // A kind of goal this build has no words for reads as a goal, never as a key.
  return said === key ? t("folio.goals.title") : fill(said, { level, next: level + 1, source: goal.subject });
}

/** "Expected 3 of 5", "Expected a median of 2", or that it had too few to say. */
function expectedFact(t: Translate, goal: FolioLineGoal, locale: string): string {
  if (goal.predicted === null) return t("folio.calibration.line.no_prediction");
  const expected = plain(goal.predicted, locale);
  if (goal.metric === "median_nudges") return fill(t("folio.calibration.line.expected_median"), { expected });
  return fill(t("folio.calibration.expected"), { expected, span: goal.span });
}

/** "reached 2 of 5" once it ended, "2 of 5 so far" while it is open. */
function reachedFact(t: Translate, goal: FolioLineGoal, locale: string): string {
  if (goal.state === "open") return fill(t("folio.calibration.line.so_far"), { counted: goal.counted, span: goal.span });
  const reached = plain(goal.value, locale);
  if (goal.metric === "median_nudges") return fill(t("folio.calibration.line.reached_median"), { reached });
  return fill(t("folio.calibration.reached"), { reached, span: goal.counted || goal.span });
}

/** The row of a goal on the line. */
export function lineGoalRow(t: Translate, goal: FolioLineGoal, locale: string, onOpen: (key: string) => void): LineRowLook {
  const open = goal.state === "open";
  const state = capital(word(t, "goals.state", goal.state), locale);
  return {
    key: lineKey(goal.id),
    icon: lineGoalIcon(goal),
    state,
    title: lineGoalName(t, goal),
    meta: joinFacts([!open && state, expectedFact(t, goal, locale), reachedFact(t, goal, locale)]),
    when: rowTime(t, goal.at_ms, locale, open ? "created" : "updated"),
    onOpen: () => onOpen(lineKey(goal.id)),
  };
}

/** How a run or a proposal of a goal's window ended, as an icon. */
function itemIcon(item: FolioLineItem): ReactNode {
  if (item.type === "proposal") {
    if (item.outcome === "declined" || item.outcome === "discarded") return tone(<LightbulbOff aria-hidden="true" />, "text-muted-foreground");
    return tone(<Lightbulb aria-hidden="true" />, "text-warning");
  }
  if (item.outcome === "clean") return tone(<GitMerge aria-hidden="true" />, "text-[hsl(var(--gh-merged))]");
  if (item.outcome === "corrected") return tone(<GitMerge aria-hidden="true" />, "text-muted-foreground");
  if (item.outcome === "failed") return tone(<GitPullRequestClosed aria-hidden="true" />, "text-destructive");
  return tone(<GitPullRequestClosed aria-hidden="true" />, "text-muted-foreground");
}

/** A run's outcome in the record's words, a proposal's state in the history's. */
function itemOutcome(t: Translate, item: FolioLineItem): string {
  if (item.type === "run") {
    const key = `folio.record.mark.${item.outcome}`;
    const said = t(key);
    return said === key ? word(t, "outcome", item.outcome) : said;
  }
  return word(t, "outcome", item.outcome);
}

export interface LineLinks {
  /** The goals of the line, by id, so a link can name the goal it opens. */
  goals: ReadonlyMap<string, FolioLineGoal>;
  /** Open a row of the page by its key (a goal of the line, a lesson). */
  onOpenKey: (key: string) => void;
  /** Whether the page holds a run's history entry or pull request, and opening it. */
  canOpenRun: (id: string) => boolean;
  onOpenRun: (id: string) => void;
  /** The lessons the list holds a row of, by id, with their text. */
  lessons: ReadonlyMap<string, string>;
}

function lessonRow(t: Translate, lesson: FolioLineLesson, locale: string, links: LineLinks): LineRowLook {
  const key = `lesson:${lesson.id}`;
  return {
    key,
    icon: tone(<BookOpen aria-hidden="true" />, "text-muted-foreground"),
    state: t("folio.row.state.lesson"),
    title: lesson.text,
    meta: "",
    when: rowTime(t, lesson.ts_ms, locale, "created"),
    onOpen: links.lessons.has(lesson.id) ? () => links.onOpenKey(key) : undefined,
  };
}

/** The ends of a goal measured to the end; every other end was not (calibration.py, SCORED). */
const MEASURED = ["met", "met_at_a_cost", "missed"];

/** Whether a judged goal's prediction was right, or why it does not count. */
export function countedFact(t: Translate, goal: FolioLineGoal): string {
  if (goal.scored && goal.right !== null) return t(goal.right ? "folio.calibration.line.right" : "folio.calibration.line.off");
  if (goal.cause === "surroundings") return t("folio.calibration.line.surroundings");
  if (!MEASURED.includes(goal.state)) return t("folio.calibration.line.unscored");
  if (goal.predicted === null) return t("folio.calibration.line.no_prediction_unscored");
  return t("folio.calibration.line.unscored");
}

/** One goal on the line: what it expected and reached, and what it is linked to. */
export function LineGoalDetail({ goal, locale, links }: { goal: FolioLineGoal; locale: string; links: LineLinks }) {
  const t = useT();
  const open = goal.state === "open";
  const state = capital(word(t, "goals.state", goal.state), locale);
  const counted = countedFact(t, goal);
  // The newest first by the time each row shows; a tie keeps the window's order, the last counted first.
  const newestItems = [...goal.window].reverse().sort((a, b) => b.at_ms - a.at_ms);
  const items = newestItems.map(
    (item): LineRowLook => ({
      key: `${item.type}:${item.id}`,
      icon: itemIcon(item),
      state: capital(itemOutcome(t, item), locale),
      title: item.title || item.id,
      meta: capital(itemOutcome(t, item), locale),
      when: rowTime(t, item.at_ms, locale),
      onOpen: item.run && links.canOpenRun(item.run) ? () => links.onOpenRun(item.run) : undefined,
    }),
  );
  const linked = (ids: string[]) =>
    newestFirst(ids.map((id) => links.goals.get(id)).filter((known): known is FolioLineGoal => Boolean(known))).map((known) =>
      lineGoalRow(t, known, locale, links.onOpenKey),
    );
  const parentLessons = goal.parents
    .filter((parent) => parent.kind === "lesson" && links.lessons.has(parent.id))
    .map((parent) => lessonRow(t, { id: parent.id, text: links.lessons.get(parent.id) ?? "", ts_ms: 0 }, locale, links));
  const from = [...linked(goal.parents.filter((parent) => parent.kind === "goal").map((parent) => parent.id)), ...parentLessons];
  return (
    <article className={PANE} data-testid="folio-line-goal" data-goal={goal.id} data-state={goal.state}>
      <DetailHead
        facts={joinFacts([
          t("folio.calibration.line.title"),
          goal.opened_ms > 0 && fill(t("folio.goals.set"), { when: inkDay(goal.opened_ms, locale) }),
          !open && goal.settled_ms > 0 && fill(t("folio.goals.judged"), { when: inkDay(goal.settled_ms, locale) }),
        ])}
        title={lineGoalName(t, goal)}
      >
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-line-goal-state">
          {lineGoalIcon(goal)}
          {joinFacts([state, !open && counted])}
        </p>
      </DetailHead>
      <Block>
        <p className="text-foreground" data-testid="folio-line-goal-bet">
          {joinFacts([capital(expectedFact(t, goal, locale), locale), reachedFact(t, goal, locale)])}
        </p>
      </Block>
      <RowSection
        id={`folio-line-window-${goal.id}`}
        label={t(goal.unit === "proposals" ? "folio.calibration.line.window_proposals" : "folio.calibration.line.window_runs")}
        rows={items}
        testid="folio-line-window"
        rowTestid="folio-line-item"
      />
      <RowSection id={`folio-line-from-${goal.id}`} label={t("folio.calibration.line.from")} rows={from} testid="folio-line-from" rowTestid="folio-line-link" />
      <RowSection
        id={`folio-line-to-${goal.id}`}
        label={t("folio.calibration.line.to")}
        rows={linked(goal.children)}
        testid="folio-line-to"
        rowTestid="folio-line-link"
      />
      <RowSection
        id={`folio-line-lessons-${goal.id}`}
        label={t("folio.calibration.line.lessons")}
        rows={goal.lessons.map((lesson) => lessonRow(t, lesson, locale, links))}
        testid="folio-line-lessons"
        rowTestid="folio-line-lesson"
      />
    </article>
  );
}
