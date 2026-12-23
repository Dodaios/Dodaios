/**
 * What the assistant learns from its own work in one project, in the reading
 * pane, one entry at a time.
 *
 * A source of proposals: what became of its proposals, and whether it rests.
 * A goal it set itself is in `Goals.tsx`, what it knows about each kind of
 * work in `CellRecord.tsx`. Every number is a count, "x of n"; no percentage
 * is ever shown, and with too few runs the page says so.
 */
import type { ReactNode } from "react";
import { CircleDot, Pause } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioSourceRecord } from "@/lib/folioApi";
import { Block, DetailHead, PANE, joinFacts, tone } from "./parts";
import { SOURCE_ICON } from "./visual";
import { capital, inkDay, word, type Translate } from "./words";

/** A source's icon: two bars while it rests, else what it is (an issue, the code, an idea, ...). */
export function sourceIcon(source: FolioSourceRecord): ReactNode {
  if (source.rest) return tone(<Pause aria-hidden="true" />, "text-muted-foreground");
  return tone(SOURCE_ICON[source.source] ?? <CircleDot aria-hidden="true" />, "text-muted-foreground");
}

/** "1 of 4 started": how many of a source's proposals became a run. */
export function sourceStarted(t: Translate, source: FolioSourceRecord): string {
  return fill(t("folio.record.source.row"), { n: source.started, total: source.proposed });
}

/** One source of proposals: what became of them, and since when and why it rests. */
export function SourceDetail({ source, locale }: { source: FolioSourceRecord; locale: string }) {
  const t = useT();
  const { rest } = source;
  return (
    <article className={PANE} data-testid="folio-source" data-source={source.source} data-rested={rest ? "true" : "false"}>
      <DetailHead facts={t("folio.record.sources")} title={capital(word(t, "source", source.source), locale)}>
        <p className="flex items-center gap-2 text-body font-medium text-foreground" data-testid="folio-source-state">
          {sourceIcon(source)}
          {rest ? t("folio.record.state.resting") : sourceStarted(t, source)}
        </p>
      </DetailHead>
      <Block>
        <div className="flex flex-col gap-3">
          <p className="text-foreground" data-testid="folio-source-counts">
            {joinFacts([
              fill(t("folio.record.source.proposed"), { n: source.proposed }),
              fill(t("folio.record.source.started"), { n: source.started }),
              fill(t("folio.record.source.declined"), { n: source.declined }),
              fill(t("folio.record.source.discarded"), { n: source.discarded }),
              fill(t("folio.record.source.merged"), { n: source.merged }),
            ])}
          </p>
          {rest && (
            <p role="status" className="border-l-2 border-warning pl-4 text-foreground" data-testid="folio-rest">
              {fill(t("folio.record.rest"), {
                since: inkDay(rest.since_ms, locale),
                until: inkDay(rest.until_ms, locale),
                n: rest.declined + rest.discarded,
                declined: rest.declined,
                discarded: rest.discarded,
              })}
            </p>
          )}
        </div>
      </Block>
    </article>
  );
}
