/**
 * Runs: work the loop is building, and work that waits for the person.
 *
 * In work, a run shows where it stands in the loop (Observe, Hypothesize,
 * Experiment, Verify, Learn), its journal as dated ink lines (a nudge and an
 * answer show that the assistant kept the coding agent going), a stop, and the
 * way into the agent's own thread. For review, a run shows what was done, the
 * test result, the changed files, the critic's verdict, and either the pull
 * request or, for a project that is not on GitHub, the diff itself, with
 * approve, request changes and reject.
 */
import { useId, useState } from "react";
import { fill, useT } from "@/i18n";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import type { FolioActions } from "@/hooks/useFolio";
import { LOOP_STEPS, folioApi, loopDone, loopStep, type FolioJournalLine, type FolioRun } from "@/lib/folioApi";
import { relativeTime } from "@/views/selfBuild/shared";
import { DiffInlay } from "./DiffInlay";
import { NudgeIcon, OutIcon, StepIcon, WaxSeal } from "./ink";
import { inkTime, word } from "./words";

/** The loop's five steps as chips; the one the run is in is inked in. */
export function LoopStrip({ stage }: { stage: string }) {
  const t = useT();
  const current = LOOP_STEPS.indexOf(loopStep(stage));
  const done = loopDone(stage);
  return (
    <ol className="folio-loop" data-testid="folio-loop" aria-label={t("folio.loop.title")}>
      {LOOP_STEPS.map((step, index) => {
        const state = done || index < current ? "done" : index === current ? "now" : "ahead";
        return (
          <li
            key={step}
            className="folio-loop__step"
            data-step={step}
            data-state={state}
            aria-current={state === "now" ? "step" : undefined}
          >
            <StepIcon step={step} />
            {t(`folio.loop.${step}`)}
          </li>
        );
      })}
    </ol>
  );
}

/** Lines of the journal shown before the person asks for the earlier ones. */
const JOURNAL_TAIL = 6;

