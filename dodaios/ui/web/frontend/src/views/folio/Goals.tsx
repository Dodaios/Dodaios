/**
 * A goal the assistant set itself, read as a bet: why it exists, what it
 * expected, the evidence so far, what it changes now and how it ended.
 *
 * In the list a goal is one row (`goalIcon`, `goalRow`). Its detail is the
 * page's own list pattern, top to bottom: the goal in one countable sentence,
 * why (the trigger and the runs or proposals behind it), the bet (expected
 * against so far here), the evidence (one row per place of its window: a filled
 * one carries its outcome and opens its run, the newest first; an empty one
 * waits, after them; the guardrails under it, each with before and now), and
 * while it is open what it
 * changes; once it ended, the result beside the bet, the cause of a miss ("not
 * examined" when the backend examined none), and what followed. Each part is a quiet label over
 * one bordered container of hairline rows; there is no chart. Every number is
 * a count, "x of n", never a percentage.
 *
 * The person's controls stand under the title, with no dialog: pin, lock, and
 * "not this one", which gives the goal up with their reason. The backend
 * accepts them only from the person at the app's window, like a seal.
 */
import { useState, type FormEvent, type ReactNode } from "react";
import {
  BookOpen,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleX,
  Dices,
  Eye,
  Lock,
  LockOpen,
  Pause,
  Pin,
  PinOff,
  Search,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Target,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { FolioActions } from "@/hooks/useFolio";
import { folioApi, type CellOutcome, type FolioCell, type FolioGoal, type FolioGoalItem, type FolioProposal } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { OutcomeGlyph } from "./CellRecord";
import { CONTAINER, SECTION_HEAD } from "./Inbox";
import { DetailHead, ErrorLine, PANE, TextLink, joinFacts, tone } from "./parts";
import { capital, inkDay, word, type ProjectPage, type Translate } from "./words";

/** The longest reason the person gives for "not this one"; the backend takes no more (`goals.REASON_CHARS`). */
export const REASON_MAX = 300;

/** What each kind of goal is measured with (`goals.py`, `METRICS`). */
const METRIC: Record<string, string> = { level: "clean_runs", source: "bad_proposals", nudges: "median_nudges" };

/** A count or a median: whole numbers plain, a half with one decimal. */
function plain(value: number, locale: string): string {
  return Number.isInteger(value) ? String(value) : value.toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** The level a level goal counts; 1 when the subject says none. */
function levelOf(goal: Pick<FolioGoal, "subject">): number {
  return Number(goal.subject) || 1;
}

/** The values a goal's sentences are filled with. */
function goalValues(t: Translate, goal: FolioGoal, numbers: FolioGoal["progress"], locale: string) {
  const level = levelOf(goal);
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

/** A sentence of `folio.goals.<kind>.<name>`, or "" when this build has no words for it. */
function said(t: Translate, goal: FolioGoal, name: string, values: Record<string, string | number>): string {
  const key = `folio.goals.${goal.kind}.${name}`;
  const text = t(key);
  return text === key ? "" : fill(text, values);
}

/**
 * A goal's state as an icon: open is a target, met a tick, met at a cost a tick
 * in the warning tone, missed a cross; given up and replaced a quiet cross.
 */
export function goalIcon(goal: Pick<FolioGoal, "state">): ReactNode {
  if (goal.state === "open") return tone(<Target aria-hidden="true" />, "text-accent");
  if (goal.state === "met") return tone(<CircleCheck aria-hidden="true" />, "text-success");
  if (goal.state === "met_at_a_cost") return tone(<CircleCheck aria-hidden="true" />, "text-warning");
  if (goal.state === "missed") return tone(<CircleX aria-hidden="true" />, "text-destructive");
  return tone(<CircleX aria-hidden="true" />, "text-muted-foreground");
}

/** A goal's name and its line of progress or result, for its row in the list. */
export function goalRow(t: Translate, goal: FolioGoal, locale: string): { title: string; line: string } {
  const now = goalValues(t, goal, goal.progress, locale);
  const progressKey = goal.kind === "nudges" && goal.progress.counted === 0 ? "progress_none" : "progress";
  return { title: said(t, goal, "name", now) || t("folio.goals.title"), line: said(t, goal, goal.state === "open" ? progressKey : "result", now) };
}

/** "1 of 4 proposals": how much of a goal's window is counted, for its row. */
export function goalCounted(t: Translate, goal: FolioGoal): string {
  return fill(t(`folio.goals.row.${goal.unit === "proposals" ? "proposals" : "runs"}`), { counted: goal.progress.counted, span: goal.span });
}

/** Would a run of this proposal count toward this open goal? The same rule its window counts by (`goals.py`). */
export function countsToward(goal: FolioGoal, proposal: Pick<FolioProposal, "level" | "source">): boolean {
  if (goal.state !== "open") return false;
  if (goal.kind === "level") return proposal.level === levelOf(goal);
  if (goal.kind === "source") return proposal.source === goal.subject;
  return goal.kind === "nudges";
}

/** The cell of a kind of work, as one key: its source, kind and level. */
function cellKey(cell: Pick<FolioCell, "source" | "kind" | "level">): string {
  return `${cell.source}:${cell.kind}:${cell.level}`;
}

/**
 * The one cell an open goal frames: of the cells whose runs it counts (its
 * level, or its source), the one its newest run lies in, counted or behind it;
 * with none of its runs among their last runs, the only such cell, if there is
 * one. So a goal marks at most one cell, and a mark tells cells apart. A goal
 * for fewer follow-up orders counts every run, so it frames no cell in particular.
 */
export function framedCell(goal: FolioGoal, cells: readonly FolioCell[]): FolioCell | undefined {
  if (goal.state !== "open" || goal.kind === "nudges") return undefined;
  const counting = cells.filter((cell) => countsToward(goal, cell));
  // Its runs, the newest first: the window is sent oldest first, what is behind it newest first.
  const runs = [...[...goal.window].reverse(), ...goal.behind].map((item) => item.run).filter(Boolean);
  for (const run of runs) {
    const found = counting.find((cell) => cell.last.some((last) => last.id === run));
    if (found) return found;
  }
  return counting.length === 1 ? counting[0] : undefined;
}

/** The open goal that frames this cell (`framedCell`), if any. */
export function framingGoal(goals: readonly FolioGoal[], cell: FolioCell, cells: readonly FolioCell[]): FolioGoal | undefined {
  return goals.find((goal) => {
    const framed = framedCell(goal, cells);
    return framed !== undefined && cellKey(framed) === cellKey(cell);
  });
}

// ------------------------------------------------------------------ rows

/** One row of the detail: an icon, a title and one quiet line of facts. */
interface Line {
  key: string;
  icon: ReactNode;
  title: string;
  meta?: string;
  /** The list key a click opens; without it the row opens nothing. */
  opens?: string;
  testid: string;
  /** A statement rather than a name: its title and its facts may take more than one line, so no fact is cut off. */
  wrap?: boolean;
  /** A place that still waits, in the quiet tone. */
  quiet?: boolean;
  data?: Record<string, string>;
}

function LineRow({ line, onOpen }: { line: Line; onOpen?: (key: string) => void }) {
  const data = Object.fromEntries(Object.entries(line.data ?? {}).map(([name, value]) => [`data-${name}`, value]));
  const body = (
    <>
      <span className="mt-1 flex shrink-0">{line.icon}</span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span
          className={cn(
            "text-title font-semibold",
            line.wrap ? "break-words" : "truncate",
            line.quiet ? "text-muted-foreground" : "text-foreground-strong",
          )}
          data-testid={`${line.testid}-title`}
        >
          {line.title}
        </span>
        {line.meta && (
          <span className={cn("text-meta text-muted-foreground", line.wrap ? "break-words" : "truncate")} data-testid={`${line.testid}-meta`}>
            {line.meta}
          </span>
        )}
      </span>
    </>
  );
  const shape = "flex w-full items-start gap-3 px-4 py-3 text-left";
  return (
    <li data-testid={line.testid} {...data}>
      {line.opens && onOpen ? (
        <button
          type="button"
          data-opens={line.opens}
          onClick={() => onOpen(line.opens!)}
          className={cn(
            shape,
            "transition-colors hover:bg-secondary focus-visible:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          )}
        >
          {body}
        </button>
      ) : (
        <div className={shape}>{body}</div>
      )}
    </li>
  );
}

/** A quiet label over one bordered container of rows; six rows, then "View all". */
function Section({ id, label, lines, onOpen }: { id: string; label: string; lines: Line[]; onOpen: (key: string) => void }) {
  const t = useT();
  const [whole, setWhole] = useState(false);
  if (lines.length === 0) return null;
  const shown = whole ? lines : lines.slice(0, SECTION_HEAD);
  return (
    <section aria-labelledby={`folio-goal-${id}`} className="flex flex-col gap-2.5" data-testid={`folio-goal-section-${id}`}>
      <div className="flex items-baseline justify-between gap-3 px-1">
        <h3 id={`folio-goal-${id}`} className="text-body font-medium text-muted-foreground">
          {label}
        </h3>
        {lines.length > SECTION_HEAD && (
          <TextLink aria-expanded={whole} onClick={() => setWhole(!whole)} data-testid="folio-goal-view-all">
            {t(whole ? "folio.inbox.view_fewer" : "folio.inbox.view_all")}
          </TextLink>
        )}
      </div>
      <ul className={cn(CONTAINER, "divide-y divide-border")}>
        {shown.map((line) => (
          <LineRow key={line.key} line={line} onOpen={onOpen} />
        ))}
      </ul>
    </section>
  );
}

// ------------------------------------------------------------------ the parts

/** How a run or a proposal a goal names ended, as the small square of a run. */
function itemGlyph(item: FolioGoalItem): ReactNode {
  const asRun: Record<string, CellOutcome> = {
    clean: "clean",
    corrected: "corrected",
    closed: "closed",
    failed: "failed",
    declined: "declined",
    merged: "clean",
    rejected: "closed",
    discarded: "declined",
  };
  const outcome = asRun[item.outcome];
  return outcome ? <OutcomeGlyph outcome={outcome} className="h-4 w-4" /> : tone(<CircleDashed aria-hidden="true" />, "text-muted-foreground");
}

/** How it ended, in words: a run's mark ("Merged unchanged"), a proposal's state ("Discarded"). */
function itemOutcome(t: Translate, item: FolioGoalItem, locale: string): string {
  if (item.kind === "run") {
    const key = `folio.record.mark.${item.outcome}`;
    const found = t(key);
    if (found !== key) return found;
  }
  return capital(word(t, "outcome", item.outcome), locale);
}

/** The list key a run or a proposal a goal names opens, when the page holds it. */
function itemKey(item: FolioGoalItem, openable: (key: string) => boolean): string | undefined {
  const keys = item.run ? [`past:run:${item.run}`] : [`past:proposal:${item.id}`, `proposal:${item.id}`];
  return keys.find(openable);
}

/**
 * A row for a run or a proposal the goal names: its outcome, its work, how it
 * ended and when. `place` is its place in the goal's window, for one it counted.
 */
function itemLine(
  t: Translate,
  item: FolioGoalItem,
  testid: string,
  locale: string,
  openable: (key: string) => boolean,
  untitled: string,
  place?: number,
): Line {
  return {
    key: `${testid}:${item.id}`,
    icon: itemGlyph(item),
    title: item.title || untitled,
    meta: joinFacts([itemOutcome(t, item, locale), item.at_ms > 0 && relativeTime(item.at_ms, locale)]),
    opens: itemKey(item, openable),
    testid,
    data: { item: item.id, outcome: item.outcome, ...(place ? { filled: "true", place: String(place) } : {}) },
  };
}

/** One guardrail as a fact: its metric's count ("4 of 5") or median ("a median of 2 over 5"). */
function railReading(t: Translate, metric: string, numbers: FolioGoal["progress"], locale: string): string {
  const key = metric === "median_nudges" ? "folio.goals.rail.median" : "folio.goals.rail.count";
  return fill(t(key), { value: plain(numbers.value, locale), counted: numbers.counted });
}

/** The person's controls: pin, lock (an open goal only), and "not this one" with a reason, in place. */
function GoalControls({ goal, actions }: { goal: FolioGoal; actions: FolioActions }) {
  const t = useT();
  const [asking, setAsking] = useState(false);
  const [why, setWhy] = useState("");
  const control = `goal:${goal.id}`;
  const busy = actions.busy(control);
  const error = actions.error(control);
  const open = goal.state === "open";

  const mark = (marks: { pinned?: boolean; locked?: boolean }) => void actions.run(control, () => folioApi.markGoal(goal.id, marks));
  const giveUp = async (event: FormEvent) => {
    event.preventDefault();
    const reason = why.split(/\s+/).join(" ").trim();
    if (!reason || busy) return;
    if (await actions.run(control, () => folioApi.giveUpGoal(goal.id, reason))) {
      setAsking(false);
      setWhy("");
    }
  };

  return (
    <div className="flex flex-col gap-2" data-testid="folio-goal-controls">
      {asking ? (
        <form className="flex flex-wrap items-center gap-2" data-testid="folio-goal-not-this-one-form" onSubmit={(event) => void giveUp(event)}>
          <Input
            value={why}
            maxLength={REASON_MAX}
            autoFocus
            aria-label={t("folio.goals.control.reason_label")}
            placeholder={t("folio.goals.control.reason_placeholder")}
            className="min-w-[200px] flex-1"
            data-testid="folio-goal-reason"
            onChange={(event) => setWhy(event.target.value)}
          />
          <Button type="submit" variant="destructive" disabled={busy || !why.trim()} data-testid="folio-goal-give-up">
            {t("folio.goals.control.give_up")}
          </Button>
          <Button type="button" variant="ghost" disabled={busy} onClick={() => setAsking(false)}>
            {t("folio.goals.control.cancel")}
          </Button>
        </form>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            aria-pressed={goal.pinned}
            data-testid="folio-goal-pin"
            onClick={() => mark({ pinned: !goal.pinned })}
          >
            {goal.pinned ? <PinOff aria-hidden="true" /> : <Pin aria-hidden="true" />}
            {t(goal.pinned ? "folio.goals.control.unpin" : "folio.goals.control.pin")}
          </Button>
          {open && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy}
              aria-pressed={goal.locked}
              title={t("folio.goals.control.lock_title")}
              data-testid="folio-goal-lock"
              onClick={() => mark({ locked: !goal.locked })}
            >
              {goal.locked ? <LockOpen aria-hidden="true" /> : <Lock aria-hidden="true" />}
              {t(goal.locked ? "folio.goals.control.unlock" : "folio.goals.control.lock")}
            </Button>
          )}
          {open && (
            <Button type="button" variant="ghost" size="sm" disabled={busy} data-testid="folio-goal-not-this-one" onClick={() => setAsking(true)}>
              {t("folio.goals.control.not_this_one")}
            </Button>
          )}
        </div>
      )}
      {error && <ErrorLine data-testid="folio-goal-control-error">{error}</ErrorLine>}
    </div>
  );
}

// ------------------------------------------------------------------ the detail

/** One goal, as a bet, in rows. */
export function GoalDetail({
  goal,
  page,
  locale,
  actions,
  openable,
  onOpen,
}: {
  goal: FolioGoal;
  /** The project's page: its goals, proposals and lessons, to name and open what the goal points at. */
  page: ProjectPage;
  locale: string;
  actions: FolioActions;
  /** Whether a key of the list (a run, a proposal, a goal, a lesson) can be opened here. */
  openable: (key: string) => boolean;
  onOpen: (key: string) => void;
}) {
  const t = useT();
  const open = goal.state === "open";
  const metric = METRIC[goal.kind] ?? "";
  const now = goalValues(t, goal, goal.progress, locale);
  const start = goalValues(t, goal, goal.baseline, locale);
  const name = goalRow(t, goal, locale).title;
  const unit = goal.unit === "proposals" ? "proposal" : "run";
  const goalName = (other: FolioGoal) => goalRow(t, other, locale).title;
  const when = (ms: number) => (ms > 0 ? relativeTime(ms, locale) : "");
  const goalKey = (other: FolioGoal) => (openable(`goal:${other.id}`) ? `goal:${other.id}` : undefined);

  // ---- the goal, in one countable sentence, and who set it
  const asked = said(t, goal, "text", now);
  const firstLines: Line[] = asked
    ? [
        {
          key: "text",
          icon: tone(<Target aria-hidden="true" />, "text-muted-foreground"),
          title: asked,
          meta: joinFacts([
            t(goal.origin === "person" ? "folio.goals.by.person" : "folio.goals.by.assistant"),
            goal.opened_ms > 0 && fill(t("folio.goals.set_ago"), { when: when(goal.opened_ms) }),
          ]),
          testid: "folio-goal-text",
          wrap: true,
        },
      ]
    : [];

  // ---- why: the trigger, what it was counted from, the runs or proposals behind it, the goal before
  const triggerKey = `folio.goals.trigger.${goal.trigger.kind}`;
  const trigger = goal.trigger.kind && t(triggerKey) !== triggerKey ? t(triggerKey) : "";
  const untitled = t(`folio.goals.slot.${unit}`);
  const parents = goal.parents
    .filter((parent) => parent.kind === "goal")
    .map((parent) => page.goals.find((other) => other.id === parent.id))
    .filter((other): other is FolioGoal => Boolean(other));
  const whyLines: Line[] = [
    // A goal from before goals held their trigger has only its baseline to say why.
    ...(trigger
      ? [
          {
            key: "trigger",
            icon: tone(<Eye aria-hidden="true" />, "text-muted-foreground"),
            title: trigger,
            testid: "folio-goal-trigger",
            wrap: true,
            data: { trigger: goal.trigger.kind },
          },
        ]
      : []),
    {
      key: "baseline",
      icon: tone(<CircleDot aria-hidden="true" />, "text-muted-foreground"),
      title: goal.baseline.counted > 0 ? said(t, goal, "baseline", start) : t("folio.goals.baseline_none"),
      testid: "folio-goal-baseline",
      wrap: true,
    },
    ...goal.behind.map((item) => itemLine(t, item, "folio-goal-behind", locale, openable, untitled)),
    ...parents.map(
      (parent): Line => ({
        key: `parent:${parent.id}`,
        icon: goalIcon(parent),
        title: goalName(parent),
        meta: joinFacts([t("folio.goals.parent"), capital(t(`folio.goals.state.${parent.state}`), locale), when(parent.settled_ms || parent.opened_ms)]),
        opens: goalKey(parent),
        testid: "folio-goal-parent",
      }),
    ),
  ];

  // ---- the bet: expected against so far here
  const { prediction } = goal;
  const reading = (value: number, counted: number) =>
    metric === "median_nudges"
      ? fill(t("folio.goals.bet.median"), { value: plain(value, locale), counted })
      : fill(t("folio.goals.bet.count"), { value: plain(value, locale), counted });
  const betLines: Line[] = prediction
    ? [
        {
          key: "bet",
          icon: tone(<Dices aria-hidden="true" />, "text-muted-foreground"),
          title:
            prediction.too_few || prediction.value === null
              ? t("folio.goals.bet.too_few")
              : fill(t("folio.goals.bet.expected"), { what: reading(prediction.value, prediction.span) }),
          meta:
            prediction.too_few || prediction.value === null
              ? fill(t("folio.goals.bet.needed"), { counted: prediction.so_far.counted, needed: prediction.needed })
              : fill(t("folio.goals.bet.so_far"), { what: reading(prediction.so_far.value, prediction.so_far.counted) }),
          testid: "folio-goal-bet",
          wrap: true,
        },
      ]
    : [];

  // ---- the evidence: one place per run or proposal of the window. The filled
  // places stand newest first; the places that still wait have no time, so they
  // follow, in the order they fill.
  const filled = goal.window.slice(0, goal.span);
  // A backend from before the window was sent: the places it counted, without their names.
  const unnamed = filled.length === 0 ? Math.min(goal.progress.counted, goal.span) : 0;
  const counted = filled.length + unnamed;
  const places = open ? goal.span : counted;
  const slot = (index: number): Line => {
    const item = filled[index];
    if (item) return itemLine(t, item, "folio-goal-slot", locale, openable, untitled, index + 1);
    const done = index < counted;
    return {
      key: `slot:${index}`,
      icon: tone(done ? <CircleCheck aria-hidden="true" /> : <CircleDashed aria-hidden="true" />, "text-muted-foreground"),
      title: fill(t(done ? `folio.goals.slot.counted_${unit}` : `folio.goals.slot.waits_${unit}`), { n: index + 1, total: goal.span }),
      testid: "folio-goal-slot",
      quiet: !done,
      data: { filled: done ? "true" : "false", place: String(index + 1) },
    };
  };
  const evidenceLines: Line[] = [
    ...(open
      ? [
          {
            key: "progress",
            icon: goalIcon(goal),
            title: goalRow(t, goal, locale).line,
            testid: "folio-goal-progress",
            wrap: true,
          },
        ]
      : []),
    ...Array.from({ length: counted }, (_, index) => slot(counted - 1 - index)),
    ...Array.from({ length: Math.max(0, places - counted) }, (_, index) => slot(counted + index)),
  ];
  if (!open && places === 0) {
    evidenceLines.push({
      key: "none",
      icon: tone(<CircleDashed aria-hidden="true" />, "text-muted-foreground"),
      title: t(`folio.goals.slot.none_${unit}`),
      testid: "folio-goal-slot",
      quiet: true,
      data: { filled: "false", place: "0" },
    });
  }

  // ---- the guardrails, each with before and now. The backend judges a guardrail
  // only over a full window: before that it waits (an open goal) or was never
  // judged (a goal that ended first), and neither reads as held.
  const railLines = goal.guardrails.map((rail): Line => {
    const railKey = `folio.goals.rail.${rail.metric}`;
    const judged = !rail.too_few && (rail.fell || rail.reading.counted >= goal.span);
    const verdict = rail.too_few
      ? t("folio.goals.rail.too_few")
      : rail.fell
        ? t("folio.goals.rail.fell")
        : !judged
          ? t(open ? "folio.goals.rail.pending" : "folio.goals.rail.not_judged")
          : t("folio.goals.rail.held");
    return {
      key: `rail:${rail.metric}`,
      icon: rail.fell
        ? tone(<ShieldAlert aria-hidden="true" />, "text-destructive")
        : judged
          ? tone(<ShieldCheck aria-hidden="true" />, "text-success")
          : tone(<Shield aria-hidden="true" />, "text-muted-foreground"),
      // What it measures and how it stands, then the numbers before and now.
      title: fill(t("folio.goals.rail.verdict"), { what: t(railKey) === railKey ? rail.metric : t(railKey), detail: verdict }),
      meta: joinFacts([
        fill(t("folio.goals.rail.before"), { what: railReading(t, rail.metric, rail.baseline, locale) }),
        fill(t("folio.goals.rail.now"), { what: railReading(t, rail.metric, rail.reading, locale) }),
      ]),
      testid: "folio-goal-guardrail",
      wrap: true,
      data: { metric: rail.metric, fell: rail.fell ? "true" : "false", judged: judged ? "true" : "false" },
    };
  });

  // ---- while open: what it changes, and how many waiting proposals count toward it.
  // The proposals themselves stand in "Needs you"; they are not listed a second time here.
  const waiting = page.proposals;
  const counting = waiting.filter((proposal) => countsToward(goal, proposal));
  const effectLines: Line[] = open
    ? [
        {
          key: "effect",
          icon: tone(<Target aria-hidden="true" />, "text-accent"),
          title: fill(t(`folio.goals.effect.${goal.kind}`), { level: levelOf(goal), source: now.source }),
          meta: waiting.length > 0 ? fill(t("folio.goals.effect.waiting"), { n: counting.length, total: waiting.length }) : t("folio.goals.effect.none_waiting"),
          testid: "folio-goal-effect",
          wrap: true,
        },
      ]
    : [];

  // ---- once ended: the result beside the bet, why it ended, the cause of a miss
  const expected =
    prediction && !prediction.too_few && prediction.value !== null
      ? fill(t("folio.goals.bet.expected"), { what: reading(prediction.value, prediction.span) })
      : "";
  // A level goal the project fell below ends replaced, or given up when no goal could take its place.
  const reasonKey =
    goal.reason.code === "level_fell" && goal.state === "given_up" ? "folio.goals.reason.level_fell_given_up" : `folio.goals.reason.${goal.reason.code}`;
  const reasonText =
    goal.reason.code && t(reasonKey) !== reasonKey
      ? fill(t(reasonKey), {
          what: goal.reason.text,
          level: levelOf(goal),
          source: now.source,
        })
      : "";
  // A missed goal whose cause the backend did not examine says so.
  const cause = goal.cause ?? (goal.state === "missed" ? { code: "not_examined", evidence: [], until_ms: 0 } : null);
  const causeKey = cause ? `folio.goals.cause.${cause.code}` : "";
  const resultLines: Line[] = open
    ? []
    : [
        {
          key: "result",
          icon: goalIcon(goal),
          title: goalRow(t, goal, locale).line || capital(t(`folio.goals.state.${goal.state}`), locale),
          meta: joinFacts([
            expected,
            capital(t(`folio.goals.state.${goal.state}`), locale),
            goal.settled_ms > 0 && fill(t("folio.goals.judged_ago"), { when: when(goal.settled_ms) }),
          ]),
          testid: "folio-goal-progress",
          wrap: true,
        },
        ...(reasonText
          ? [
              {
                key: "reason",
                icon: tone(<Search aria-hidden="true" />, "text-muted-foreground"),
                title: reasonText,
                meta: goal.reason.code === "guardrail_fell" ? goal.reason.guardrails.map((rail) => t(`folio.goals.rail.${rail}`)).join(", ") : "",
                testid: "folio-goal-reason",
                wrap: true,
              },
            ]
          : []),
        ...(cause
          ? [
              {
                key: "cause",
                icon: tone(<Search aria-hidden="true" />, cause.code === "not_examined" ? "text-muted-foreground" : "text-warning"),
                title: fill(t("folio.goals.cause.title"), { what: t(causeKey) === causeKey ? cause.code : t(causeKey) }),
                meta: cause.evidence.length > 0 ? fill(t("folio.goals.cause.evidence"), { n: cause.evidence.length }) : "",
                testid: "folio-goal-cause",
                wrap: true,
                data: { cause: cause.code },
              },
              ...cause.evidence.map(
                (entry, index): Line => ({
                  key: `quote:${index}`,
                  icon: tone(<BookOpen aria-hidden="true" />, "text-muted-foreground"),
                  title: entry.quote || entry.run,
                  meta: entry.run ? (page.titles.get([...page.settled, ...page.named].find((run) => run.id === entry.run)?.proposal ?? "") ?? "") : "",
                  opens: entry.run && openable(`past:run:${entry.run}`) ? `past:run:${entry.run}` : undefined,
                  testid: "folio-goal-cause-quote",
                  wrap: true,
                }),
              ),
            ]
          : []),
      ];

  // ---- what followed: the lesson it left, the goal that came after it, a rest
  const children = page.goals.filter((other) => other.parents.some((parent) => parent.kind === "goal" && parent.id === goal.id));
  // A rest that is over is no longer something that followed: it is not said.
  const restsUntil = goal.reason.until_ms || cause?.until_ms || 0;
  const followedLines: Line[] = open
    ? []
    : [
        ...(goal.lesson
          ? [
              {
                key: `lesson:${goal.lesson.id}`,
                icon: tone(<BookOpen aria-hidden="true" />, "text-muted-foreground"),
                title: goal.lesson.text,
                meta: joinFacts([t("folio.goals.followed.lesson"), when(goal.lesson.ts_ms)]),
                opens: openable(`lesson:${goal.lesson.id}`) ? `lesson:${goal.lesson.id}` : undefined,
                testid: "folio-goal-lesson",
              },
            ]
          : []),
        ...children.map(
          (child): Line => ({
            key: `child:${child.id}`,
            icon: goalIcon(child),
            title: goalName(child),
            meta: joinFacts([
              t(goal.reason.code === "level_fell" && goal.reason.by === child.id ? "folio.goals.followed.replaced_by" : "folio.goals.followed.goal"),
              capital(t(`folio.goals.state.${child.state}`), locale),
              when(child.opened_ms),
            ]),
            opens: goalKey(child),
            testid: "folio-goal-followup",
          }),
        ),
        ...(restsUntil > Date.now()
          ? [
              {
                key: "rests",
                icon: tone(<Pause aria-hidden="true" />, "text-muted-foreground"),
                title: fill(t("folio.goals.followed.rests"), { until: inkDay(restsUntil, locale) }),
                testid: "folio-goal-rests",
                wrap: true,
              },
            ]
          : []),
      ];

  return (
    <article className={PANE} data-testid="folio-goal" data-goal={goal.id} data-kind={goal.kind} data-state={goal.state}>
      <DetailHead
        facts={joinFacts([
          t("folio.goals.title"),
          goal.opened_ms > 0 && fill(t("folio.goals.set"), { when: inkDay(goal.opened_ms, locale) }),
          !open && goal.settled_ms > 0 && fill(t("folio.goals.judged"), { when: inkDay(goal.settled_ms, locale) }),
        ])}
        title={name}
      >
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-goal-state">
          {goalIcon(goal)}
          {capital(t(`folio.goals.state.${goal.state}`), locale)}
          {goal.pinned && <span className="sr-only">{t("folio.goals.mark.pinned")}</span>}
        </p>
        <GoalControls goal={goal} actions={actions} />
      </DetailHead>
      <Section id="goal" label={t("folio.goals.section.goal")} lines={firstLines} onOpen={onOpen} />
      <Section id="why" label={t("folio.goals.section.why")} lines={whyLines} onOpen={onOpen} />
      <Section id="bet" label={t("folio.goals.section.bet")} lines={betLines} onOpen={onOpen} />
      <Section id="evidence" label={t("folio.goals.section.evidence")} lines={evidenceLines} onOpen={onOpen} />
      <Section id="guardrails" label={t("folio.goals.section.guardrails")} lines={railLines} onOpen={onOpen} />
      <Section id="effect" label={t("folio.goals.section.effect")} lines={effectLines} onOpen={onOpen} />
      <Section id="result" label={t("folio.goals.section.result")} lines={resultLines} onOpen={onOpen} />
      <Section id="followed" label={t("folio.goals.section.followed")} lines={followedLines} onOpen={onOpen} />
    </article>
  );
}
