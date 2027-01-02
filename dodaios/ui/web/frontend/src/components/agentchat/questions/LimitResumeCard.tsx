import { useState } from "react";
import { ArrowLeft, CircleAlert } from "lucide-react";
import { fill, useT, useUiLanguage } from "@/i18n";
import {
  decideLimitResume,
  previewLimitResume,
  type LimitResumeDecision,
  type LimitResumePickerRow,
  type LimitResumePreview,
} from "@/lib/limitResumeApi";
import { useAgentChatApi } from "../AgentChatStoreContext";
import type { QuestionState } from "../reduce";
import type { useAskerLook } from "./askerLook";
import "./questionCard.css";

/**
 * The two-step limit card (limit-resume-provider-picker, tasks P6): step 1
 * picks the provider seat from the `limit_resume.picker` block, step 2 asks
 * the backend for a fresh read (`/limit-resume/preview`) and offers that
 * account's models. ONE decision goes back through `/limit-resume/decision`
 * (ADR-0002); a card without the picker block never reaches this component —
 * the generic question card answers it instead.
 *
 * A Devin thread's card also carries the auto-retry (devin-queue-auto-retry,
 * task D8): while it runs the card shows its progress — tries, next try,
 * queue state, the credit warning — and a "Stop retrying" choice.
 */

type Step =
  | { kind: "providers" }
  | { kind: "models"; provider: string; accountId: string; preview: LimitResumePreview | null; loading: boolean };

/** "17 Nov, 00:00" in the reader's language; accepts ISO strings and epoch seconds. */
function whenLabel(raw: string | number | null | undefined, locale: string): string {
  if (raw === null || raw === undefined || raw === "") return "";
  const date = typeof raw === "number" ? new Date(raw * 1000) : new Date(raw);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat(locale, {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  }).format(date);
}

function WindowMeta({ label, window, locale, t }: {
  label: string;
  window: { left_pct: number; resets_at: string | null; severity: string } | null;
  locale: string;
  t: (key: string) => string;
}) {
  if (!window) return null;
  const when = whenLabel(window.resets_at, locale);
  const pct = fill(t("limit_resume.left"), { pct: window.left_pct });
  return (
    <span className="qc-lr-window" data-severity={window.severity}>
      <span className="qc-lr-window-name">{label}</span>
      <span className="qc-lr-window-pct">{pct}</span>
      {when ? <span className="qc-lr-window-when">{fill(t("limit_resume.resets"), { when })}</span> : null}
    </span>
  );
}

function ProviderRow({ row, otherAccount, locale, t, onPick, disabled }: {
  row: LimitResumePickerRow;
  otherAccount: { account_id: string; account_label: string } | null;
  locale: string;
  t: (key: string) => string;
  onPick: (provider: string, accountId: string) => void;
  disabled: boolean;
}) {
  const spentProvider = row.spent && !row.pickable;
  const meta = [
    row.account_label,
    row.extra_accounts > 0 ? fill(t("limit_resume.account_more"), { count: row.extra_accounts }) : "",
    row.billing !== "plan" ? t(`limit_resume.billing_${row.billing}`) : "",
  ].filter(Boolean).join(" · ");
  return (
    <div className="qc-lr-provider">
      <button
        type="button"
        className="qc-row"
        data-qc-row
        aria-pressed={false}
        disabled={disabled || !row.pickable}
        onClick={() => onPick(row.provider, row.account_id)}
      >
        <span className="qc-keycap" aria-hidden>{row.current ? "•" : ""}</span>
        <span className="qc-row-body">
          <span className="qc-label">
            {row.label}
            {row.current ? <span className="qc-tag">{t("limit_resume.current")}</span> : null}
            {spentProvider ? <span className="qc-tag">{t("limit_resume.spent")}</span> : null}
          </span>
          <span className="qc-desc">{meta || row.agent}</span>
          <span className="qc-lr-windows">
            <WindowMeta label={t("limit_resume.window_short")} window={row.short} locale={locale} t={t} />
            <WindowMeta label={t("limit_resume.window_weekly")} window={row.weekly} locale={locale} t={t} />
            {row.reading !== "live" && row.reading !== "unavailable"
              ? <span className="qc-lr-window"><span className="qc-lr-window-name">{t(`limit_resume.reading_${row.reading}`)}</span></span>
              : null}
          </span>
        </span>
      </button>
      {row.current && otherAccount && otherAccount.account_id !== row.account_id ? (
        <button
          type="button"
          className="qc-row qc-lr-alt"
          data-qc-row
          disabled={disabled}
          onClick={() => onPick(row.provider, otherAccount.account_id)}
        >
          <span className="qc-keycap" aria-hidden />
          <span className="qc-row-body">
            <span className="qc-label">{fill(t("limit_resume.other_account"), { label: otherAccount.account_label })}</span>
          </span>
        </button>
      ) : null}
    </div>
  );
}

