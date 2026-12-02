/**
 * What stays on the page after the work: the history of settled runs, newest
 * first (a failed or rejected attempt stays visible, struck through, with its
 * note, so the person sees what was tried; a run the coding agent declined is
 * a result of its own and is not struck through), and the project's reusable
 * checks and the lessons the assistant wrote down.
 */
import { useState } from "react";
import { ArrowUpRight, CircleCheck, CircleSlash, CircleX } from "lucide-react";
import { fill, useT } from "@/i18n";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import type { FolioCheck, FolioLesson, FolioProposal, FolioRun } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { CARD, Empty, Label, Section, TEXT_LINK, TextLink } from "./parts";
import { inkDay, word } from "./words";

interface Entry {
  id: string;
  ts: number;
  title: string;
  /** `merged`, `closed`, `failed`, `declined`, `stopped`, `rejected`, `discarded`. */
  outcome: string;
  note: string;
  link: string;
  number: number;
  thread: string;
}

function entries(runs: FolioRun[], dropped: FolioProposal[], titles: ReadonlyMap<string, string>): Entry[] {
  const fromRuns: Entry[] = runs.map((run) => ({
    id: `run:${run.id}`,
    ts: run.updated_ms,
    title: titles.get(run.proposal) || run.branch,
    outcome: run.state,
    note: run.note || (run.state === "merged" ? run.summary : ""),
    link: run.pr && /^https?:\/\//.test(run.pr.url) ? run.pr.url : "",
    number: run.pr?.number ?? 0,
    thread: run.thread,
  }));
  const fromProposals: Entry[] = dropped.map((proposal) => ({
    id: `proposal:${proposal.id}`,
    ts: proposal.updated_ms,
    title: proposal.title,
    outcome: proposal.state,
    note: proposal.note,
    link: "",
    number: 0,
    thread: "",
  }));
  return [...fromRuns, ...fromProposals].sort((a, b) => b.ts - a.ts);
}

/** Merged is the good end, failed the bad one; everything else was a decision. */
function tone(outcome: string): NonNullable<BadgeProps["variant"]> {
  if (outcome === "merged") return "success";
  if (outcome === "failed") return "destructive";
  return "default";
}

function OutcomeIcon({ outcome }: { outcome: string }) {
  const shape = "mt-0.5 h-4 w-4 shrink-0";
  if (outcome === "merged") return <CircleCheck aria-hidden="true" className={cn(shape, "text-success")} />;
  if (outcome === "failed") return <CircleX aria-hidden="true" className={cn(shape, "text-destructive")} />;
  return <CircleSlash aria-hidden="true" className={cn(shape, "text-foreground-faint")} />;
}

/** Entries shown before the person asks for the older ones. */
const CHRONICLE_HEAD = 8;

