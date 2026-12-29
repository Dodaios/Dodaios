/**
 * Folio's own rules on the Self-improvement page, as a plain list: the rules in effect
 * against the fixed rule first, then every value of them that waits, is on trial, is kept
 * or rests, the newest first. A row is a state icon, a title on one line and one quiet
 * line of facts ending in the time; it opens its detail over the list. The rules' row
 * opens their counts, the calibration and the decision log; a value's row opens its
 * change's case file, where it can be taken back and locked. Folio's values are listed
 * here only, never again under "In effect" or "Waiting to be measured".
 *
 * The section shows only when there is something to tell: a value of Folio's rules, or a
 * decision drawn by lot the learner could learn from.
 */
import type { ReactNode } from "react";
import { Circle, CircleAlert, CircleCheck, CircleDashed, CirclePause, FlaskConical, Hourglass, ShieldAlert, X, type LucideIcon } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioRuleChange, FolioRules } from "@/lib/selfImprovementApi";
import { cn } from "@/lib/utils";
import { Section } from "../selfBuild/List";
import { relativeTime } from "../selfBuild/shared";
import { LockMark } from "./LockControl";
import { folioCertainty, folioCounts, folioGuard, folioTitle, folioValue, guardFell } from "./folioRules";
import { fmtValue, wordFor } from "./words";

const LIST = "divide-y divide-border overflow-hidden rounded-md border border-border bg-card";

/** What the page selects to open the rules' own detail (a change opens by its id). */
export const FOLIO_RULES_ID = "folio-rules";

type T = (key: string) => string;

/** Glyph and tone together: a state is never told by colour alone. */
const ICONS: Record<string, { icon: LucideIcon; tone: string }> = {
  fixed: { icon: Circle, tone: "text-muted-foreground" },
  too_few: { icon: Hourglass, tone: "text-muted-foreground" },
  unclear: { icon: CircleDashed, tone: "text-warning" },
  better: { icon: CircleCheck, tone: "text-success" },
  worse: { icon: CircleAlert, tone: "text-destructive" },
  guard: { icon: ShieldAlert, tone: "text-destructive" },
  proposed: { icon: Hourglass, tone: "text-muted-foreground" },
  trial: { icon: FlaskConical, tone: "text-warning" },
  live: { icon: CircleCheck, tone: "text-success" },
  resting: { icon: CirclePause, tone: "text-muted-foreground" },
};

function StateIcon({ state }: { state: string }) {
  const { icon: Icon, tone } = ICONS[state] ?? ICONS.fixed;
  return <Icon aria-hidden strokeWidth={1.75} className={cn("mt-[3px] h-4 w-4 shrink-0", tone)} />;
}

/** Is there anything to tell about Folio's rules? A value of them, or a decision drawn by lot. */
export function showsFolioRules(rules: FolioRules | null | undefined): rules is FolioRules {
  return Boolean(rules && (rules.changes.length > 0 || (rules.resting?.length ?? 0) > 0 || rules.log.lot > 0));
}

/**
 * Where the rules in effect stand: the fixed rule, too few decisions to tell, the
 * guardrail fell (turned down whatever the counts say), or where the range lies.
 */
export function rulesState(rules: FolioRules): string {
  const measure = rules.measure;
  if (!measure.learned_differs) return "fixed";
  if (guardFell(measure)) return "guard";
  if (measure.too_few) return "too_few";
  if (!measure.certain) return "unclear";
  return measure.low > 0 ? "better" : "worse";
}

/** The facts of the rules' row, without the time: one of them names where they stand. */
export function rulesFacts(t: T, rules: FolioRules): string[] {
  const measure = rules.measure;
  const state = rulesState(rules);
  if (state === "fixed") {
    return [t("self_improvement.folio.fixed_short"), fill(t("self_improvement.folio.log"), rules.log)];
  }
  if (state === "guard") {
    return [fill(t("self_improvement.folio.guard_short"), { ...measure.mastered })];
  }
  const where = folioCertainty(t, measure, measure.low, measure.high);
  return [folioCounts(t, measure), where].filter(Boolean);
}