export function LimitResumeCard({ question, agentName, look }: {
  question: QuestionState;
  agentName: string;
  look: ReturnType<typeof useAskerLook>;
}) {
  const t = useT();
  const locale = useUiLanguage();
  const store = useAgentChatApi();
  const lr = question.limitResume!;
  const picker = lr.picker!;
  const [step, setStep] = useState<Step>({ kind: "providers" });
  const [sending, setSending] = useState<string | null>(null);
  const [error, setError] = useState("");
  const titleId = question.questionId;

  const progress = lr.progress ?? null;
  const retrying = lr.retry && (!progress || (!progress.settled && !progress.stop_reason));
  const retryStopped = progress?.settled || Boolean(progress?.stop_reason);

  const sessionId = () => store.getState().activeSessionId;
  /** A typed reason's words, or the generic failure line when the key is absent. */
  const tr = (key: string, fallback: string) => {
    const value = t(key);
    return value && value !== key ? value : fallback;
  };

  const decide = async (decision: LimitResumeDecision, tag: string) => {
    const sid = sessionId();
    if (!sid || sending) return;
    setSending(tag);
    setError("");
    try {
      const out = await decideLimitResume(sid, lr.pending_id, decision);
      if (!out.ok) setError(tr(`limit_resume.reason_${out.reason || "failed"}`, t("limit_resume.decision_failed")));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(null);
    }
  };

  const pickProvider = async (provider: string, accountId: string) => {
    const sid = sessionId();
    if (!sid || sending) return;
    setSending(`preview:${provider}`);
    setError("");
    try {
      const preview = await previewLimitResume(sid, lr.pending_id, provider, accountId);
      setStep({ kind: "models", provider, accountId, preview, loading: false });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setStep({ kind: "models", provider, accountId, preview: null, loading: false });
    } finally {
      setSending(null);
    }
  };

  const when = whenLabel(lr.resets_at, locale);
  const waitLabel = when ? fill(t("limit_resume.wait"), { when }) : t("limit_resume.wait_default");

  return (
    <section
      className="qc"
      data-testid="limit-resume-card"
      data-state="open"
      aria-labelledby={titleId}
      style={look.style}
    >
      <span className="qc-sr">{agentName} {t("question_card.asks")}</span>

      <div className="qc-steps-frame">
        <div className="qc-steps">
          <div className="qc-step" data-active>
            <h3 id={titleId} className="qc-title">{t("limit_resume.pick_provider")}</h3>

            {retrying ? (
              <div className="qc-lr-retry" data-testid="limit-retry-progress" role="status">
                <p className="qc-lr-retry-line">
                  {progress && progress.tries > 0
                    ? fill(t("limit_resume.retrying"), { n: progress.tries })
                    : t("limit_resume.retry_armed")}
                  {progress?.next_try_at
                    ? ` · ${fill(t("limit_resume.retry_next"), { when: whenLabel(progress.next_try_at, locale) })}`
                    : ""}
                </p>
                {progress?.queued ? <p className="qc-desc">{t("limit_resume.retry_queued")}</p> : null}
                {progress?.credit_warning || lr.retry_state.credit_warning === true ? (
                  <p className="qc-lr-credit"><CircleAlert aria-hidden className="h-3.5 w-3.5" /> {t("limit_resume.retry_credit")}</p>
                ) : null}
                {retryStopped && progress?.stop_reason ? (
                  <p className="qc-desc">{tr(`limit_resume.retry_stopped_${progress.stop_reason}`, t("limit_resume.retry_stopped_other"))}</p>
                ) : null}
              </div>
            ) : null}

            {error ? (
              <p role="alert" className="qc-alert">
                <CircleAlert aria-hidden className="h-3.5 w-3.5 shrink-0" />
                <span>{error}</span>
              </p>
            ) : null}

            {step.kind === "providers" ? (
              <div className="qc-list">
                {picker.providers.map((row) => (
                  <ProviderRow
                    key={`${row.provider}:${row.account_id}`}
                    row={row}
                    otherAccount={picker.other_account}
                    locale={locale}
                    t={t}
                    disabled={Boolean(sending)}
                    onPick={pickProvider}
                  />
                ))}
              </div>
            ) : (
              <div className="qc-list" data-testid="limit-models">
                <button type="button" className="qc-btn qc-btn-quiet qc-lr-back" onClick={() => setStep({ kind: "providers" })}>
                  <ArrowLeft aria-hidden className="h-3.5 w-3.5" /> {t("limit_resume.back")}
                </button>
                {step.preview === null ? (
                  <p className="qc-desc">{t("limit_resume.preview_failed")}</p>
                ) : !step.preview.ok ? (
                  <p className="qc-desc">{tr(`limit_resume.reason_${step.preview.reason || "unavailable"}`, t("limit_resume.preview_failed"))}
                  </p>
                ) : (
                  <>
                    <p className="qc-desc">
                      {step.preview.provider_label}
                      {step.preview.account_label ? ` · ${step.preview.account_label}` : ""}
                    </p>
                    {(step.preview.models ?? []).map((m) => (
                      <button
                        key={m.id}
                        type="button"
                        className="qc-row"
                        data-qc-row
                        aria-pressed={false}
                        disabled={Boolean(sending) || m.limited}
                        onClick={() => void decide({ kind: "switch", provider: step.provider, model: m.id, account_id: step.accountId || step.preview?.account_id }, `switch:${m.id}`)}
                      >
                        <span className="qc-keycap" aria-hidden />
                        <span className="qc-row-body">
                          <span className="qc-label">
                            {m.label}
                            {m.suggested ? <span className="qc-tag">{t("limit_resume.suggested")}</span> : null}
                          </span>
                          <span className="qc-desc">
                            {m.limited
                              ? fill(t("limit_resume.limited_until"), { when: whenLabel(m.limited_until, locale) || "—" })
                              : tr(`limit_resume.billing_${m.billing === "included" ? "plan" : m.billing}`, m.billing)}
                          </span>
                        </span>
                      </button>
                    ))}
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      <footer className="qc-foot">
        <span className="qc-foot-end">
          {retrying ? (
            <button
              type="button"
              className="qc-btn qc-btn-soft"
              data-testid="limit-stop-retry"
              disabled={Boolean(sending)}
              onClick={() => void decide({ kind: "stop" }, "stop")}
            >
              {t("limit_resume.stop_retry")}
            </button>
          ) : null}
          <button
            type="button"
            className="qc-btn qc-btn-soft"
            disabled={Boolean(sending)}
            onClick={() => void decide({ kind: "wait" }, "wait")}
          >
            {waitLabel}
          </button>
          <button
            type="button"
            className="qc-btn qc-btn-quiet"
            disabled={Boolean(sending)}
            onClick={() => void decide({ kind: "never" }, "never")}
          >
            {t("limit_resume.never")}
          </button>
        </span>
      </footer>
    </section>
  );
}
