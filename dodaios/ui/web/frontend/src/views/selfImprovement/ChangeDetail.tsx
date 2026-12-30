/**
 * One learned change as its own case file: what the value sets, what it was
 * and is, the measurement that let it in and the one that checked it again,
 * who proposed it and why, and when. The stored reasons are the kernel's own
 * words and are shown as they are; everything else is the page's wording.
 */
import type { ReactNode } from "react";
import { Loader2, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { NOTE_SURFACE, type FolioRest, type LearnedChange, type Measurement } from "@/lib/selfImprovementApi";
import { relativeTime } from "../selfBuild/shared";
import { claimWords, isPolicy, policyProof, policySentence } from "./policy";
import { folioGuard, folioMeasuredOn, folioProof, folioRest, folioTitle, folioValue, folioValues, isFolioRule } from "./folioRules";
import { PolicyLines } from "./PolicyLines";
import { LockButton, LockMark, type LockHandle } from "./LockControl";
import { trackSentence } from "./noteTrack";
import { effectWords, lineSentence, paramAbout, paramTitle, valueWords, wordFor } from "./words";

export function ChangeDetail({
  change,
  locale,
  busy,
  onUndo,
  lock,
  onClose,
  rests = null,
}: {
  change: LearnedChange;
  /** Why the value of a change of Folio's rules has no effect in this version; null when it has one. */
  rests?: FolioRest | null;
  locale: string;
  busy: boolean;
  onUndo?: () => void;
  /** Lock or unlock it, beside Undo; absent for what cannot be locked. */
  lock?: LockHandle;
  onClose: () => void;
}) {
  const t = useT();
  // How coding agents are steered: a sentence, measured on requests, not tasks.
  const policy = isPolicy(change) ? change : null;
  const onTrial = policy?.policy.slot === "candidate";
  // A value of Folio's rules: measured on Folio's decisions drawn by lot, in counts.
  const folio = isFolioRule(change);
  const title = policy
    ? policySentence(t, policy)
    : folio
      ? folioTitle(t, change.target, change.doc)
      : lineSentence(t, change.target, change.after) || paramTitle(t, change.target, change.doc);
  const about = policy
    ? t("self_improvement.policy.about")
    : folio
      ? t("self_improvement.folio.about")
      : paramAbout(t, change.target, change.doc);
  const before = change.before ?? change.default;
  // A note it wrote for itself has words instead of values, and no measurement yet.
  const note = change.surface === NOTE_SURFACE;
  const author = wordFor(t, "author", change.author || "unknown");
  return (
    <article
      data-testid="si-change-detail"
      data-change-id={change.id}
      className="flex min-h-0 flex-col rounded-md border border-border bg-card"
    >
      <header className="border-b border-border px-6 pb-5 pt-5">
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <span>
            {wordFor(t, "state_word", change.state)}
            {change.locked && <LockMark />}
          </span>
          <span aria-hidden>·</span>
          <span title={new Date(change.since_ms).toLocaleString(locale)}>
            {fill(t("self_improvement.stack.since"), { when: relativeTime(change.since_ms, locale) })}
          </span>
          <button
            type="button"
            onClick={onClose}
            aria-label={t("self_improvement.detail.close")}
            className="ml-auto rounded-sm p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="h-4 w-4" aria-hidden />
          </button>
        </div>
        <h2 className="mt-3 font-display text-xl leading-snug text-foreground-strong">{title}</h2>
        {note ? (
          change.text?.trim() ? (
            <p className="mt-3 whitespace-pre-line text-base leading-relaxed text-foreground" data-testid="si-detail-note">
              {change.text}
            </p>
          ) : (
            <p className="mt-3 text-sm italic text-muted-foreground" data-testid="si-detail-note-gone">
              {t("self_improvement.stack.note_gone")}
            </p>
          )
        ) : policy ? (
          policy.policy.lines.length > 0 && (
            <p className="mt-3">
              <PolicyLines lines={policy.policy.lines} testId="si-detail-policy-lines" />
            </p>
          )
        ) : folio ? (
          <>
            {/* An order reads as names, a sentence long: it is set as text, a number as a figure. */}
            <p
              className={cn(
                "mt-2 font-semibold tabular-nums text-foreground-strong",
                Array.isArray(change.after) ? "text-base leading-relaxed" : "text-2xl",
              )}
              data-testid="si-detail-values"
            >
              {folioValues(t, before, change.after, locale)}
            </p>
            <p className="mt-1 text-sm tabular-nums text-muted-foreground">
              {fill(t("self_improvement.detail.shipped"), { value: folioValue(t, change.default, locale) })}
            </p>
          </>
        ) : (
          <>
            <p className="mt-2 text-2xl font-semibold tabular-nums text-foreground-strong" data-testid="si-detail-values">
              {fill(t("self_improvement.stack.values"), { before: valueWords(t, before, locale, change.target), after: valueWords(t, change.after, locale, change.target) })}
            </p>
            <p className="mt-1 text-sm tabular-nums text-muted-foreground">
              {fill(t("self_improvement.detail.shipped"), { value: valueWords(t, change.default, locale, change.target) })}
            </p>
          </>
        )}
        {(onUndo || lock) && (
          <div className="mt-5 flex flex-wrap items-center gap-2">
            {onUndo && (
              <button
                type="button"
                data-testid="si-detail-undo"
                disabled={busy}
                onClick={onUndo}
                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong px-3 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
                {t("self_improvement.stack.take_back")}
              </button>
            )}
            {lock && <LockButton lock={lock} testId="si-detail-lock" size="sheet" />}
          </div>
        )}
        {lock?.locked && (
          <p className="mt-2 text-sm text-muted-foreground" data-testid="si-detail-lock-effect">
            {t("self_improvement.locks.effect")}
          </p>
        )}
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
        <dl className="space-y-6">
          {note ? (
            <>
              <Field label={t("self_improvement.detail.measurement")}>
                <p className="text-base text-foreground" data-testid="si-detail-unmeasured">{t("self_improvement.detail.note_unmeasured")}</p>
              </Field>
              {change.track && (
                <Field label={t("self_improvement.track.title")}>
                  <div className="space-y-1">
                    <p className="text-base tabular-nums text-foreground" data-testid="si-detail-track">
                      {trackSentence(t, change.track, locale)}
                    </p>
                    <Quiet>{t("self_improvement.track.caveat")}</Quiet>
                  </div>
                </Field>
              )}
            </>
          ) : policy ? (
            <>
              <Field label={t("self_improvement.detail.what")}>
                <p className="text-base leading-relaxed text-foreground">{about}</p>
              </Field>
              {onTrial ? (
                <Field label={t("self_improvement.detail.measurement")}>
                  <p className="text-base text-foreground" data-testid="si-detail-policy-trial">
                    {fill(t("self_improvement.policy.on_trial"), { when: relativeTime(change.since_ms, locale) })}
                  </p>
                  {claimWords(t, policy.policy) && <Quiet>{claimWords(t, policy.policy)}</Quiet>}
                </Field>
              ) : (
                <>
                  <Field label={t("self_improvement.detail.admitted")}>
                    <PolicyMeasurement found={change.admitted} locale={locale} />
                  </Field>
                  <Field label={t("self_improvement.detail.checked")}>
                    <Quiet>{t("self_improvement.policy.probation")}</Quiet>
                  </Field>
                </>
              )}
            </>
          ) : folio ? (
            <>
              <Field label={t("self_improvement.detail.what")}>
                <p className="text-base leading-relaxed text-foreground">{about}</p>
              </Field>
              {change.state === "proposed" ? (
                <Field label={t("self_improvement.detail.measurement")}>
                  <p className="text-base text-foreground" data-testid="si-detail-folio-waiting">
                    {fill(t("self_improvement.folio.waiting"), { when: relativeTime(change.since_ms, locale) })}
                  </p>
                  <Quiet>{t("self_improvement.folio.claim")}</Quiet>
                </Field>
              ) : (
                <>
                  <Field label={t("self_improvement.detail.admitted")}>
                    <FolioMeasurement found={change.admitted} kind="admitted" locale={locale} />
                  </Field>
                  <Field label={t("self_improvement.detail.checked")}>
                    {change.last_check ? (
                      <FolioMeasurement found={change.last_check} kind="checked" locale={locale} />
                    ) : (
                      <Quiet>
                        {t(
                          change.state !== "trial"
                            ? "self_improvement.detail.not_checked"
                            : change.locked
                              ? "self_improvement.folio.trial_locked"
                              : "self_improvement.folio.trial",
                        )}
                      </Quiet>
                    )}
                  </Field>
                  {rests && (
                    <Field label={t("self_improvement.folio.field_resting")}>
                      <p className="text-base leading-relaxed text-foreground" data-testid="si-detail-folio-rests">
                        {folioRest(t, rests, locale)}
                      </p>
                    </Field>
                  )}
                </>
              )}
            </>
          ) : (
            <>
              {about && (
                <Field label={t("self_improvement.detail.what")}>
                  <p className="text-base leading-relaxed text-foreground">{about}</p>
                </Field>
              )}
              <Field label={t("self_improvement.detail.admitted")}>
                <MeasurementBlock found={change.admitted} kind="admitted" locale={locale} />
              </Field>
              <Field label={t("self_improvement.detail.checked")}>
                {change.last_check ? (
                  <MeasurementBlock found={change.last_check} kind="checked" locale={locale} />
                ) : (
                  <Quiet>{t("self_improvement.detail.not_checked")}</Quiet>
                )}
              </Field>
            </>
          )}
          <Field label={t("self_improvement.detail.proposed_by")}>
            <p className="text-base text-foreground">{author}</p>
            {change.reason && (
              <p className="mt-1 font-mono text-xs leading-relaxed text-muted-foreground" data-testid="si-detail-proposal">
                {change.reason}
              </p>
            )}
          </Field>
          <Field label={t("self_improvement.detail.dates")}>
            <ul className="space-y-0.5 text-sm tabular-nums text-foreground">
              {change.admitted && (
                <li>{fill(t("self_improvement.detail.date_admitted"), { date: new Date(change.admitted.ts_ms).toLocaleString(locale) })}</li>
              )}
              {/* A candidate is not in effect: it says when it was proposed. */}
              <li>
                {fill(t(change.state === "proposed" ? "self_improvement.detail.date_proposed" : "self_improvement.detail.date_since"), {
                  date: new Date(change.since_ms).toLocaleString(locale),
                })}
              </li>
              {change.last_check && (
                <li>{fill(t("self_improvement.detail.date_checked"), { date: new Date(change.last_check.ts_ms).toLocaleString(locale) })}</li>
              )}
            </ul>
            <p className="mt-1 font-mono text-xs text-muted-foreground">{change.target} · {change.id}</p>
          </Field>
        </dl>
      </div>
    </article>
  );
}

function MeasurementBlock({ found, kind, locale }: { found: Measurement | null; kind: "admitted" | "checked"; locale: string }) {
  const t = useT();
  if (!found) return <Quiet>{t("self_improvement.effect.none")}</Quiet>;
  return (
    <div className="space-y-1">
      <p className="text-base tabular-nums text-foreground">{effectWords(t, found, locale)}</p>
      <p className="text-sm text-muted-foreground">
        {fill(t(`self_improvement.detail.${kind}_on`), { n: found.n, when: relativeTime(found.ts_ms, locale) })}
      </p>
      {found.reason && (
        <p className="font-mono text-xs leading-relaxed text-muted-foreground" data-testid={`si-detail-reason-${kind}`}>
          {found.reason}
        </p>
      )}
    </div>
  );
}

/** What let a coding policy in: the two halves of its trial, and the bound the gate decided on. */
function PolicyMeasurement({ found, locale }: { found: Measurement | null; locale: string }) {
  const t = useT();
  if (!found) return <Quiet>{t("self_improvement.effect.none")}</Quiet>;
  return (
    <div className="space-y-1">
      <p className="text-base tabular-nums text-foreground" data-testid="si-detail-policy-proof">
        {policyProof(t, found, locale)}
      </p>
      <p className="text-sm text-muted-foreground">
        {fill(t("self_improvement.policy.measured_on"), {
          n: found.n,
          m: found.n_reference ?? 0,
          when: relativeTime(found.ts_ms, locale),
        })}
      </p>
      {found.reason && (
        <p className="font-mono text-xs leading-relaxed text-muted-foreground" data-testid="si-detail-reason-admitted">
          {found.reason}
        </p>
      )}
    </div>
  );
}

/** A replay of Folio's decision log: the counts, where the range lies, the guardrail when it fell. */
function FolioMeasurement({ found, kind, locale }: { found: Measurement | null; kind: "admitted" | "checked"; locale: string }) {
  const t = useT();
  if (!found) return <Quiet>{t("self_improvement.effect.none")}</Quiet>;
  const guard = folioGuard(t, found.counts);
  // Taken back without a replay (it had no effect in this version): no counts to show.
  const replayed = found.split !== "check";
  return (
    <div className="space-y-1">
      {replayed && (
        <p className="text-base tabular-nums text-foreground" data-testid={`si-detail-folio-${kind}`}>
          {folioProof(t, found)}
        </p>
      )}
      {guard && <p className="text-sm text-destructive">{guard}</p>}
      <p className="text-sm text-muted-foreground">{folioMeasuredOn(t, found, relativeTime(found.ts_ms, locale))}</p>
      {found.reason && (
        <p className="font-mono text-xs leading-relaxed text-muted-foreground" data-testid={`si-detail-reason-${kind}`}>
          {found.reason}
        </p>
      )}
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="mb-1.5 text-sm font-medium text-muted-foreground">{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <p className="text-sm text-muted-foreground">{children}</p>;
}