/** A value's state on this list: resting when it has no effect, else its change's state. */
function changeState(change: FolioRuleChange): string {
  return change.rests ? "resting" : String(change.state);
}

/** Facts first, the time last and never cut: a long fact gives way, the time does not. */
function Meta({ facts, when, testId }: { facts: string[]; when: string; testId: string }) {
  return (
    <span data-testid={testId} className="mt-0.5 flex min-w-0 text-meta text-muted-foreground">
      <span className="truncate">{facts.join(" · ")}</span>
      {when && <span className="shrink-0 whitespace-pre">{facts.length ? ` · ${when}` : when}</span>}
    </span>
  );
}

function FolioRow({
  state,
  title,
  meta,
  mark,
  selected,
  onOpen,
  testId,
  data,
}: {
  state: string;
  title: string;
  meta: ReactNode;
  mark?: ReactNode;
  selected: boolean;
  onOpen: () => void;
  testId: string;
  data?: Record<string, string | undefined>;
}) {
  const attrs = Object.fromEntries(Object.entries(data ?? {}).map(([k, v]) => [`data-${k}`, v]));
  return (
    <li>
      <button
        type="button"
        data-testid={testId}
        data-state={state}
        data-selected={selected || undefined}
        aria-haspopup="dialog"
        aria-pressed={selected}
        onClick={onOpen}
        {...attrs}
        className={cn(
          "flex w-full items-start gap-3 px-4 py-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
          selected ? "bg-secondary" : "hover:bg-secondary/60",
        )}
      >
        <StateIcon state={state} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[15px] font-semibold leading-snug text-foreground-strong">{title}</span>
          {meta}
        </span>
        {mark && <span className="mt-[3px] flex shrink-0 items-center text-muted-foreground">{mark}</span>}
      </button>
    </li>
  );
}

export function FolioRulesSection({
  rules,
  locale,
  now,
  selectedId,
  onSelect,
}: {
  rules: FolioRules;
  locale: string;
  now: number;
  selectedId: string | null;
  /** Open a detail: :data:`FOLIO_RULES_ID` for the rules, else a change's id. */
  onSelect: (id: string) => void;
}) {
  const t = useT();
  const state = rulesState(rules);
  // The newest first: a value that just moved is the one a person looks for.
  const changes = [...rules.changes].sort((a, b) => b.since_ms - a.since_ms);
  const inEffect = changes.filter((c) => c.state === "trial" || c.state === "live").length;
  const round = rules.last_round_ms ? relativeTime(rules.last_round_ms, locale, now) : t("self_improvement.folio.round_none");
  return (
    <Section id="si-folio" title={t("self_improvement.folio.title")} count={inEffect || undefined}>
      <ul className={LIST}>
        <FolioRow
          testId="si-folio-measure"
          state={state}
          title={t("self_improvement.folio.measure_title")}
          meta={<Meta testId="si-folio-measure-meta" facts={rulesFacts(t, rules)} when={round} />}
          selected={selectedId === FOLIO_RULES_ID}
          onOpen={() => onSelect(FOLIO_RULES_ID)}
        />
        {changes.map((change) => {
          const shown = changeState(change);
          const word = shown === "resting" ? t("self_improvement.folio.rests_short") : wordFor(t, "state_word", String(change.state));
          return (
            <FolioRow
              key={change.id}
              testId="si-folio-change"
              data={{ "change-id": change.id, name: change.target, locked: change.locked ? "true" : undefined }}
              state={shown}
              title={folioTitle(t, change.target)}
              meta={
                <Meta
                  testId="si-folio-change-meta"
                  facts={[folioValue(t, change.after ?? change.default, locale), word]}
                  when={relativeTime(change.since_ms, locale, now)}
                />
              }
              mark={change.locked ? <LockMark /> : undefined}
              selected={selectedId === change.id}
              onOpen={() => onSelect(change.id)}
            />
          );
        })}
      </ul>
    </Section>
  );
}

