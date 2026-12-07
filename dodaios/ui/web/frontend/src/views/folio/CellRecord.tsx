/**
 * What the assistant knows about one kind of work: a cell of the record (a
 * source, a kind, a level) as the page shows it.
 *
 * In the list a cell is one row like any other: a state as its icon, its
 * counts in words as its quiet line, and its last five settled runs as five
 * small marks at the right, the oldest first. Its detail says the same in
 * sentences and names the last runs, each a link to its run.
 *
 * A cell is in one of six states: no run yet, too few runs for a verdict,
 * learning, mastered, losing ground, resting. Each has its own shape and its
 * own word, so colour is never the only signal. "Losing ground" and "resting"
 * are shown only when the backend reports them (`FolioCell.standing`); the
 * page works neither out by itself. Every number is a count, "x of n", never
 * a percentage.
 */
import { fill, useT } from "@/i18n";
import { CELL_LAST_RUNS, type CellOutcome, type FolioCell, type FolioCellRun } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { Block, DetailHead, PANE, joinFacts } from "./parts";
import { word, type Translate } from "./words";

/** The ways a settled run is counted, in the order they are read out. */
const OUTCOMES: readonly CellOutcome[] = ["clean", "corrected", "closed", "failed", "declined"];

/** Where one kind of work at one level stands. */
export type CellState = "unknown" | "too_few" | "learning" | "mastered" | "losing" | "resting";
const STATES: readonly CellState[] = ["unknown", "too_few", "learning", "mastered", "losing", "resting"];

/**
 * A cell's state. What the backend reports comes first; then "mastered", which
 * needs five runs; then whether there are enough runs for a verdict at all.
 */
export function cellState(cell: FolioCell | undefined): CellState {
  if (!cell || cell.settled === 0) return "unknown";
  if (cell.standing) return cell.standing;
  if (cell.mastered) return "mastered";
  if (cell.progress.verdict === "too_few") return "too_few";
  return "learning";
}

/** A count or a median: whole numbers plain, a half with one decimal. */
function plain(value: number, locale: string): string {
  return Number.isInteger(value) ? String(value) : value.toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** "3 runs: 2 merged unchanged, 1 declined by the agent". */
export function cellCounts(t: Translate, cell: FolioCell): string {
  const runs = cell.settled === 1 ? t("folio.record.run_one") : fill(t("folio.record.runs"), { n: cell.settled });
  const parts = OUTCOMES.filter((name) => cell[name] > 0).map((name) => fill(t(`folio.record.outcome.${name}`), { n: cell[name] }));
  return `${runs}: ${parts.join(", ")}`;
}

/** The learning progress in counts, or that there are too few runs to say. */
function progressLine(t: Translate, cell: FolioCell): string {
  const { verdict, settled, needed, recent, before } = cell.progress;
  if (verdict === "too_few" || !recent || !before) {
    return fill(t("folio.record.progress.too_few"), { settled, needed });
  }
  return fill(t(`folio.record.progress.${verdict}`), { recent: recent.clean, before: before.clean, of: recent.of });
}

/** The state in words; for too few runs, how many of the needed are in. */
export function stateLabel(t: Translate, cell: FolioCell | undefined): string {
  const state = cellState(cell);
  if (state === "too_few" && cell) {
    return fill(t("folio.record.state_few"), { settled: cell.progress.settled, needed: cell.progress.needed });
  }
  return t(`folio.record.state.${state}`);
}

/** A cell's name: "Fix · level 1 work", with its source when another source shares the kind and level. */
export function cellTitle(t: Translate, cell: FolioCell, withSource: boolean): string {
  return joinFacts([word(t, "kind", cell.kind), fill(t("folio.proposal.level"), { level: cell.level }), withSource && word(t, "source", cell.source)]);
}

/** A cell's quiet line: its state, its counts in words and, once there is a verdict, where it is heading. */
export function cellMeta(t: Translate, cell: FolioCell): string {
  // "Too few runs: 1 of 8" already says how many there are.
  if (cellState(cell) === "too_few") return stateLabel(t, cell);
  return joinFacts([stateLabel(t, cell), cell.settled === 1 ? t("folio.record.run_one") : fill(t("folio.record.runs"), { n: cell.settled })]);
}

// ------------------------------------------------------------------ the shapes

/** The ink of a state: one hue per meaning, none for what is not a verdict. */
const STATE_INK: Record<CellState, string> = {
  unknown: "text-muted-foreground",
  too_few: "text-muted-foreground",
  learning: "text-accent",
  mastered: "text-success",
  losing: "text-warning",
  resting: "text-muted-foreground",
};

/**
 * A state as a shape: a dashed ring (nothing yet), a ring (too few), a ring
 * around a dot (learning), a disc with a tick (mastered), a triangle pointing
 * down (losing ground), two bars (resting). Readable without any colour.
 */
export function StateGlyph({ state, className }: { state: CellState; className?: string }) {
  const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 1.5 } as const;
  return (
    <svg viewBox="0 0 14 14" aria-hidden="true" data-glyph={state} className={cn("h-4 w-4 shrink-0", STATE_INK[state], className)}>
      {state === "unknown" && <circle cx="7" cy="7" r="5.25" {...stroke} strokeDasharray="2.2 2.2" />}
      {state === "too_few" && <circle cx="7" cy="7" r="5.25" {...stroke} />}
      {state === "learning" && (
        <>
          <circle cx="7" cy="7" r="5.25" {...stroke} />
          <circle cx="7" cy="7" r="2.25" fill="currentColor" />
        </>
      )}
      {state === "mastered" && (
        <>
          <circle cx="7" cy="7" r="6" fill="currentColor" />
          <path d="M4.2 7.2 6.2 9.2 9.9 5.2" fill="none" className="stroke-card" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </>
      )}
      {state === "losing" && <path d="M1.5 3h11L7 12.5Z" fill="currentColor" stroke="currentColor" strokeWidth="1" strokeLinejoin="round" />}
      {state === "resting" && (
        <>
          <rect x="3.25" y="2.5" width="2.5" height="9" rx="0.75" fill="currentColor" />
          <rect x="8.25" y="2.5" width="2.5" height="9" rx="0.75" fill="currentColor" />
        </>
      )}
    </svg>
  );
}

