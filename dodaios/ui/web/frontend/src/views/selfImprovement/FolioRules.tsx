/**
 * Folio's own rules on the Self-improvement page, as a plain list: the rules in effect
 * against the fixed rule first, then every value of them that waits, is on trial, is kept
 * or rests, the newest first; six rows, the rest behind "View all". A row is a state icon,
 * a title on one line and one quiet line of facts ending in the time; it opens its detail
 * over the list. The rules' row opens their counts and the decision log; a value's row
 * opens its change's case file, where it can be taken back and locked. Folio's values are
 * listed here only, never again under "In effect" or "Waiting to be measured".
 *
 * The section shows only when there is something to tell: a value of Folio's rules that
 * waits, is in effect or rests.
 */
import { useState, type ReactNode } from "react";
import { Circle, CircleAlert, CircleCheck, CircleDashed, CirclePause, FlaskConical, Hourglass, ShieldAlert, X, type LucideIcon } from "lucide-react";
import { fill, useT } from "@/i18n";
import type { FolioMeasure, FolioRuleChange, FolioRules } from "@/lib/selfImprovementApi";
import { cn } from "@/lib/utils";
import { TextLink } from "../folio/parts";
import { Section } from "../selfBuild/List";
import { relativeTime } from "../selfBuild/shared";
import { LockMark } from "./LockControl";
import { folioCertainty, folioCounts, folioGuard, folioRest, folioTitle, folioValue, guardFell } from "./folioRules";
import { wordFor } from "./words";

const LIST = "divide-y divide-border overflow-hidden rounded-md border border-border bg-card";
/** Rows a section shows before "View all". */
export const SECTION_HEAD = 6;

/** What the page selects to open the rules' own detail (a change opens by its id). */
export const FOLIO_RULES_ID = "folio-rules";

type T = (key: string) => string;

/** Glyph and tone together: a state is never told by colour alone. */
const ICONS: Record<string, { icon: LucideIcon; tone: string }> = {
  fixed: { icon: Circle, tone: "text-muted-foreground" },
  unmeasured: { icon: Hourglass, tone: "text-muted-foreground" },
  too_few: { icon: Hourglass, tone: "text-muted-foreground" },
  unclear: { icon: CircleDashed, tone: "text-warning" },
  better: { icon: CircleCheck, tone: "text-success" },
  worse: { icon: CircleAlert, tone: "text-destructive" },
  guard: { icon: ShieldAlert, tone: "text-destructive" },
  stopped: { icon: CirclePause, tone: "text-muted-foreground" },
  proposed: { icon: Hourglass, tone: "text-muted-foreground" },
  trial: { icon: FlaskConical, tone: "text-warning" },
  live: { icon: CircleCheck, tone: "text-success" },
  resting: { icon: CirclePause, tone: "text-muted-foreground" },
};

function StateIcon({ state }: { state: string }) {
  const { icon: Icon, tone } = ICONS[state] ?? ICONS.fixed;
  return <Icon aria-hidden strokeWidth={1.75} className={cn("mt-[3px] h-4 w-4 shrink-0", tone)} />;
}

/** Is there anything to tell about Folio's rules? A value of them that waits, is in effect or rests. */
export function showsFolioRules(rules: FolioRules | null | undefined): rules is FolioRules {
  return Boolean(rules && (rules.changes.length > 0 || (rules.resting?.length ?? 0) > 0 || rules.learned_differs));
}

/**
 * Where the rules in effect stand: the fixed rule, Folio not running (nothing measures
 * them), not measured yet, the guardrail fell, too few decisions to tell, or where the
 * range lies.
 */
export function rulesState(rules: FolioRules): string {
  const measure = rules.measure;
  if (!rules.learned_differs) return "fixed";
  if (rules.running === false) return "stopped";
  if (!measure) return "unmeasured";
  if (guardFell(measure)) return "guard";
  if (measure.too_few) return "too_few";
  if (!measure.certain) return "unclear";
  return measure.low > 0 ? "better" : "worse";
}

