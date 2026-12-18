/**
 * Was it worth it? Once a week the assistant asks about one finished piece of
 * work: a goal that reached its target, or a change that was merged.
 *
 * The question is an ordinary row of "Needs you" and opens over the list like
 * every other row: the question as the title, the two answers right under it,
 * and a field for a sentence, which is kept word for word. Nothing is spoken
 * and no notice is sent. Left alone, the question disappears on its own day,
 * and that counts as no answer, not as "no".
 *
 * The answers are counts: "worth it: 2 of 3 answers", beside "met" in a goal's
 * detail and beside the outcomes in a kind of work's detail, with too few
 * answers said as such. The person switches the question off in its detail and
 * on again wherever the answers are counted.
 */
import { useId, useState } from "react";
import { MessageCircleQuestion } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import type { FolioActions } from "@/hooks/useFolio";
import { folioApi } from "@/lib/folioApi";
import type { FolioWorth, FolioWorthCount, FolioWorthQuestion } from "@/lib/folioWorth";
import { relativeTime } from "@/views/selfBuild/shared";
import { Block, DetailHead, ErrorLine, PANE, TextLink, joinFacts, tone } from "./parts";
import { capital, inkDay, word, type Translate } from "./words";

/** The longest sentence the backend keeps (`worth.NOTE_CHARS`): it refuses a longer one rather than cut it. */
export const NOTE_CHARS = 1000;

/** The switch: one key for every place that turns the question off or on. */
const SWITCH_KEY = "worth:asking";

/** The row's icon: a question. */
export function worthIcon() {
  return tone(<MessageCircleQuestion aria-hidden="true" />, "text-accent");
}

/** What the question is about, by name: the change's title, or the goal's name. */
export function worthWhat(t: Translate, question: FolioWorthQuestion): string {
  const { facts } = question;
  if (question.about === "run") return facts.title;
  const key = `folio.goals.${facts.kind}.name`;
  const name = t(key);
  const level = Number(facts.subject) || 1;
  return name === key ? t("folio.goals.title") : fill(name, { level, next: level + 1, target: facts.target, span: facts.span });
}

/** The quiet facts of the question's row: what it is about and how it ended. */
export function worthFacts(t: Translate, question: FolioWorthQuestion, locale: string): string {
  const { facts } = question;
  if (question.about === "run") return joinFacts([word(t, "kind", facts.kind), t("folio.row.state.merged")]);
  return capital(t(`folio.goals.state.${facts.state}`), locale);
}

/** "worth it: 2 of 3 answers", and when there are too few to say anything, that too. */
export function worthCount(t: Translate, counted: FolioWorthCount): string {
  return fill(t(counted.too_few ? "folio.worth.count_few" : "folio.worth.count"), { n: counted.worth, total: counted.answered });
}

