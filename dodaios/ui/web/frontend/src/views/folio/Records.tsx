/**
 * What stays after the work, in the reading pane: one settled entry of the
 * history (merged, declined by the agent, rejected, failed, stopped or
 * discarded, with its note so the person sees what was tried), one of the
 * project's reusable checks, and one lesson the assistant wrote down.
 */
import { ArrowUpRight } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioCheck, FolioLesson, FolioProposal, FolioRun } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { Block, CODE_BOX, DetailHead, PANE, TEXT_LINK, joinFacts } from "./parts";
import { RunWho, ThreadLink, openRunPr } from "./Runs";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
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
    <article className={PANE} data-testid="folio-chronicle-entry" data-outcome={outcome} data-run={run?.id}>
      <DetailHead
        facts={inkDay(ts, locale)}
        title={merged || declined ? title : <s className="decoration-muted-foreground">{title}</s>}
      >
        <p className={cn("text-body font-medium", outcomeInk(outcome))}>{word(t, "outcome", outcome)}</p>
        {run && <RunWho run={run} />}
        {(link || run?.thread) && (
          <p className="flex flex-wrap items-center gap-x-5 gap-y-2">
            {link && run && (
              <a
                href={link}
                target="_blank"
                rel="noreferrer"
                className={TEXT_LINK}
                data-testid="folio-open-pr"
                onClick={(event) => {
                  if (hasEmbeddedDesktopBridge()) {
                    event.preventDefault();
                    openRunPr(run);
                  }
                }}
              >
                {t("folio.visual.open_pr")}
                <ArrowUpRight aria-hidden="true" />
              </a>
            )}
            {run && <ThreadLink run={run} />}
          </p>
        )}
      </DetailHead>
      {note && (
        <Block title={declined ? <span data-testid="folio-chronicle-declined">{t("folio.chronicle.declined")}</span> : undefined}>
          <p data-testid="folio-chronicle-note">{note}</p>
        </Block>
      )}
    </article>
  );
}

/** One reusable check: what it runs, when it applies, where it came from, and how often it passed. */
export function CheckDetail({ check }: { check: FolioCheck }) {
  const t = useT();
  const archived = check.state === "archived";
  // A check no merge kept yet judges nothing: it applies nowhere and has no tally until a
  // merged change passed it.
  const waiting = check.state === "candidate";
  return (
    <article className={PANE} data-testid="folio-check" data-check={check.id} data-state={check.state}>
      <DetailHead
        facts={joinFacts([t("folio.row.state.check"), archived && t("folio.checks.archived"), waiting && t("folio.checks.candidate")])}
        title={check.title}
      >
        {!waiting && (
          <p className="text-body text-foreground" data-testid="folio-check-tally">
            {fill(t("folio.checks.tally"), { passes: check.passes, fails: check.fails })}
          </p>
        )}
      </DetailHead>
      {check.command && <pre className={cn(CODE_BOX, "overflow-x-auto")}>{check.command}</pre>}
      {((check.trigger && !waiting) || check.origin) && (
        <p className="text-body text-muted-foreground" data-testid="folio-check-facts">
          {joinFacts([
            check.trigger && !waiting && fill(t("folio.checks.when"), { trigger: check.trigger }),
            check.origin && fill(t("folio.checks.origin"), { origin: check.origin }),
          ])}
        </p>
      )}
    </article>
  );
}

/** One lesson, whole: the row cuts it to one line. */
export function LessonDetail({ lesson, locale }: { lesson: FolioLesson; locale: string }) {
  const t = useT();
  return (
    <article className={PANE} data-testid="folio-lesson" data-lesson={lesson.id}>
      <DetailHead facts={joinFacts([t("folio.row.state.lesson"), inkDay(lesson.ts_ms, locale)])} title={lesson.text} />
    </article>
  );
}