export function Chronicle({
  runs,
  dropped,
  titles,
  locale,
}: {
  runs: FolioRun[];
  dropped: FolioProposal[];
  titles: ReadonlyMap<string, string>;
  locale: string;
}) {
  const t = useT();
  const [all, setAll] = useState(false);
  const rows = entries(runs, dropped, titles);
  const shown = all ? rows : rows.slice(0, CHRONICLE_HEAD);
  return (
    <Section id="folio-chronicle-title" testid="folio-chronicle" title={t("folio.chronicle.title")}>
      {rows.length === 0 ? (
        <Empty data-testid="folio-chronicle-empty">{t("folio.chronicle.empty")}</Empty>
      ) : (
        <ol className={cn(CARD, "divide-y divide-border")}>
          {shown.map((entry) => {
            const merged = entry.outcome === "merged";
            // The agent changed nothing and said why: no failure, so nothing is struck through.
            const declined = entry.outcome === "declined";
            return (
              <li
                key={entry.id}
                className="flex items-start gap-3 px-4 py-3"
                data-testid="folio-chronicle-entry"
                data-outcome={entry.outcome}
              >
                <OutcomeIcon outcome={entry.outcome} />
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-base">
                    {merged || declined ? (
                      <span className="font-medium text-foreground">{entry.title}</span>
                    ) : (
                      <s className="text-muted-foreground">{entry.title}</s>
                    )}
                    <Badge variant={tone(entry.outcome)}>{word(t, "outcome", entry.outcome)}</Badge>
                  </div>
                  {declined && (
                    <p className="text-sm text-muted-foreground" data-testid="folio-chronicle-declined">
                      {t("folio.chronicle.declined")}
                    </p>
                  )}
                  {entry.note && <p className="max-w-[100ch] text-sm text-foreground-secondary">{entry.note}</p>}
                  <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
                    <time dateTime={entry.ts ? new Date(entry.ts).toISOString() : undefined}>{inkDay(entry.ts, locale)}</time>
                    {entry.link && (
                      <a href={entry.link} target="_blank" rel="noreferrer" className={TEXT_LINK}>
                        {fill(t("folio.pr.link"), { number: entry.number })}
                        <ArrowUpRight aria-hidden="true" />
                      </a>
                    )}
                    {entry.thread && (
                      <TextLink onClick={() => openCodingThread(entry.thread)}>
                        {t("folio.run.thread")}
                        <ArrowUpRight aria-hidden="true" />
                      </TextLink>
                    )}
                  </p>
                </div>
              </li>
            );
          })}
        </ol>
      )}
      {!all && rows.length > CHRONICLE_HEAD && (
        <TextLink onClick={() => setAll(true)} data-testid="folio-chronicle-more" className="self-start">
          {fill(t("folio.chronicle.more"), { n: rows.length - CHRONICLE_HEAD })}
        </TextLink>
      )}
    </Section>
  );
}

export function ChecksAndLessons({
  checks,
  lessons,
  locale,
}: {
  checks: FolioCheck[];
  lessons: FolioLesson[];
  locale: string;
}) {
  const t = useT();
  // The checks in use first; an archived one stays readable under them.
  const ordered = [...checks].sort((a, b) => Number(a.state === "archived") - Number(b.state === "archived"));
  return (
    <Section id="folio-checks-title" testid="folio-checks" title={t("folio.checks.title")}>
      <div className="grid gap-4 [@container_(min-width:900px)]:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label>{t("folio.checks.checks")}</Label>
          {ordered.length === 0 ? (
            <Empty data-testid="folio-checks-empty">{t("folio.checks.empty")}</Empty>
          ) : (
            <ul className={cn(CARD, "divide-y divide-border")}>
              {ordered.map((check) => (
                <li
                  key={check.id}
                  className={cn("flex flex-col gap-2 px-4 py-3", check.state === "archived" && "opacity-70")}
                  data-testid="folio-check"
                  data-state={check.state}
                >
                  <div className="flex flex-wrap items-center gap-2 text-base font-medium text-foreground">
                    {check.title}
                    {check.state === "archived" && <Badge>{t("folio.checks.archived")}</Badge>}
                  </div>
                  {check.command && (
                    <pre className="overflow-x-auto rounded-md bg-secondary px-3 py-2 font-mono text-sm text-foreground-secondary">
                      {check.command}
                    </pre>
                  )}
                  <p className="flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted-foreground">
                    {check.trigger && <span>{fill(t("folio.checks.when"), { trigger: check.trigger })}</span>}
                    <span data-testid="folio-check-tally">
                      {fill(t("folio.checks.tally"), { passes: check.passes, fails: check.fails })}
                    </span>
                    {check.origin && <span>{fill(t("folio.checks.origin"), { origin: check.origin })}</span>}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <Label>{t("folio.lessons.title")}</Label>
          {lessons.length === 0 ? (
            <Empty data-testid="folio-lessons-empty">{t("folio.lessons.empty")}</Empty>
          ) : (
            <ul className={cn(CARD, "divide-y divide-border")}>
              {[...lessons]
                .sort((a, b) => b.ts_ms - a.ts_ms)
                .map((lesson) => (
                  <li key={lesson.id} className="flex flex-col gap-1 px-4 py-3" data-testid="folio-lesson">
                    <p className="text-base text-foreground">{lesson.text}</p>
                    <p className="text-sm text-muted-foreground">{inkDay(lesson.ts_ms, locale)}</p>
                  </li>
                ))}
            </ul>
          )}
        </div>
      </div>
    </Section>
  );
}