/** The question in the reading pane: the two answers and a sentence, then what it is about. */
export function WorthDetail({
  question,
  restDays,
  actions,
  locale,
}: {
  question: FolioWorthQuestion;
  /** How many days a kind of goal rests after two "not worth it" in a row. */
  restDays: number;
  actions: FolioActions;
  locale: string;
}) {
  const t = useT();
  const noteId = useId();
  const [note, setNote] = useState("");
  const answerKey = `worth:${question.id}`;
  const busy = actions.busy(answerKey) || actions.busy(SWITCH_KEY);
  const error = actions.error(answerKey) || actions.error(SWITCH_KEY);
  const answer = (said: "worth" | "not_worth") => void actions.run(answerKey, () => folioApi.answerWorth(question.id, said, note));
  const goal = question.about === "goal";

  return (
    <article className={PANE} data-testid="folio-worth" data-question={question.id} data-about={question.about}>
      <DetailHead
        facts={joinFacts([t("folio.worth.label"), fill(t("folio.worth.asked"), { when: relativeTime(question.asked_ms, locale) })])}
        title={fill(t("folio.worth.title"), { what: worthWhat(t, question) })}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" disabled={busy} data-testid="folio-worth-yes" onClick={() => answer("worth")}>
            {t("folio.worth.worth")}
          </Button>
          <Button type="button" variant="outline" disabled={busy} data-testid="folio-worth-no" onClick={() => answer("not_worth")}>
            {t("folio.worth.not_worth")}
          </Button>
        </div>
        <label htmlFor={noteId} className="mt-1 text-body text-muted-foreground">
          {t("folio.worth.note")}
        </label>
        <textarea
          id={noteId}
          value={note}
          rows={2}
          maxLength={NOTE_CHARS}
          disabled={busy}
          aria-describedby={`${noteId}-hint`}
          data-testid="folio-worth-note"
          onChange={(event) => setNote(event.target.value)}
          className="w-full resize-none rounded-lg border border-border bg-card px-3 py-2 text-reading text-foreground outline-none transition-colors focus:border-border-strong"
        />
        <p id={`${noteId}-hint`} className="text-meta text-muted-foreground">
          {t("folio.worth.note_hint")}
        </p>
        {error && <ErrorLine>{error}</ErrorLine>}
      </DetailHead>

      <Block title={t(goal ? "folio.worth.about_goal" : "folio.worth.about_run")}>
        <p className="text-foreground" data-testid="folio-worth-about">
          {joinFacts([
            worthFacts(t, question, locale),
            question.finished_ms > 0 &&
              fill(t(goal ? "folio.worth.finished_goal" : "folio.worth.finished_run"), { when: inkDay(question.finished_ms, locale) }),
          ])}
        </p>
      </Block>

      <div className="flex flex-col gap-1.5 text-body text-muted-foreground">
        <p>{t("folio.worth.why")}</p>
        {restDays > 0 && <p data-testid="folio-worth-rule">{fill(t("folio.worth.rest_rule"), { days: restDays })}</p>}
        <p data-testid="folio-worth-until">{fill(t("folio.worth.until"), { until: inkDay(question.until_ms, locale) })}</p>
      </div>

      <TextLink
        disabled={busy}
        className="self-start"
        data-testid="folio-worth-stop"
        onClick={() => void actions.run(SWITCH_KEY, () => folioApi.askWorth(false))}
      >
        {t("folio.worth.stop")}
      </TextLink>
    </article>
  );
}

/**
 * What follows from the answers, under a goal's or a kind of work's detail: the
 * rest of a kind of goal while it rests, and, while the person has switched the
 * question off, a way to switch it on again. Nothing otherwise.
 */
export function WorthNote({
  restUntil = 0,
  worth,
  actions,
  locale,
}: {
  /** A kind of goal rests until then; 0 when it does not. */
  restUntil?: number;
  worth: Pick<FolioWorth, "asking">;
  actions: FolioActions;
  locale: string;
}) {
  const t = useT();
  const resting = restUntil > Date.now();
  if (!resting && worth.asking) return null;
  return (
    <div className="flex flex-col gap-1.5 text-body text-muted-foreground" data-testid="folio-worth-note-line">
      {resting && (
        <p role="status" className="border-l-2 border-warning pl-4 text-foreground" data-testid="folio-worth-rest">
          {fill(t("folio.worth.rest"), { until: inkDay(restUntil, locale) })}
        </p>
      )}
      {!worth.asking && (
        <p className="flex flex-wrap items-baseline gap-x-2" data-testid="folio-worth-off">
          {t("folio.worth.off")}
          <TextLink
            disabled={actions.busy(SWITCH_KEY)}
            data-testid="folio-worth-on"
            onClick={() => void actions.run(SWITCH_KEY, () => folioApi.askWorth(true))}
          >
            {t("folio.worth.on")}
          </TextLink>
        </p>
      )}
      {actions.error(SWITCH_KEY) && <ErrorLine>{actions.error(SWITCH_KEY)}</ErrorLine>}
    </div>
  );
}
