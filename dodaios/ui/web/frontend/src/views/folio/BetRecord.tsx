/**
 * What the person's decisions on feature bets teach (#2361): one cell of
 * bets, a source of opportunities with one move, as the page shows it.
 *
 * In the list a cell is one row like any other: two bars while it rests,
 * else a flask; its name; and a quiet line of facts in counts ("2 of 3
 * taken", or that there are too few cases to say). Its detail says the
 * counts, and, while it rests, since when, until when and why: the cases the
 * person turned down, each with their reason as they typed it. Every number
 * is a count, "x of n", never a percentage.
 */
import type { ReactNode } from "react";
import { FlaskConical, Pause } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioBetCell } from "@/lib/folioBets";
import { Block, DetailHead, PANE, joinFacts, tone } from "./parts";
import { capital, inkDay, word, type Translate } from "./words";

/** A cell's icon: two bars while it rests, else a flask. */
export function betCellIcon(cell: FolioBetCell): ReactNode {
  if (cell.rest) return tone(<Pause aria-hidden="true" />, "text-muted-foreground");
  return tone(<FlaskConical aria-hidden="true" />, "text-muted-foreground");
}

/** "Bets from a need you showed: automate". */
export function betCellTitle(t: Translate, cell: FolioBetCell, locale: string): string {
  return capital(
    fill(t("folio.record.bets.cell"), {
      source: word(t, "record.bets.source", cell.source),
      move: word(t, "record.bets.move", cell.move),
    }),
    locale,
  );
}

/** "2 of 3 taken", or that too few cases were decided to say anything. */
export function betCellTaken(t: Translate, cell: FolioBetCell): string {
  if (cell.too_few) return fill(t("folio.record.bets.too_few"), { n: cell.decided, needed: cell.needed });
  return fill(t("folio.record.bets.row"), { n: cell.taken, total: cell.decided });
}

/** The row's line of facts: whether it rests, then what became of its cases. */
export function betCellMeta(t: Translate, cell: FolioBetCell): string {
  return joinFacts([cell.rest && t("folio.record.state.resting"), betCellTaken(t, cell)]);
}

/** One cell of bets: its counts and, while it rests, since when, until when and why. */
export function BetCellDetail({ cell, locale }: { cell: FolioBetCell; locale: string }) {
  const t = useT();
  const { rest } = cell;
  return (
    <article className={PANE} data-testid="folio-bet-cell" data-cell={`${cell.source}:${cell.move}`} data-rested={rest ? "true" : "false"}>
      <DetailHead facts={t("folio.record.bets.title")} title={betCellTitle(t, cell, locale)}>
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-bet-cell-state">
          {betCellIcon(cell)}
          {rest ? t("folio.record.state.resting") : betCellTaken(t, cell)}
        </p>
      </DetailHead>
      <Block>
        <div className="flex flex-col gap-3">
          <p className="text-foreground" data-testid="folio-bet-cell-counts">
            {joinFacts(
              (["shown", "taken", "turned_down", "further", "kept", "removed", "fruitful"] as const).map((name) =>
                fill(t(`folio.record.bets.count.${name}`), { n: cell[name] }),
              ),
            )}
          </p>
          {cell.too_few && !rest && (
            <p className="text-body text-muted-foreground" data-testid="folio-bet-cell-few">
              {betCellTaken(t, cell)}
            </p>
          )}
          {rest && (
            <div role="status" className="flex flex-col gap-2 border-l-2 border-warning pl-4 text-foreground" data-testid="folio-bet-rest">
              <p>
                {fill(t("folio.record.bets.rest"), {
                  since: inkDay(rest.since_ms, locale),
                  until: inkDay(rest.until_ms, locale),
                  n: rest.cases.length,
                })}
              </p>
              <ul className="flex flex-col gap-1">
                {rest.cases.map((one) => (
                  <li key={one.id} data-testid="folio-bet-rest-case">
                    <span className="font-medium">{one.title}</span>
                    {": "}
                    <span className="whitespace-pre-wrap text-foreground-secondary">{one.reason || t("folio.record.bets.no_reason")}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </Block>
    </article>
  );
}
