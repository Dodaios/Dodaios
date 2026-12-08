/**
 * What stays after the work, in the reading pane: one settled entry of the
 * history (merged, declined by the agent, rejected, failed, stopped or discarded, with its note so the
 * person sees what was tried), and the project's reusable checks and the
 * lessons the assistant wrote down.
 */
import { ArrowUpRight } from "lucide-react";
import { fill, useT } from "@/i18n";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import type { FolioCheck, FolioLesson, FolioProposal, FolioRun } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { Block, CODE_BOX, DetailHead, PANE, TEXT_LINK, TextLink, joinFacts } from "./parts";
import { RunWho } from "./Runs";
import { inkDay, word } from "./words";

/** The tone of an outcome: merged is the good end, failed the bad one; everything else was a decision. */
function outcomeInk(outcome: string): string {
  if (outcome === "merged") return "text-success";
  if (outcome === "failed") return "text-destructive";
  return "text-muted-foreground";
}

export function PastDetail({
  run,
  proposal,
  titles,
  locale,
}: {
  run?: FolioRun;
  proposal?: FolioProposal;
  titles: ReadonlyMap<string, string>;
  locale: string;
}) {
  const t = useT();
  const outcome = run?.state ?? proposal?.state ?? "";
  const ts = run?.updated_ms ?? proposal?.updated_ms ?? 0;
  const title = run ? titles.get(run.proposal) || run.branch : (proposal?.title ?? "");
  const note = run ? run.note || (run.state === "merged" ? run.summary : "") : (proposal?.note ?? "");
  const link = run?.pr && /^https?:\/\//.test(run.pr.url) ? run.pr.url : "";
  const merged = outcome === "merged";
  // The agent changed nothing and said why: no failure, so nothing is struck through.
  const declined = outcome === "declined";
  return (
    <article className={PANE} data-testid="folio-chronicle-entry" data-outcome={outcome}>
      <DetailHead
        facts={inkDay(ts, locale)}
        title={merged || declined ? title : <s className="decoration-muted-foreground">{title}</s>}
      >
        <p className={cn("text-body font-medium", outcomeInk(outcome))}>{word(t, "outcome", outcome)}</p>
        {run && <RunWho run={run} />}
      </DetailHead>
      {note && (
        <Block title={declined ? <span data-testid="folio-chronicle-declined">{t("folio.chronicle.declined")}</span> : undefined}>
          <p>{note}</p>
        </Block>
      )}
      {(link || run?.thread) && (
        <p className="flex flex-wrap items-center gap-x-5 gap-y-2">
          {link && run?.pr && (
            <a href={link} target="_blank" rel="noreferrer" className={TEXT_LINK}>
              {t("folio.visual.open_pr")}
              <ArrowUpRight aria-hidden="true" />
            </a>
          )}
          {run?.thread && (
            <TextLink onClick={() => openCodingThread(run.thread)}>
              {t("folio.run.thread")}
              <ArrowUpRight aria-hidden="true" />
            </TextLink>
          )}
        </p>
      )}
    </article>
  );
}

export function LearnedDetail({ checks, lessons, locale }: { checks: FolioCheck[]; lessons: FolioLesson[]; locale: string }) {
  const t = useT();
  // The checks in use first; an archived one stays readable under them.
  const ordered = [...checks].sort((a, b) => Number(a.state === "archived") - Number(b.state === "archived"));
  return (
    <article className={PANE} data-testid="folio-checks">
      <DetailHead title={t("folio.checks.title")} />

      <Block title={t("folio.checks.checks")}>
        {ordered.length === 0 ? (
          <p data-testid="folio-checks-empty">{t("folio.checks.empty")}</p>
        ) : (
          <ul className="flex flex-col divide-y divide-border">
            {ordered.map((check) => (
              <li
                key={check.id}
                className={cn("flex flex-col gap-2 py-4 first:pt-1", check.state === "archived" && "opacity-70")}
                data-testid="folio-check"
                data-state={check.state}
              >
                <p className="font-medium text-foreground">
                  {check.title}
                  {check.state === "archived" && <span className="ml-2 text-body font-normal text-muted-foreground">{t("folio.checks.archived")}</span>}
                </p>
                {check.command && <pre className={cn(CODE_BOX, "overflow-x-auto")}>{check.command}</pre>}
                <p className="text-body text-muted-foreground">
                  {joinFacts([
                    check.trigger && fill(t("folio.checks.when"), { trigger: check.trigger }),
                    check.origin && fill(t("folio.checks.origin"), { origin: check.origin }),
                  ])}
                  {(check.trigger || check.origin) && " · "}
                  <span data-testid="folio-check-tally">{fill(t("folio.checks.tally"), { passes: check.passes, fails: check.fails })}</span>
                </p>
              </li>
            ))}
          </ul>
        )}
      </Block>

      <Block title={t("folio.lessons.title")}>
        {lessons.length === 0 ? (
          <p data-testid="folio-lessons-empty">{t("folio.lessons.empty")}</p>
        ) : (
          <ul className="flex flex-col divide-y divide-border">
            {[...lessons]
              .sort((a, b) => b.ts_ms - a.ts_ms)
              .map((lesson) => (
                <li key={lesson.id} className="flex flex-col gap-1 py-4 first:pt-1" data-testid="folio-lesson">
                  <p className="text-foreground">{lesson.text}</p>
                  <p className="text-meta text-muted-foreground">{inkDay(lesson.ts_ms, locale)}</p>
                </li>
              ))}
          </ul>
        )}
      </Block>
    </article>
  );
}
