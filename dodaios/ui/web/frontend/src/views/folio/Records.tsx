/**
 * What stays on the page after the work: the chronicle of settled runs, newest
 * first (a failed or rejected attempt stays visible, struck through, with its
 * note, so the person sees what was tried), and the project's reusable checks
 * and the lessons the assistant wrote down.
 */
import { useState } from "react";
import { fill, useT } from "@/i18n";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import type { FolioCheck, FolioLesson, FolioProposal, FolioRun } from "@/lib/folioApi";
import { OutIcon, WaxSeal } from "./ink";
import { inkDay, word } from "./words";

interface Entry {
  id: string;
  ts: number;
  title: string;
  /** `merged`, `closed`, `failed`, `stopped`, `rejected`, `discarded`. */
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
    <section className="folio-section" data-testid="folio-chronicle" aria-labelledby="folio-chronicle-title">
      <div className="folio-section__head">
        <h3 id="folio-chronicle-title" className="folio-script folio-section__title">
          {t("folio.chronicle.title")}
        </h3>
      </div>
      {rows.length === 0 ? (
        <p className="folio-empty" data-testid="folio-chronicle-empty">
          {t("folio.chronicle.empty")}
        </p>
      ) : (
        <ol className="folio-chronicle">
          {shown.map((entry) => {
            const merged = entry.outcome === "merged";
            return (
              <li key={entry.id} className="folio-chronicle__entry" data-testid="folio-chronicle-entry" data-outcome={entry.outcome}>
                <span className="folio-chronicle__seal">
                  {merged ? (
                    <WaxSeal state="sealed" tone="green" size={26} />
                  ) : (
                    <WaxSeal state={entry.outcome === "stopped" ? "open" : "broken"} size={26} />
                  )}
                </span>
                <div>
                  <p className="folio-chronicle__title">
                    {merged ? entry.title : <s>{entry.title}</s>}
                    <span className={merged ? "folio-chip folio-chip--green" : "folio-chip folio-chip--red"}>
                      {word(t, "outcome", entry.outcome)}
                    </span>
                  </p>
                  {entry.note && <p className="folio-chronicle__note">{entry.note}</p>}
                  <p className="folio-quiet folio-chronicle__meta">
                    <time dateTime={entry.ts ? new Date(entry.ts).toISOString() : undefined}>{inkDay(entry.ts, locale)}</time>
                    {entry.link && (
                      <a href={entry.link} target="_blank" rel="noreferrer" className="folio-link">
                        {fill(t("folio.pr.link"), { number: entry.number })}
                        <OutIcon />
                      </a>
                    )}
                    {entry.thread && (
                      <button type="button" onClick={() => openCodingThread(entry.thread)} className="folio-link">
                        {t("folio.run.thread")}
                        <OutIcon />
                      </button>
                    )}
                  </p>
                </div>
              </li>
            );
          })}
        </ol>
      )}
      {!all && rows.length > CHRONICLE_HEAD && (
        <button type="button" onClick={() => setAll(true)} className="folio-link" data-testid="folio-chronicle-more">
          {fill(t("folio.chronicle.more"), { n: rows.length - CHRONICLE_HEAD })}
        </button>
      )}
    </section>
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
    <section className="folio-section" data-testid="folio-checks" aria-labelledby="folio-checks-title">
      <div className="folio-section__head">
        <h3 id="folio-checks-title" className="folio-script folio-section__title">
          {t("folio.checks.title")}
        </h3>
      </div>
      <div className="folio-records">
        <div>
          <p className="folio-label">{t("folio.checks.checks")}</p>
          {ordered.length === 0 ? (
            <p className="folio-empty" data-testid="folio-checks-empty">
              {t("folio.checks.empty")}
            </p>
          ) : (
            <ul className="folio-checks">
              {ordered.map((check) => (
                <li key={check.id} className="folio-check" data-testid="folio-check" data-state={check.state}>
                  <p className="folio-check__title">
                    {check.title}
                    {check.state === "archived" && <span className="folio-chip">{t("folio.checks.archived")}</span>}
                  </p>
                  {check.command && <pre className="folio-inlay folio-inlay--line">{check.command}</pre>}
                  <p className="folio-quiet">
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
        <div>
          <p className="folio-label">{t("folio.lessons.title")}</p>
          {lessons.length === 0 ? (
            <p className="folio-empty" data-testid="folio-lessons-empty">
              {t("folio.lessons.empty")}
            </p>
          ) : (
            <ul className="folio-lessons">
              {[...lessons]
                .sort((a, b) => b.ts_ms - a.ts_ms)
                .map((lesson) => (
                  <li key={lesson.id} data-testid="folio-lesson">
                    <p>{lesson.text}</p>
                    <p className="folio-quiet">{inkDay(lesson.ts_ms, locale)}</p>
                  </li>
                ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