const OUTCOME_INK: Record<CellOutcome, string> = {
  clean: "text-success",
  corrected: "text-warning",
  closed: "text-muted-foreground",
  failed: "text-destructive",
  declined: "text-muted-foreground",
};

/**
 * How a run ended, as a small square (a state is round, a run is square): full
 * (merged unchanged), half (merged after the person changed it), a bar (closed
 * or rejected), a cross (failed), a slash (declined by the agent).
 */
export function OutcomeGlyph({ outcome, className }: { outcome: CellOutcome; className?: string }) {
  const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 1.5, strokeLinecap: "round" } as const;
  return (
    <svg viewBox="0 0 12 12" aria-hidden="true" data-glyph={outcome} className={cn("h-3 w-3 shrink-0", OUTCOME_INK[outcome], className)}>
      {outcome === "clean" ? (
        <rect x="1" y="1" width="10" height="10" rx="2.5" fill="currentColor" />
      ) : (
        <rect x="1.75" y="1.75" width="8.5" height="8.5" rx="2" {...stroke} />
      )}
      {outcome === "corrected" && <path d="M10 2.6V8a2 2 0 0 1-2 2H2.6Z" fill="currentColor" />}
      {outcome === "closed" && <path d="M3.9 6h4.2" {...stroke} />}
      {outcome === "failed" && <path d="M4.1 4.1l3.8 3.8M7.9 4.1 4.1 7.9" {...stroke} />}
      {outcome === "declined" && <path d="M4.1 7.9 7.9 4.1" {...stroke} />}
    </svg>
  );
}

/**
 * A cell's last five runs as five marks, the oldest first, so the newest is
 * the last one read. A place no run has filled yet is a dot. In a row the
 * marks are a picture only; the detail names each run and links it.
 */
export function CellMarks({ cell }: { cell: FolioCell }) {
  const t = useT();
  const shown = [...cell.last].reverse();
  const slots = Math.max(0, CELL_LAST_RUNS - shown.length);
  const said = fill(t("folio.record.marks"), { what: shown.map((run) => t(`folio.record.mark.${run.outcome}`)).join(", ") });
  return (
    <span className="flex items-center gap-1" data-testid="folio-cell-marks" role="img" aria-label={said} title={said}>
      {shown.map((run) => (
        <span key={run.id} className="inline-flex" data-testid="folio-cell-mark" data-run={run.id} data-outcome={run.outcome}>
          <OutcomeGlyph outcome={run.outcome} />
        </span>
      ))}
      {Array.from({ length: slots }, (_, index) => (
        <span key={`slot-${index}`} data-testid="folio-cell-slot" className="inline-flex h-3 w-3 items-center justify-center">
          <span className="h-1 w-1 rounded-full bg-border-strong" />
        </span>
      ))}
    </span>
  );
}

// ------------------------------------------------------------------ the detail

/** What the page knows about the runs a link can open: id to the title of its work. */
export type OpenableRuns = ReadonlyMap<string, string>;

