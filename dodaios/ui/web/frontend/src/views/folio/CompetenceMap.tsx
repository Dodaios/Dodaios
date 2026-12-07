/**
 * The competence map: what the assistant can do in a project, in one picture.
 *
 * A grid, because the record is one by nature: a row per kind of work, a
 * column per level, 1 to 4. A square says where that work stands (no run yet,
 * too few runs for a verdict, learning, mastered, losing ground, resting) with
 * a shape and a word as well as a colour, and shows its last five settled runs
 * as five marks, the oldest first; a mark opens its run in the reading pane.
 * The record counts per source of proposals, so a square that holds work from
 * two sources shows one line for each instead of adding them up: the page
 * never counts differently from the record.
 *
 * The map is a grid for the keyboard too: the arrow keys move through it, and
 * every square has a name that reads its state and its counts. The square in
 * focus is the selected one; below the map its counts stand as sentences, as
 * the list before the map said them, with each run as a link by name.
 *
 * "Losing ground" and "resting" are drawn only when the backend reports them
 * (`FolioCell.standing`); the page works neither out by itself. Every number
 * is a count, "x of n", never a percentage. In a narrow pane the map scrolls
 * inside its own frame and the kinds of work stay in view.
 */
import { useRef, useState, type KeyboardEvent } from "react";
import { fill, useT } from "@/i18n";
import { CELL_LAST_RUNS, type CellOutcome, type FolioCell, type FolioCellRun, type FolioLevel } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { joinFacts } from "./parts";
import { word, type Translate } from "./words";

/** The rows, in the order the page names kinds of work; a kind this build has no row for follows them. */
const KINDS: readonly string[] = ["fix", "test", "feature", "prototype", "exploration", "chore"];
const LEVELS: readonly FolioLevel[] = [1, 2, 3, 4];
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

/** One square of the map: a kind of work at a level, and the record's cells there (one per source). */
export interface MapSquare {
  kind: string;
  level: FolioLevel;
  cells: FolioCell[];
}

/** The map's rows: every kind of work, each with its four levels, filled or not. */
export function mapRows(cells: readonly FolioCell[]): { kind: string; squares: MapSquare[] }[] {
  const extra = [...new Set(cells.map((cell) => cell.kind as string))].filter((kind) => !KINDS.includes(kind)).sort();
  return [...KINDS, ...extra].map((kind) => ({
    kind,
    squares: LEVELS.map((level) => ({
      kind,
      level,
      cells: cells
        .filter((cell) => cell.kind === kind && cell.level === level && cell.settled > 0)
        .sort((a, b) => a.source.localeCompare(b.source)),
    })),
  }));
}

/** A count or a median: whole numbers plain, a half with one decimal. */
function plain(value: number, locale: string): string {
  return Number.isInteger(value) ? String(value) : value.toLocaleString(locale, { maximumFractionDigits: 1 });
}

