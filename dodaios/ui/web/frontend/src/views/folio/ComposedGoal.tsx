/**
 * Goals the assistant composed itself from the goal grammar: a sentence
 * `<subject, metric, direction, target, window, guardrails>` over the metrics
 * of the kernel's registry, checked by Python before it counts.
 *
 * An open or ended composed goal reads like any other goal: what it asks for,
 * where it stands, what it started from. One that waits for the person (mode 1)
 * says what it would ask for and offers two things: set it, or not this one.
 * Every number is a count, "x of n"; no percentage is ever shown.
 */
import type { ReactNode } from "react";
import { Target } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import type { FolioActions } from "@/hooks/useFolio";
import { composedSentence, folioApi, type FolioGoal, type FolioSentence, type FolioWaitingGoal } from "@/lib/folioApi";
import { relativeTime } from "@/views/selfBuild/shared";
import { goalIcon } from "./Learning";
import { Block, DetailHead, ErrorLine, PANE, joinFacts, tone } from "./parts";
import { capital, inkDay, word, type Translate } from "./words";

const KEY = "folio.goals.composed";

/** A count or a median: whole numbers plain, a half with one decimal. */
function plain(value: number, locale: string): string {
  return Number.isInteger(value) ? String(value) : value.toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** The registry names every median `median_*` (dodaios/folio/metrics.py); the page says it as a median. */
function isMedian(metric: string): boolean {
  return metric.startsWith("median_");
}

/** What a metric counts, in the page's words; a metric this build has no word for reads as its name. */
export function metricWord(t: Translate, metric: string): string {
  return word(t, "metric", metric);
}

/** What a sentence is about: the project, its work at a level, a kind of work, a source or a folder. */
export function aboutWords(t: Translate, said: Pick<FolioSentence, "subject" | "of">): string {
  switch (said.subject) {
    case "project":
      return said.of ? fill(t(`${KEY}.about.level`), { level: said.of }) : t(`${KEY}.about.project`);
    case "cell": {
      const [source = "", kind = "", level = ""] = said.of.split("/");
      return fill(t(`${KEY}.about.cell`), { kind: word(t, "kind", kind), level, source: word(t, "source", source) });
    }
    case "source":
      return word(t, "source", said.of);
    case "folder":
      return fill(t(`${KEY}.about.folder`), { of: said.of });
    default:
      return said.of;
  }
}

/** A composed goal's name: what it counts, and about what. */
export function composedTitle(t: Translate, said: FolioSentence, locale: string): string {
  return capital(fill(t(`${KEY}.name`), { metric: metricWord(t, said.metric), about: aboutWords(t, said) }), locale);
}

/** What a composed goal asks for, as one sentence with its target and window. */
export function composedText(t: Translate, said: FolioSentence): string {
  const shape = isMedian(said.metric) ? "median" : said.direction;
  return fill(t(`${KEY}.text.${shape}`), { metric: metricWord(t, said.metric), target: said.target, span: said.span });
}

/** The metrics, besides its own, that must not get worse while it counts. */
function guardsLine(t: Translate, metrics: string[], locale: string): string {
  if (metrics.length === 0) return "";
  const named = new Intl.ListFormat(locale, { type: "conjunction" }).format(metrics.map((metric) => metricWord(t, metric)));
  return fill(t(`${KEY}.guards`), { metric: named });
}

/** Where an open composed goal stands, or how it ended; a goal that counted nothing says so. */
export function composedLine(t: Translate, goal: FolioGoal, locale: string): string {
  const { counted } = goal.progress;
  const value = plain(goal.progress.value, locale);
  const metric = metricWord(t, goal.metric);
  const shape = isMedian(goal.metric) ? "median" : "count";
  const open = goal.state === "open";
  if (counted === 0) return t(open ? `${KEY}.progress.none` : `${KEY}.result.none`);
  if (open) return fill(t(`${KEY}.progress.${shape}`), { metric, counted, value, span: goal.span });
  const result = shape === "median" && counted === 1 ? "median_one" : shape;
  return fill(t(`${KEY}.result.${result}`), { metric, counted, value });
}

/** An open or ended composed goal: what it asks for, where it stands or how it ended, what it started from. */
export function ComposedGoalDetail({ goal, locale }: { goal: FolioGoal; locale: string }) {
  const t = useT();
  const said = composedSentence(goal);
  const open = goal.state === "open";
  const shape = isMedian(goal.metric) ? "median" : "count";
  const guards = guardsLine(
    t,
    goal.guardrails.map((rail) => rail.metric),
    locale,
  );
  return (
    <article className={PANE} data-testid="folio-goal" data-goal={goal.id} data-kind={goal.kind} data-state={goal.state}>
      <DetailHead
        facts={joinFacts([
          t("folio.goals.title"),
          t(`${KEY}.mark`),
          goal.opened_ms > 0 && fill(t("folio.goals.set"), { when: inkDay(goal.opened_ms, locale) }),
          !open && goal.settled_ms > 0 && fill(t("folio.goals.judged"), { when: inkDay(goal.settled_ms, locale) }),
        ])}
        title={composedTitle(t, said, locale)}
      >
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-goal-state">
          {goalIcon(goal)}
          {capital(t(`folio.goals.state.${goal.state}`), locale)}
        </p>
      </DetailHead>
      <Block>
        <div className="flex flex-col gap-1.5">
          <p data-testid="folio-goal-text">{composedText(t, said)}</p>
          <p className="text-foreground" data-testid="folio-goal-progress">
            {composedLine(t, goal, locale)}
          </p>
          <p className="text-body text-muted-foreground" data-testid="folio-goal-baseline">
            {goal.baseline.counted > 0
              ? fill(t(`${KEY}.baseline.${shape}`), { counted: goal.baseline.counted, value: plain(goal.baseline.value, locale) })
              : t("folio.goals.baseline_none")}
          </p>
          {guards && (
            <p className="text-body text-muted-foreground" data-testid="folio-goal-guards">
              {guards}
            </p>
          )}
        </div>
      </Block>
    </article>
  );
}

/** A composed goal that waits for the person: a target in the colour of what waits. */
export function waitingIcon(): ReactNode {
  return tone(<Target aria-hidden="true" />, "text-warning");
}

/** One composed goal that waits for the person: what it would ask for, every guardrail it would be set with, and the two answers. */
export function WaitingGoalDetail({ waiting, actions, locale }: { waiting: FolioWaitingGoal; actions: FolioActions; locale: string }) {
  const t = useT();
  const said = waiting.sentence;
  const sealKey = `seal-goal:${waiting.id}`;
  const discardKey = `discard-goal:${waiting.id}`;
  const busy = actions.busy(sealKey) || actions.busy(discardKey);
  // The backend answers a refusal with its reason code; the page says it in words.
  const error = actions.error(sealKey) || actions.error(discardKey);
  const guards = guardsLine(t, said.guardrails, locale);
  return (
    <article className={PANE} data-testid="folio-waiting-goal" data-waiting={waiting.id}>
      <DetailHead
        facts={joinFacts([
          t("folio.goals.title"),
          t(`${KEY}.mark`),
          waiting.at_ms > 0 && fill(t("folio.row.created"), { when: relativeTime(waiting.at_ms, locale) }),
        ])}
        title={composedTitle(t, said, locale)}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            disabled={busy}
            title={t(`${KEY}.seal_title`)}
            data-testid="folio-goal-seal"
            onClick={() => void actions.run(sealKey, () => folioApi.sealGoal(waiting.project, waiting.id))}
          >
            {t(`${KEY}.seal`)}
          </Button>
          <Button
            type="button"
            variant="ghost"
            disabled={busy}
            data-testid="folio-goal-discard"
            onClick={() => void actions.run(discardKey, () => folioApi.discardGoal(waiting.project, waiting.id))}
          >
            {t(`${KEY}.discard`)}
          </Button>
        </div>
        {error && <ErrorLine>{word(t, "goals.refused", error)}</ErrorLine>}
      </DetailHead>
      <Block>
        <div className="flex flex-col gap-1.5">
          <p className="text-foreground" data-testid="folio-goal-text">
            {composedText(t, said)}
          </p>
          {guards && (
            <p className="text-body text-muted-foreground" data-testid="folio-goal-guards">
              {guards}
            </p>
          )}
        </div>
      </Block>
    </article>
  );
}