function Field({ label, children, testId }: { label: string; children: ReactNode; testId?: string }) {
  return (
    <div data-testid={testId}>
      <dt className="mb-1.5 text-sm font-medium text-muted-foreground">{label}</dt>
      <dd className="space-y-1">{children}</dd>
    </div>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <p className="text-sm text-muted-foreground">{children}</p>;
}

/** The calibration in counts: before the first learned value and since, "x of n". */
export function calibrationWords(t: T, rules: FolioRules, locale: string): string {
  const found = rules.calibration;
  if (!found.before.of && !found.after?.of) return t("self_improvement.folio.calibration_none");
  return [
    fill(t("self_improvement.folio.calibration_before"), { ...found.before, band: fmtValue(found.close, locale) }),
    found.after ? fill(t("self_improvement.folio.calibration_after"), found.after) : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** The rules' own detail: their counts against the fixed rule, the calibration, the log. */
export function FolioRulesDetail({
  rules,
  locale,
  now,
  onClose,
}: {
  rules: FolioRules;
  locale: string;
  now: number;
  onClose: () => void;
}) {
  const t = useT();
  const measure = rules.measure;
  const state = rulesState(rules);
  const guard = measure.learned_differs ? folioGuard(t, measure) : "";
  const where = measure.learned_differs && !guard ? folioCertainty(t, measure, measure.low, measure.high) : "";
  const round = rules.last_round_ms
    ? fill(t("self_improvement.folio.round_last"), { when: relativeTime(rules.last_round_ms, locale, now) })
    : t("self_improvement.folio.round_none");
  return (
    <article data-testid="si-folio-detail" data-state={state} className="flex min-h-0 flex-col rounded-md border border-border bg-card">
      <header className="border-b border-border px-6 pb-5 pt-5">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <span>{t("self_improvement.folio.title")}</span>
          <button
            type="button"
            onClick={onClose}
            aria-label={t("self_improvement.detail.close")}
            className="ml-auto rounded-sm p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="h-4 w-4" aria-hidden />
          </button>
        </div>
        <h2 className="mt-3 font-display text-xl leading-snug text-foreground-strong">{t("self_improvement.folio.measure_title")}</h2>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
        <dl className="space-y-6">
          <Field label={t("self_improvement.folio.field_measure")} testId="si-folio-detail-measure">
            {measure.learned_differs ? (
              <>
                <p className="text-base tabular-nums text-foreground" data-testid="si-folio-counts">
                  {folioCounts(t, measure)}
                </p>
                {where && <Quiet>{where}</Quiet>}
                {guard && (
                  <p className="text-sm text-foreground" data-testid="si-folio-guard">
                    {guard}
                  </p>
                )}
              </>
            ) : (
              <p className="text-base text-foreground" data-testid="si-folio-fixed">
                {t("self_improvement.folio.fixed_in_effect")}
              </p>
            )}
          </Field>
          <Field label={t("self_improvement.folio.calibration_title")} testId="si-folio-calibration">
            <p className="text-base tabular-nums text-foreground" data-testid="si-folio-calibration-counts">
              {calibrationWords(t, rules, locale)}
            </p>
            <Quiet>{t("self_improvement.folio.calibration_note")}</Quiet>
          </Field>
          <Field label={t("self_improvement.folio.log_title")} testId="si-folio-log">
            <p className="text-base tabular-nums text-foreground">{fill(t("self_improvement.folio.log"), rules.log)}</p>
            <Quiet>{round}</Quiet>
          </Field>
          {(rules.resting?.length ?? 0) > 0 && (
            <Field label={t("self_improvement.folio.field_resting")} testId="si-folio-resting">
              {rules.resting?.map((entry) => (
                <div key={entry.name}>
                  <p className="text-base text-foreground">{folioTitle(t, entry.name)}</p>
                  <p className="font-mono text-xs leading-relaxed text-muted-foreground">{entry.why}</p>
                </div>
              ))}
              <Quiet>{t("self_improvement.folio.rests")}</Quiet>
            </Field>
          )}
        </dl>
      </div>
    </article>
  );
}