/** The facts of the rules' row, without the time: where they stand first, so a narrow row cuts the counts, never that. */
export function rulesFacts(t: T, rules: FolioRules): string[] {
  const state = rulesState(rules);
  if (state === "fixed") return [t("self_improvement.folio.fixed_short"), fill(t("self_improvement.folio.log"), rules.log)];
  if (state === "stopped") return [t("self_improvement.folio.not_running")];
  if (state === "unmeasured") return [t("self_improvement.folio.unmeasured")];
  const measure = rules.measure as FolioMeasure;
  if (state === "guard") return [fill(t("self_improvement.folio.guard_short"), { ...measure.mastered })];
  return [folioCertainty(t, measure, measure.low, measure.high), folioCounts(t, measure)].filter(Boolean);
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
  const [whole, setWhole] = useState(false);
  const state = rulesState(rules);
  // The newest first: a value that just moved is the one a person looks for.
  const changes = [...rules.changes].sort((a, b) => b.since_ms - a.since_ms);
  const round = rules.last_round_ms ? relativeTime(rules.last_round_ms, locale, now) : t("self_improvement.folio.round_none");
  // The rules' row stands first and counts as one of the six.
  const open = whole || changes.slice(SECTION_HEAD - 1).some((c) => c.id === selectedId);
  const shown = open ? changes : changes.slice(0, SECTION_HEAD - 1);
  const more = changes.length + 1 > SECTION_HEAD && (
    <TextLink aria-expanded={open} onClick={() => setWhole(!open)} data-testid="si-folio-view-all">
      {t(open ? "self_improvement.folio.view_fewer" : "self_improvement.folio.view_all")}
    </TextLink>
  );
  return (
    <Section id="si-folio" title={t("self_improvement.folio.title")} aside={more || undefined}>
      <ul className={LIST}>
        <FolioRow
          testId="si-folio-measure"
          state={state}
          title={t("self_improvement.folio.measure_title")}
          meta={<Meta testId="si-folio-measure-meta" facts={rulesFacts(t, rules)} when={round} />}
          selected={selectedId === FOLIO_RULES_ID}
          onOpen={() => onSelect(FOLIO_RULES_ID)}
        />
        {shown.map((change) => {
          const look = changeState(change);
          const word = look === "resting" ? t("self_improvement.folio.rests_short") : wordFor(t, "state_word", String(change.state));
          return (
            <FolioRow
              key={change.id}
              testId="si-folio-change"
              data={{ "change-id": change.id, name: change.target, locked: change.locked ? "true" : undefined }}
              state={look}
              title={folioTitle(t, change.target)}
              meta={
                <Meta
                  testId="si-folio-change-meta"
                  facts={[word, folioValue(t, change.after ?? change.default, locale)]}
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

/** The rules' own detail: their counts against the fixed rule, and the decision log. */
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
  const guard = state === "guard" ? folioGuard(t, measure ?? undefined) : "";
  const where = measure && state !== "guard" ? folioCertainty(t, measure, measure.low, measure.high) : "";
  const round = rules.last_round_ms
    ? fill(t("self_improvement.folio.round_last"), { when: relativeTime(rules.last_round_ms, locale, now) })
    : t("self_improvement.folio.round_none");
  let against: ReactNode;
  if (state === "fixed") {
    against = (
      <p className="text-base text-foreground" data-testid="si-folio-fixed">
        {t("self_improvement.folio.fixed_in_effect")}
      </p>
    );
  } else if (!measure) {
    against = (
      <p className="text-base text-foreground" data-testid="si-folio-unmeasured">
        {t(state === "stopped" ? "self_improvement.folio.not_running" : "self_improvement.folio.unmeasured")}
      </p>
    );
  } else {
    against = (
      <>
        <p className="text-base tabular-nums text-foreground" data-testid="si-folio-counts">
          {folioCounts(t, measure)}
        </p>
        {where && <p className="text-sm text-muted-foreground">{where}</p>}
        {guard && (
          <p className="text-sm text-foreground" data-testid="si-folio-guard">
            {guard}
          </p>
        )}
      </>
    );
  }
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
            {against}
          </Field>
          <Field label={t("self_improvement.folio.log_title")} testId="si-folio-log">
            <p className="text-base tabular-nums text-foreground">{fill(t("self_improvement.folio.log"), rules.log)}</p>
            <p className="text-sm text-muted-foreground">{round}</p>
          </Field>
          {(rules.resting?.length ?? 0) > 0 && (
            <Field label={t("self_improvement.folio.field_resting")} testId="si-folio-resting">
              {rules.resting?.map((entry) => (
                <div key={entry.name} data-testid="si-folio-resting-entry">
                  <p className="text-base text-foreground">{folioTitle(t, entry.name)}</p>
                  <p className="text-sm leading-relaxed text-muted-foreground">{folioRest(t, entry, locale)}</p>
                </div>
              ))}
            </Field>
          )}
        </dl>
      </div>
    </article>
  );
}
