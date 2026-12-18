/**
 * Folio's own rules on the Self-improvement page: the rules in effect against the fixed
 * rule in counts, each learned value with what it was, how well goals were predicted
 * (shown, never deciding), and how much the decision log holds.
 *
 * A plain list like every other section here. A learned value opens its change's case
 * file, where it can be taken back and locked; nothing is duplicated on this list.
 */
import { fill, useT } from "@/i18n";
import type { FolioRules, LearnedChange } from "@/lib/selfImprovementApi";
import { Row, Section } from "../selfBuild/List";
import { relativeTime } from "../selfBuild/shared";
import { LockMark } from "./LockControl";
import { folioCertainty, folioCounts, folioGuard, folioTitle, folioValues } from "./folioRules";
import { wordFor } from "./words";

const LIST = "divide-y divide-border overflow-hidden rounded-md border border-border bg-card";

function Line({ children, testId }: { children: string; testId?: string }) {
  return (
    <span className="block whitespace-normal" data-testid={testId}>
      {children}
    </span>
  );
}

export function FolioRulesSection({
  rules,
  stack,
  locale,
  now,
  selectedId,
  onSelect,
}: {
  rules: FolioRules;
  /** The learned changes in effect: a learned value opens its own. */
  stack: LearnedChange[];
  locale: string;
  now: number;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const t = useT();
  const measure = rules.measure;
  const learned = rules.settings.filter((setting) => setting.learned);
  const changeOf = (name: string) => rules.changes.find((c) => c.target === name && (c.state === "trial" || c.state === "live"));
  const where = measure.learned_differs ? folioCertainty(t, measure, measure.low, measure.high) : "";
  const guard = measure.learned_differs ? folioGuard(t, measure) : "";
  const calibration = rules.calibration;
  return (
    <Section id="si-folio" title={t("self_improvement.folio.title")} count={learned.length || undefined}>
      <p className="mb-2.5 px-1 text-sm leading-relaxed text-muted-foreground" data-testid="si-folio-intro">
        {t("self_improvement.folio.intro")}
      </p>
      <ul className={LIST}>
        <Row
          testId="si-folio-measure"
          data={{ certainty: measure.learned_differs && !measure.too_few ? (measure.certain ? "certain" : "unclear") : undefined }}
          title={t("self_improvement.folio.measure_title")}
          sub={
            measure.learned_differs ? (
              <>
                <Line testId="si-folio-counts">{folioCounts(t, measure)}</Line>
                {where && <Line testId="si-folio-certainty">{where}</Line>}
                {guard && <Line testId="si-folio-guard">{guard}</Line>}
              </>
            ) : (
              <Line testId="si-folio-fixed">{t("self_improvement.folio.fixed_in_effect")}</Line>
            )
          }
        />
        {learned.map((setting) => {
          const change = changeOf(setting.name);
          const own = change ? stack.find((c) => c.id === change.id) : undefined;
          const standing = change
            ? `${wordFor(t, "state_word", change.state)} · ${fill(t("self_improvement.stack.since"), { when: relativeTime(change.since_ms, locale, now) })}`
            : "";
          return (
            <Row
              key={setting.name}
              testId="si-folio-learned"
              data={{ name: setting.name, "change-id": change?.id }}
              selected={Boolean(own && own.id === selectedId)}
              onClick={own ? () => onSelect(own.id) : undefined}
              title={
                <span className="whitespace-normal">
                  {folioTitle(t, setting.name)}
                  <span className="ml-2 tabular-nums text-muted-foreground" data-testid="si-folio-values">
                    {folioValues(t, setting.default, setting.value, locale)}
                  </span>
                </span>
              }
              sub={
                standing ? (
                  <span className="block truncate">
                    {standing}
                    {change?.locked && <LockMark />}
                  </span>
                ) : undefined
              }
            />
          );
        })}
        <Row
          testId="si-folio-calibration"
          title={t("self_improvement.folio.calibration_title")}
          sub={
            <>
              <Line testId="si-folio-calibration-counts">
                {calibration.before.of || calibration.after?.of
                  ? [
                      fill(t("self_improvement.folio.calibration_before"), { ...calibration.before, band: calibration.band }),
                      calibration.after ? fill(t("self_improvement.folio.calibration_after"), calibration.after) : "",
                    ]
                      .filter(Boolean)
                      .join(" · ")
                  : t("self_improvement.folio.calibration_none")}
              </Line>
              <Line>{t("self_improvement.folio.calibration_note")}</Line>
            </>
          }
        />
        <Row
          testId="si-folio-log"
          title={t("self_improvement.folio.log_title")}
          sub={
            <Line>
              {[
                fill(t("self_improvement.folio.log"), { decisions: rules.log.decisions, lot: rules.log.lot }),
                rules.last_round_ms
                  ? fill(t("self_improvement.folio.round_last"), { when: relativeTime(rules.last_round_ms, locale, now) })
                  : t("self_improvement.folio.round_none"),
              ].join(" · ")}
            </Line>
          }
        />
      </ul>
    </Section>
  );
}