/** "3 runs: 2 merged unchanged, 1 declined by the agent". */
function cellCounts(t: Translate, cell: FolioCell): string {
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

/** What a square says in words: the state, and for too few runs how many of the needed are in. */
function stateLabel(t: Translate, cell: FolioCell | undefined): string {
  const state = cellState(cell);
  if (state === "too_few" && cell) {
    return fill(t("folio.record.map.few"), { settled: cell.progress.settled, needed: cell.progress.needed });
  }
  return t(`folio.record.map.state.${state}`);
}

/** The square's name for a screen reader: where it is, its state and its counts. */
function squareName(t: Translate, square: MapSquare): string {
  const said =
    square.cells.length === 0
      ? t("folio.record.map.state.unknown")
      : square.cells
          .map((cell) => {
            const values = { what: stateLabel(t, cell), counted: cellCounts(t, cell), detail: progressLine(t, cell) };
            return square.cells.length > 1
              ? fill(t("folio.record.map.said_source"), { ...values, source: word(t, "source", cell.source) })
              : fill(t("folio.record.map.said"), values);
          })
          .join(" ");
  return fill(t("folio.record.map.name"), { what: word(t, "kind", square.kind), level: square.level, detail: said });
}

// ------------------------------------------------------------------ the marks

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
    <svg viewBox="0 0 14 14" aria-hidden="true" data-glyph={state} className={cn("h-3.5 w-3.5 shrink-0", STATE_INK[state], className)}>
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
          <path d="M4.2 7.2 6.2 9.2 9.9 5.2" fill="none" className="stroke-background" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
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

/** What the page knows about the runs a mark can open: id to the title of its work. */
export type OpenableRuns = ReadonlyMap<string, string>;

/**
 * A cell's last five runs as five marks, the oldest first, so the newest is
 * the last one read. A place no run has filled yet is a dot. A run the page
 * holds is a button that opens it; one it no longer holds is drawn, not linked.
 */
function Marks({
  cell,
  runs,
  onOpenRun,
}: {
  cell: FolioCell;
  runs: OpenableRuns;
  onOpenRun?: (id: string) => void;
}) {
  const t = useT();
  const shown = [...cell.last].reverse();
  const slots = Math.max(0, CELL_LAST_RUNS - shown.length);
  return (
    <span className="flex items-center gap-0.5" data-testid="folio-map-marks">
      {shown.map((run, index) => {
        const what = t(`folio.record.map.mark.${run.outcome}`);
        const box = "inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-sm";
        if (!onOpenRun || !runs.has(run.id)) {
          return (
            <span key={run.id} className={box} title={what} data-testid="folio-map-mark" data-run={run.id} data-outcome={run.outcome}>
              <OutcomeGlyph outcome={run.outcome} />
              <span className="sr-only">{what}</span>
            </span>
          );
        }
        return (
          <button
            key={run.id}
            type="button"
            // The arrow keys move between squares; a square's runs are in the tab order below the map.
            tabIndex={-1}
            title={joinFacts([what, runs.get(run.id)])}
            aria-label={fill(t("folio.record.map.open_run"), { what, n: index + 1, total: shown.length })}
            data-testid="folio-map-mark"
            data-run={run.id}
            data-outcome={run.outcome}
            onClick={(event) => {
              event.stopPropagation();
              onOpenRun(run.id);
            }}
            className={cn(box, "transition-colors hover:bg-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring")}
          >
            <OutcomeGlyph outcome={run.outcome} />
          </button>
        );
      })}
      {Array.from({ length: slots }, (_, index) => (
        <span key={`slot-${index}`} aria-hidden="true" data-testid="folio-map-slot" className="inline-flex h-5 w-5 shrink-0 items-center justify-center">
          <span className="h-1 w-1 rounded-full bg-border-strong" />
        </span>
      ))}
    </span>
  );
}

/** A state as the map writes it everywhere: its shape, then its word. */
function StateTag({ cell, ...rest }: { cell: FolioCell | undefined } & React.HTMLAttributes<HTMLSpanElement>) {
  const t = useT();
  const state = cellState(cell);
  return (
    <span {...rest} data-state={state} className="flex min-w-0 items-center gap-1.5 text-meta font-medium text-foreground">
      <StateGlyph state={state} />
      <span className="truncate">{stateLabel(t, cell)}</span>
    </span>
  );
}

// ------------------------------------------------------------------ the selected square, in sentences

/** One cell of the record as the list said it: its counts, its progress, and its last runs by name. */
function CellEntry({
  cell,
  locale,
  runs,
  onOpenRun,
}: {
  cell: FolioCell;
  locale: string;
  runs: OpenableRuns;
  onOpenRun?: (id: string) => void;
}) {
  const t = useT();
  const state = cellState(cell);
  return (
    <li className="flex flex-col gap-1.5 py-4 first:pt-0 last:pb-0" data-testid="folio-cell" data-kind={cell.kind} data-level={cell.level} data-source={cell.source}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h4 className="text-body font-semibold text-foreground">
          {joinFacts([word(t, "kind", cell.kind), fill(t("folio.proposal.level"), { level: cell.level }), word(t, "source", cell.source)])}
        </h4>
        <StateTag cell={cell} data-testid="folio-cell-state" title={state === "mastered" ? t("folio.record.mastered_title") : undefined} />
      </div>
      <p className="text-reading text-foreground" data-testid="folio-cell-counts">
        {cellCounts(t, cell)}
      </p>
      <p className="text-meta text-muted-foreground">
        <span data-testid="folio-cell-progress" data-verdict={cell.progress.verdict}>
          {progressLine(t, cell)}
        </span>{" "}
        · {fill(t("folio.record.nudges"), { value: plain(cell.nudges, locale) })}
      </p>
      {cell.standing && (
        <p className="border-l-2 border-warning pl-4 text-reading text-foreground" data-testid="folio-cell-standing">
          {t(`folio.record.map.standing.${cell.standing}`)}
        </p>
      )}
      {cell.last.length > 0 && (
        <div className="mt-1 flex flex-col gap-1">
          <p className="text-meta text-muted-foreground">
            {cell.last.length === 1 ? t("folio.record.map.last_one") : fill(t("folio.record.map.last"), { n: cell.last.length })}
          </p>
          <ol className="flex flex-col">
            {cell.last.map((run) => (
              <RunLine key={run.id} run={run} title={runs.get(run.id)} onOpen={onOpenRun && runs.has(run.id) ? () => onOpenRun(run.id) : undefined} />
            ))}
          </ol>
        </div>
      )}
    </li>
  );
}

/** One of the last runs by name: its mark, how it ended and, where the page holds the run, its work as a link. */
function RunLine({ run, title, onOpen }: { run: FolioCellRun; title: string | undefined; onOpen?: () => void }) {
  const t = useT();
  const what = t(`folio.record.map.mark.${run.outcome}`);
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

// ------------------------------------------------------------------ the map

/** The columns: the kinds of work, then the four levels, each wide enough for five marks. */
const COLUMNS = "grid grid-cols-[minmax(7.5rem,1.1fr)_repeat(4,minmax(8.5rem,1fr))]";
/** The width under which the map scrolls inside its frame: the columns at their least. */
const MAP_MIN = "min-w-[41.5rem]";

const NO_RUNS: OpenableRuns = new Map();

export function CompetenceMap({
  cells,
  locale,
  runs = NO_RUNS,
  onOpenRun,
}: {
  cells: readonly FolioCell[];
  locale: string;
  /** The runs the page can open, with the title of their work. */
  runs?: OpenableRuns;
  onOpenRun?: (id: string) => void;
}) {
  const t = useT();
  const rows = mapRows(cells);
  const first = rows.flatMap((row, r) => row.squares.map((square, c) => ({ r, c, square }))).find((at) => at.square.cells.length > 0);
  // The square in focus is the selected one; before any choice, the first one that has a run.
  const [picked, setPicked] = useState<{ r: number; c: number } | null>(null);
  const at = picked && rows[picked.r] ? picked : first ? { r: first.r, c: first.c } : null;
  const selected = at ? rows[at.r].squares[at.c] : null;
  const refs = useRef(new Map<string, HTMLDivElement>());
  const shown = new Set(cells.filter((cell) => cell.settled > 0).map((cell) => cellState(cell)));
  // The two states only the backend can report are in the legend once it reports them.
  const legend = STATES.filter((state) => (state !== "losing" && state !== "resting") || shown.has(state));

  const move = (r: number, c: number) => {
    const row = Math.min(rows.length - 1, Math.max(0, r));
    const col = Math.min(LEVELS.length - 1, Math.max(0, c));
    setPicked({ r: row, c: col });
    refs.current.get(`${row}:${col}`)?.focus();
  };

  const onKey = (event: KeyboardEvent<HTMLDivElement>, r: number, c: number) => {
    // Keys pressed on a mark inside the square belong to the mark.
    if (event.target !== event.currentTarget) return;
    const last = { r: rows.length - 1, c: LEVELS.length - 1 };
    const to: Record<string, [number, number]> = {
      ArrowRight: [r, c + 1],
      ArrowLeft: [r, c - 1],
      ArrowDown: [r + 1, c],
      ArrowUp: [r - 1, c],
      Home: event.ctrlKey ? [0, 0] : [r, 0],
      End: event.ctrlKey ? [last.r, last.c] : [r, last.c],
      PageDown: [last.r, c],
      PageUp: [0, c],
    };
    const next = to[event.key];
    if (!next) return;
    event.preventDefault();
    move(next[0], next[1]);
  };

  return (
    <div className="flex min-w-0 flex-col gap-4" data-testid="folio-map">
      <p className="text-meta text-muted-foreground" id="folio-map-about">
        {t("folio.record.map.about")}
      </p>
      <div className="relative min-w-0 overflow-x-auto pb-1" data-testid="folio-map-frame">
        <div role="grid" aria-label={t("folio.record.map.label")} aria-describedby="folio-map-about" aria-rowcount={rows.length + 1} aria-colcount={LEVELS.length + 1} className={cn("flex flex-col", MAP_MIN)} data-testid="folio-map-grid">
          <div role="row" aria-rowindex={1} className={COLUMNS}>
            <span role="columnheader" aria-colindex={1} className="sticky left-0 z-10 bg-background px-2 pb-2 text-meta text-muted-foreground">
              {t("folio.record.map.kind")}
            </span>
            {LEVELS.map((level) => (
              <span key={level} role="columnheader" aria-colindex={level + 1} className="px-3 pb-2 text-meta font-medium text-muted-foreground" data-testid="folio-map-level">
                {fill(t("folio.record.map.level"), { level })}
              </span>
            ))}
          </div>
          {rows.map((row, r) => (
            <div key={row.kind} role="row" aria-rowindex={r + 2} className={cn(COLUMNS, "border-t border-border")} data-testid="folio-map-row" data-kind={row.kind}>
              <span role="rowheader" aria-colindex={1} className="sticky left-0 z-10 flex items-start bg-background px-2 py-3 text-body font-medium text-foreground">
                {word(t, "kind", row.kind)}
              </span>
              {row.squares.map((square, c) => {
                const on = at?.r === r && at.c === c;
                const tabbable = at ? on : r === 0 && c === 0;
                return (
                  <div
                    key={square.level}
                    ref={(el) => {
                      if (el) refs.current.set(`${r}:${c}`, el);
                      else refs.current.delete(`${r}:${c}`);
                    }}
                    role="gridcell"
                    aria-colindex={c + 2}
                    aria-selected={on}
                    aria-label={squareName(t, square)}
                    aria-controls={on ? "folio-map-detail" : undefined}
                    tabIndex={tabbable ? 0 : -1}
                    data-testid="folio-map-cell"
                    data-kind={square.kind}
                    data-level={square.level}
                    data-state={square.cells.length === 0 ? "unknown" : square.cells.map((cell) => cellState(cell)).join(" ")}
                    onClick={() => setPicked({ r, c })}
                    onFocus={(event) => {
                      if (event.target === event.currentTarget) setPicked({ r, c });
                    }}
                    onKeyDown={(event) => onKey(event, r, c)}
                    className={cn(
                      "my-1 flex min-h-[3.75rem] scroll-ml-32 cursor-default flex-col gap-2.5 self-start rounded-md px-3 py-2 transition-colors",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                      on ? "bg-secondary" : "hover:bg-card",
                    )}
                  >
                    {square.cells.length === 0 ? (
                      <StateGlyph state="unknown" className="mt-0.5" />
                    ) : (
                      square.cells.map((cell) => (
                        <span key={cell.source} className="flex flex-col gap-1" data-testid="folio-map-track" data-source={cell.source} data-state={cellState(cell)}>
                          {square.cells.length > 1 && <span className="line-clamp-2 text-xs text-muted-foreground">{word(t, "source", cell.source)}</span>}
                          <StateTag cell={cell} data-testid="folio-map-state" />
                          <Marks cell={cell} runs={runs} onOpenRun={onOpenRun} />
                        </span>
                      ))
                    )}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>

      <div className="flex flex-col gap-2 text-meta text-muted-foreground" data-testid="folio-map-legend">
        <ul aria-label={t("folio.record.map.legend_states")} className="flex flex-wrap gap-x-5 gap-y-1.5">
          {legend.map((state) => (
            <li key={state} className="flex items-center gap-1.5" data-testid="folio-map-legend-state" data-state={state}>
              <StateGlyph state={state} />
              {t(`folio.record.map.state.${state}`)}
            </li>
          ))}
        </ul>
        <ul aria-label={t("folio.record.map.legend_marks")} className="flex flex-wrap gap-x-5 gap-y-1.5">
          {OUTCOMES.map((outcome) => (
            <li key={outcome} className="flex items-center gap-1.5" data-testid="folio-map-legend-mark" data-outcome={outcome}>
              <OutcomeGlyph outcome={outcome} />
              {t(`folio.record.map.mark.${outcome}`)}
            </li>
          ))}
        </ul>
      </div>

      {selected && (
      <section id="folio-map-detail" aria-label={t("folio.record.map.detail")} className="border-t border-border pt-4" data-testid="folio-map-detail">
        {selected.cells.length === 0 ? (
          <div className="flex flex-col gap-1.5" data-testid="folio-map-unknown">
            <h4 className="text-body font-semibold text-foreground">
              {joinFacts([word(t, "kind", selected.kind), fill(t("folio.proposal.level"), { level: selected.level })])}
            </h4>
            <p className="text-reading text-muted-foreground">{t("folio.record.map.unknown")}</p>
          </div>
        ) : (
          <ul className="flex flex-col divide-y divide-border">
            {selected.cells.map((cell) => (
              <CellEntry key={cell.source} cell={cell} locale={locale} runs={runs} onOpenRun={onOpenRun} />
            ))}
          </ul>
        )}
      </section>
      )}
    </div>
  );
}