export function Journal({ lines, locale }: { lines: FolioJournalLine[]; locale: string }) {
  const t = useT();
  const [all, setAll] = useState(false);
  if (lines.length === 0) return <p className="folio-quiet">{t("folio.journal.empty")}</p>;
  const ordered = [...lines].sort((a, b) => a.ts_ms - b.ts_ms);
  const hidden = all ? 0 : Math.max(0, ordered.length - JOURNAL_TAIL);
  return (
    <div className="folio-journal" data-testid="folio-journal">
      {hidden > 0 && (
        <button type="button" onClick={() => setAll(true)} className="folio-link" data-testid="folio-journal-older">
          {fill(t("folio.journal.older"), { n: hidden })}
        </button>
      )}
      <ol>
        {ordered.slice(hidden).map((line, index) => (
          <li key={`${line.ts_ms}-${index}`} className="folio-journal__line" data-kind={line.kind}>
            <time dateTime={new Date(line.ts_ms).toISOString()} className="folio-journal__time">
              {inkTime(line.ts_ms, locale)}
            </time>
            <span className="folio-journal__text">
              {line.kind !== "stage" && line.kind !== "note" && (
                <span className="folio-journal__kind">
                  {line.kind === "nudge" && <NudgeIcon />}
                  {word(t, "journal.kind", line.kind)}
                </span>
              )}
              {line.text}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function ThreadLink({ thread }: { thread: string }) {
  const t = useT();
  if (!thread) return null;
  return (
    <button
      type="button"
      onClick={() => openCodingThread(thread)}
      title={t("folio.run.thread_title")}
      data-testid="folio-open-thread"
      className="folio-link"
    >
      {t("folio.run.thread")}
      <OutIcon />
    </button>
  );
}

export function RunInWork({
  run,
  title,
  actions,
  locale,
}: {
  run: FolioRun;
  title: string;
  actions: FolioActions;
  locale: string;
}) {
  const t = useT();
  const stopKey = `stop:${run.id}`;
  const error = actions.error(stopKey);
  return (
    <li className="folio-run" data-testid="folio-run-building" data-run={run.id} data-stage={run.stage}>
      <h4 className="folio-script folio-run__title">{title || run.branch}</h4>
      <LoopStrip stage={run.stage} />
      <p className="folio-run__stage" data-testid="folio-run-stage">
        {word(t, "stage", run.stage)}
      </p>
      <p className="folio-run__facts">
        {run.provider && <span>{fill(t("folio.run.provider"), { provider: run.provider })}</span>}
        {run.branch && (
          <span>
            {t("folio.run.branch")} <span className="folio-mono">{run.branch}</span>
          </span>
        )}
        {run.started_ms > 0 && (
          <span title={new Date(run.started_ms).toLocaleString(locale)}>
            {fill(t("folio.run.started"), { when: relativeTime(run.started_ms, locale) })}
          </span>
        )}
        {run.nudges > 0 && <span data-testid="folio-run-nudges">{fill(t("folio.run.nudges"), { n: run.nudges })}</span>}
      </p>
      <p className="folio-label">{t("folio.journal.title")}</p>
      <Journal lines={run.journal} locale={locale} />
      <div className="folio-row folio-run__foot">
        <button
          type="button"
          disabled={actions.busy(stopKey)}
          data-testid="folio-stop"
          onClick={() => void actions.run(stopKey, () => folioApi.stop(run.id))}
          className="folio-ink-button"
        >
          {t("folio.run.stop")}
        </button>
        <ThreadLink thread={run.thread} />
      </div>
      {error && (
        <p role="alert" className="folio-error">
          {error}
        </p>
      )}
    </li>
  );
}

export function RunForReview({
  run,
  title,
  actions,
  locale,
}: {
  run: FolioRun;
  title: string;
  actions: FolioActions;
  locale: string;
}) {
  const t = useT();
  const [panel, setPanel] = useState<"none" | "changes" | "reject">("none");
  const [order, setOrder] = useState("");
  const orderId = useId();
  const keys = { approve: `approve:${run.id}`, changes: `changes:${run.id}`, reject: `reject:${run.id}` };
  const busy = actions.busy(keys.approve) || actions.busy(keys.changes) || actions.busy(keys.reject);
  const error = actions.error(keys.approve) || actions.error(keys.changes) || actions.error(keys.reject);
  const local = run.host === "local";
  const link = run.pr && /^https?:\/\//.test(run.pr.url) ? run.pr.url : "";

  const sendChanges = async () => {
    if (!order.trim()) return;
    const done = await actions.run(keys.changes, () => folioApi.requestChanges(run.id, order.trim()));
    if (done) {
      setOrder("");
      setPanel("none");
    }
  };

  return (
    <li className="folio-run folio-run--review" data-testid="folio-run-review" data-run={run.id} data-host={run.host}>
      <h4 className="folio-script folio-run__title">{title || run.branch}</h4>

      {run.pr ? (
        <p className="folio-run__pr" data-testid="folio-pr">
          {link ? (
            <a href={link} target="_blank" rel="noreferrer" className="folio-link">
              {fill(t("folio.pr.link"), { number: run.pr.number })}
              <OutIcon />
            </a>
          ) : (
            <span>{fill(t("folio.pr.link"), { number: run.pr.number })}</span>
          )}
          <span className="folio-chip" data-testid="folio-pr-draft">
            {t(run.pr.draft ? "folio.pr.draft" : "folio.pr.ready")}
          </span>
          {run.pr.checks && <span className="folio-quiet">{fill(t("folio.pr.checks"), { checks: word(t, "pr.check", run.pr.checks) })}</span>}
        </p>
      ) : (
        local && (
          <p className="folio-run__pr" data-testid="folio-local-note">
            {t("folio.local.note")} <span className="folio-mono">{run.branch}</span>
          </p>
        )
      )}

      {run.summary && (
        <div className="folio-run__part">
          <p className="folio-label">{t("folio.review.summary")}</p>
          <p className="folio-run__summary">{run.summary}</p>
        </div>
      )}

      <div className="folio-run__part">
        <p className="folio-label">{t("folio.review.tests")}</p>
        <p data-testid="folio-tests">{run.tests || t("folio.review.tests_none")}</p>
      </div>

      <div className="folio-run__part" data-testid="folio-critic" data-verdict={run.critic.verdict || "none"}>
        <p className="folio-label">{t("folio.critic.title")}</p>
        {run.critic.verdict === "pass" && (
          <p className="folio-verified">
            <WaxSeal state="sealed" tone="green" size={24} />
            {t("folio.critic.pass")}
          </p>
        )}
        {run.critic.verdict === "object" && <p className="folio-red">{t("folio.critic.object")}</p>}
        {run.critic.verdict === "" && <p className="folio-quiet">{t("folio.critic.none")}</p>}
        {run.critic.findings.length > 0 && (
          <ul className={run.critic.verdict === "object" ? "folio-findings folio-red" : "folio-findings"}>
            {run.critic.findings.map((finding, index) => (
              <li key={`${finding}-${index}`}>{finding}</li>
            ))}
          </ul>
        )}
      </div>

      {local ? (
        <div className="folio-run__part">
          <p className="folio-label">{t("folio.diff.title")}</p>
          <DiffInlay run={run.id} />
        </div>
      ) : (
        run.changed.length > 0 && (
          <div className="folio-run__part">
            <p className="folio-label">{fill(t("folio.review.changed"), { n: run.changed.length })}</p>
            <ul className="folio-files" data-testid="folio-changed">
              {run.changed.map((path) => (
                <li key={path} className="folio-mono">
                  {path}
                </li>
              ))}
            </ul>
          </div>
        )
      )}

      {run.journal.length > 0 && (
        <details className="folio-run__part folio-details">
          <summary className="folio-link">{t("folio.journal.title")}</summary>
          <Journal lines={run.journal} locale={locale} />
        </details>
      )}

      <div className="folio-row folio-run__foot">
        <button
          type="button"
          disabled={busy}
          data-testid="folio-approve"
          onClick={() => void actions.run(keys.approve, () => folioApi.approve(run.id))}
          className="folio-wax-button"
        >
          <WaxSeal state="open" size={20} />
          {t(local ? "folio.review.approve_local" : "folio.review.approve")}
        </button>
        <button
          type="button"
          disabled={busy}
          aria-expanded={panel === "changes"}
          data-testid="folio-changes-open"
          onClick={() => setPanel(panel === "changes" ? "none" : "changes")}
          className="folio-ink-button"
        >
          {t("folio.review.changes")}
        </button>
        <button
          type="button"
          disabled={busy}
          aria-expanded={panel === "reject"}
          data-testid="folio-reject-open"
          onClick={() => setPanel(panel === "reject" ? "none" : "reject")}
          className="folio-ink-button folio-ink-button--red"
        >
          {t("folio.review.reject")}
        </button>
        <ThreadLink thread={run.thread} />
      </div>

      {panel === "changes" && (
        <form
          className="folio-idea"
          data-testid="folio-changes-form"
          onSubmit={(event) => {
            event.preventDefault();
            void sendChanges();
          }}
        >
          <label htmlFor={orderId} className="folio-label">
            {t("folio.review.changes_label")}
          </label>
          <textarea
            id={orderId}
            value={order}
            rows={3}
            autoFocus
            data-testid="folio-changes-text"
            onChange={(event) => setOrder(event.target.value)}
            className="folio-field folio-field--area"
          />
          <div className="folio-row">
            <button type="submit" disabled={busy || !order.trim()} data-testid="folio-changes-send" className="folio-wax-button">
              {t("folio.review.changes_send")}
            </button>
          </div>
        </form>
      )}

      {panel === "reject" && (
        <div className="folio-confirm" data-testid="folio-reject-confirm">
          <p>{t(local ? "folio.review.reject_confirm_local" : "folio.review.reject_confirm")}</p>
          <div className="folio-row">
            <button
              type="button"
              disabled={busy}
              data-testid="folio-reject"
              onClick={() => void actions.run(keys.reject, () => folioApi.reject(run.id))}
              className="folio-ink-button folio-ink-button--red"
            >
              <WaxSeal state="broken" size={20} />
              {t("folio.review.reject_yes")}
            </button>
            <button type="button" onClick={() => setPanel("none")} className="folio-ink-button">
              {t("folio.review.keep")}
            </button>
          </div>
        </div>
      )}

      {error && (
        <p role="alert" className="folio-error">
          {error}
        </p>
      )}
    </li>
  );
}