/** One of the last runs by name: its mark, how it ended and, where the page holds the run, its work as a link. */
function RunLine({ run, title, onOpen }: { run: FolioCellRun; title: string | undefined; onOpen?: () => void }) {
  const t = useT();
  const what = t(`folio.record.mark.${run.outcome}`);
  const row = "flex min-w-0 items-center gap-2 py-1 text-body";
  return (
    <li data-testid="folio-cell-run" data-run={run.id} data-outcome={run.outcome}>
      {onOpen ? (
        <button
          type="button"
          onClick={onOpen}
          className={cn(row, "max-w-full rounded-sm text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&:hover_.run-title]:underline")}
        >
          <OutcomeGlyph outcome={run.outcome} />
          <span className="shrink-0 text-foreground">{what}</span>
          <span className="run-title truncate font-medium text-accent underline-offset-4">{title}</span>
        </button>
      ) : (
        <span className={row}>
          <OutcomeGlyph outcome={run.outcome} />
          <span className="text-foreground">{what}</span>
        </span>
      )}
    </li>
  );
}

/**
 * One cell in sentences: its counts, its learning progress, what the backend
 * says about it, and its last runs by name. At the end, what the shapes mean.
 */
export function CellDetail({
  cell,
  shared,
  locale,
  runs,
  onOpenRun,
}: {
  cell: FolioCell;
  /** Another source has the same kind and level, so the title names this one's source. */
  shared: boolean;
  locale: string;
  /** The settled runs the page holds, by id, with the title of their work. */
  runs: OpenableRuns;
  onOpenRun: (id: string) => void;
}) {
  const t = useT();
  const state = cellState(cell);
  return (
    <article className={PANE} data-testid="folio-cell" data-kind={cell.kind} data-level={cell.level} data-source={cell.source} data-state={state}>
      <DetailHead facts={joinFacts([t("folio.record.title"), !shared && word(t, "source", cell.source)])} title={cellTitle(t, cell, shared)}>
        <p
          className="flex items-center gap-2 text-body font-medium text-foreground"
          data-testid="folio-cell-state"
          title={state === "mastered" ? t("folio.record.mastered_title") : undefined}
        >
          <StateGlyph state={state} />
          {stateLabel(t, cell)}
        </p>
      </DetailHead>

      <Block>
        <div className="flex flex-col gap-1.5">
          <p className="text-foreground" data-testid="folio-cell-counts">
            {cellCounts(t, cell)}
          </p>
          <p className="text-body text-muted-foreground">
            <span data-testid="folio-cell-progress" data-verdict={cell.progress.verdict}>
              {progressLine(t, cell)}
            </span>{" "}
            · {fill(t("folio.record.nudges"), { value: plain(cell.nudges, locale) })}
          </p>
          {state === "mastered" && <p className="text-body text-muted-foreground">{t("folio.record.mastered_title")}</p>}
          {cell.standing && (
            <p className="border-l-2 border-warning pl-4 text-foreground" data-testid="folio-cell-standing">
              {t(`folio.record.standing.${cell.standing}`)}
            </p>
          )}
        </div>
      </Block>

      {cell.last.length > 0 && (
        <Block title={cell.last.length === 1 ? t("folio.record.last_one") : fill(t("folio.record.last"), { n: cell.last.length })}>
          <ol className="flex flex-col">
            {cell.last.map((run) => (
              <RunLine key={run.id} run={run} title={runs.get(run.id)} onOpen={runs.has(run.id) ? () => onOpenRun(run.id) : undefined} />
            ))}
          </ol>
        </Block>
      )}

      <div className="flex flex-col gap-2 border-t border-border pt-4 text-meta text-muted-foreground" data-testid="folio-cell-legend">
        <ul aria-label={t("folio.record.legend_states")} className="flex flex-wrap gap-x-5 gap-y-1.5">
          {STATES.filter((known) => (known !== "losing" && known !== "resting") || known === state).map((known) => (
            <li key={known} className="flex items-center gap-1.5" data-state={known}>
              <StateGlyph state={known} className="h-3.5 w-3.5" />
              {t(`folio.record.state.${known}`)}
            </li>
          ))}
        </ul>
        <ul aria-label={t("folio.record.legend_marks")} className="flex flex-wrap gap-x-5 gap-y-1.5">
          {OUTCOMES.map((outcome) => (
            <li key={outcome} className="flex items-center gap-1.5" data-outcome={outcome}>
              <OutcomeGlyph outcome={outcome} />
              {t(`folio.record.mark.${outcome}`)}
            </li>
          ))}
        </ul>
      </div>
    </article>
  );
}
