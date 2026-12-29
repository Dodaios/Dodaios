/**
 * Was it worth it? Once a week the assistant asks about one finished piece of
 * work: a goal that reached its target, or a change that was merged.
 *
 * The question is an ordinary row of "Needs you" and opens over the list like
 * every other row: the question as the title, the two answers right under it,
 * a field for a sentence, which is kept word for word, and one line of facts
 * about the piece of work. No paragraph explains anything. Nothing is spoken
 * and no notice is sent. Left alone, the question disappears on its own day,
 * and that counts as no answer, not as "no".
 *
 * The answers are counts: "worth it: 2 of 3 answers", beside "met" in a goal's
 * detail and beside the outcomes in a kind of work's detail, with too few
 * answers said as such. The person switches the question off in its detail and
 * on again wherever the answers are counted. A refused answer is said in the
 * person's language, by the code the backend gives for it.
 */
import { useId, useState } from "react";
import { MessageCircleQuestion } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import type { FolioActions } from "@/hooks/useFolio";
import { FolioApiError, folioApi } from "@/lib/folioApi";
import type { FolioWorth, FolioWorthCount, FolioWorthQuestion } from "@/lib/folioWorth";
import { relativeTime } from "@/views/selfBuild/shared";
import { Block, DetailHead, ErrorLine, PANE, TextLink, joinFacts, tone } from "./parts";
import { capital, inkDay, word, type Translate } from "./words";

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

/** The facts of the piece of work in the question's detail, each said once: the kind of work and when it was merged, or how the goal ended and when. */
export function worthAbout(t: Translate, question: FolioWorthQuestion, locale: string): string {
  const { facts } = question;
  const run = question.about === "run";
  const when = question.finished_ms > 0 ? inkDay(question.finished_ms, locale) : "";
  if (run) return joinFacts([word(t, "kind", facts.kind), when ? fill(t("folio.worth.finished_run"), { when }) : t("folio.row.state.merged")]);
  return joinFacts([capital(t(`folio.goals.state.${facts.state}`), locale), when && fill(t("folio.worth.finished_goal"), { when })]);
}

/** "worth it: 2 of 3 answers" ("of 1 answer" for one), and when there are too few to say anything, that too. */
export function worthCount(t: Translate, counted: FolioWorthCount): string {
  const key = `folio.worth.${counted.too_few ? "count_few" : "count"}${counted.answered === 1 ? "_one" : ""}`;
  return fill(t(key), { n: counted.worth, total: counted.answered });
}

/** A refused answer in the person's language: the words for the backend's code, or its own sentence when this page has none for the code. */
function refusal(t: Translate, error: unknown, question: FolioWorthQuestion, locale: string): Error {
  const key = error instanceof FolioApiError && error.code ? `folio.worth.refused.${error.code}` : "";
  const said = key ? t(key) : "";
  if (said && said !== key) return new Error(fill(said, { n: question.note_chars.toLocaleString(locale) }));
  return error instanceof Error ? error : new Error(String(error));
}

/** The question in the reading pane: the two answers and a sentence, then what it is about. */
export function WorthDetail({ question, actions, locale }: { question: FolioWorthQuestion; actions: FolioActions; locale: string }) {
  const t = useT();
  const noteId = useId();
  const [note, setNote] = useState("");
  const answerKey = `worth:${question.id}`;
  const busy = actions.busy(answerKey) || actions.busy(SWITCH_KEY);
  const error = actions.error(answerKey) || actions.error(SWITCH_KEY);
  const answer = (said: "worth" | "not_worth") =>
    void actions.run(answerKey, () =>
      folioApi.answerWorth(question.id, said, note).catch((error: unknown) => {
        throw refusal(t, error, question, locale);
      }),
    );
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
          maxLength={question.note_chars || undefined}
          disabled={busy}
          data-testid="folio-worth-note"
          onChange={(event) => setNote(event.target.value)}
          className="w-full resize-none rounded-lg border border-border bg-card px-3 py-2 text-reading text-foreground outline-none transition-colors focus:border-border-strong"
        />
        {error && <ErrorLine>{error}</ErrorLine>}
      </DetailHead>

      <Block title={t(goal ? "folio.worth.about_goal" : "folio.worth.about_run")}>
        <p className="text-foreground" data-testid="folio-worth-about">
          {worthAbout(t, question, locale)}
        </p>
      </Block>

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
