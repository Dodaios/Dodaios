/**
 * Runs: work the loop is building, and work that waits for the person.
 *
 * In work, a run shows where it stands in the loop (Observe, Hypothesize,
 * Experiment, Verify, Learn), its journal as dated lines (a nudge and an
 * answer show that the assistant kept the coding agent going), a stop, and the
 * way into the agent's own thread. For review, a run shows what was done, the
 * test result, the changed files, the critic's verdict, and either the pull
 * request or, for a project that is not on GitHub, the diff itself, with
 * approve, request changes and reject.
 */
import { useId, useState, type ReactNode } from "react";
import {
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronRight,
  Eye,
  FlaskConical,
  Lightbulb,
  Scale,
  ShieldCheck,
  Square,
  TriangleAlert,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { FolioActions } from "@/hooks/useFolio";
import {
  LOOP_STEPS,
  folioApi,
  loopDone,
  loopStep,
  type FolioJournalLine,
  type FolioRun,
  type LoopStep,
} from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { DiffInlay } from "./DiffInlay";
import { CARD, ErrorLine, Label, TEXT_LINK, TextLink } from "./parts";
import { inkTime, word } from "./words";

const STEP_ICONS: Record<LoopStep, ReactNode> = {
  observe: <Eye />,
  hypothesize: <Lightbulb />,
  experiment: <FlaskConical />,
  verify: <Scale />,
  learn: <BookOpen />,
};

/** The loop's five steps in a row; the one the run is in carries the accent. */
export function LoopStrip({ stage }: { stage: string }) {
  const t = useT();
  const current = LOOP_STEPS.indexOf(loopStep(stage));
  const done = loopDone(stage);
  return (
    <ol className="flex flex-wrap items-center gap-y-1" data-testid="folio-loop" aria-label={t("folio.loop.title")}>
      {LOOP_STEPS.map((step, index) => {
        const state = done || index < current ? "done" : index === current ? "now" : "ahead";
        return (
          <li
            key={step}
            className="flex items-center"
            data-step={step}
            data-state={state}
            aria-current={state === "now" ? "step" : undefined}
          >
            {index > 0 && <ChevronRight aria-hidden="true" className="mx-1 h-3.5 w-3.5 text-foreground-faint" />}
            <span
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-sm [&>svg]:h-3.5 [&>svg]:w-3.5 [&>svg]:shrink-0",
                state === "now" && "bg-accent-soft font-medium text-accent",
                state === "done" && "text-foreground-secondary",
                state === "ahead" && "text-foreground-faint",
              )}
            >
              {state === "done" ? <Check aria-hidden="true" /> : STEP_ICONS[step]}
              {t(`folio.loop.${step}`)}
            </span>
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
  if (lines.length === 0) return <p className="text-sm text-muted-foreground">{t("folio.journal.empty")}</p>;
  const ordered = [...lines].sort((a, b) => a.ts_ms - b.ts_ms);
  const hidden = all ? 0 : Math.max(0, ordered.length - JOURNAL_TAIL);
  return (
    <div className="flex flex-col gap-2" data-testid="folio-journal">
      {hidden > 0 && (
        <TextLink onClick={() => setAll(true)} data-testid="folio-journal-older" className="self-start">
          {fill(t("folio.journal.older"), { n: hidden })}
        </TextLink>
      )}
      <ol className="flex flex-col gap-1.5">
        {ordered.slice(hidden).map((line, index) => (
          <li key={`${line.ts_ms}-${index}`} className="flex items-baseline gap-3 text-sm" data-kind={line.kind}>
            <time
              dateTime={new Date(line.ts_ms).toISOString()}
              className="w-24 shrink-0 font-mono text-xs tabular-nums text-foreground-faint"
            >
              {inkTime(line.ts_ms, locale)}
            </time>
            <span className="min-w-0 text-foreground-secondary">
              {line.kind !== "stage" && line.kind !== "note" && line.kind !== "choice" && (
                <span className={cn("mr-1.5 font-medium", line.kind === "nudge" ? "text-accent" : "text-foreground")}>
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

function ThreadLink({ thread, className }: { thread: string; className?: string }) {
  const t = useT();
  if (!thread) return null;
  return (
    <TextLink
      onClick={() => openCodingThread(thread)}
      title={t("folio.run.thread_title")}
      data-testid="folio-open-thread"
      className={className}
    >
      {t("folio.run.thread")}
      <ArrowUpRight aria-hidden="true" />
    </TextLink>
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
    <li className={cn(CARD, "flex flex-col gap-4 p-5")} data-testid="folio-run-building" data-run={run.id} data-stage={run.stage}>
      <div className="flex flex-col gap-2">
        <h4 className="text-lg font-semibold text-foreground-strong">{title || run.branch}</h4>
        <LoopStrip stage={run.stage} />
        <p className="text-base text-foreground" data-testid="folio-run-stage">
          {word(t, "stage", run.stage)}
        </p>
        <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
          {run.provider && <span>{fill(t("folio.run.provider"), { provider: run.provider })}</span>}
          {run.branch && (
            <span>
              {t("folio.run.branch")} <span className="font-mono text-xs">{run.branch}</span>
            </span>
          )}
          {run.started_ms > 0 && (
            <span title={new Date(run.started_ms).toLocaleString(locale)}>
              {fill(t("folio.run.started"), { when: relativeTime(run.started_ms, locale) })}
            </span>
          )}
          {run.nudges > 0 && <span data-testid="folio-run-nudges">{fill(t("folio.run.nudges"), { n: run.nudges })}</span>}
        </p>
      </div>
      <div className="flex flex-col gap-2">
        <Label>{t("folio.journal.title")}</Label>
        <Journal lines={run.journal} locale={locale} />
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-border pt-4">
        <Button
          type="button"
          variant="outline"
          disabled={actions.busy(stopKey)}
          data-testid="folio-stop"
          onClick={() => void actions.run(stopKey, () => folioApi.stop(run.id))}
        >
          <Square aria-hidden="true" />
          {t("folio.run.stop")}
        </Button>
        <ThreadLink thread={run.thread} />
      </div>
      {error && <ErrorLine>{error}</ErrorLine>}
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
  const objects = run.critic.verdict === "object";

  const sendChanges = async () => {
    if (!order.trim()) return;
    const done = await actions.run(keys.changes, () => folioApi.requestChanges(run.id, order.trim()));
    if (done) {
      setOrder("");
      setPanel("none");
    }
  };

  return (
    <li className={cn(CARD, "flex flex-col gap-4 p-5")} data-testid="folio-run-review" data-run={run.id} data-host={run.host}>
      <div className="flex flex-col gap-2">
        <h4 className="text-lg font-semibold text-foreground-strong">{title || run.branch}</h4>
        {run.pr ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" data-testid="folio-pr">
            {link ? (
              <a href={link} target="_blank" rel="noreferrer" className={TEXT_LINK}>
                {fill(t("folio.pr.link"), { number: run.pr.number })}
                <ArrowUpRight aria-hidden="true" />
              </a>
            ) : (
              <span className="font-medium text-foreground">{fill(t("folio.pr.link"), { number: run.pr.number })}</span>
            )}
            <Badge variant={run.pr.draft ? "default" : "success"} data-testid="folio-pr-draft">
              {t(run.pr.draft ? "folio.pr.draft" : "folio.pr.ready")}
            </Badge>
            {run.pr.checks && (
              <span className="text-muted-foreground">
                {fill(t("folio.pr.checks"), { checks: word(t, "pr.check", run.pr.checks) })}
              </span>
            )}
          </div>
        ) : (
          local && (
            <p className="text-sm text-muted-foreground" data-testid="folio-local-note">
              {t("folio.local.note")} <span className="font-mono text-xs text-foreground-secondary">{run.branch}</span>
            </p>
          )
        )}
      </div>

      <div className="grid gap-4 [@container_(min-width:900px)]:grid-cols-2">
        <div className="flex flex-col gap-4">
          {run.summary && (
            <div>
              <Label>{t("folio.review.summary")}</Label>
              <p className="text-base text-foreground">{run.summary}</p>
            </div>
          )}
          <div>
            <Label>{t("folio.review.tests")}</Label>
            <p className="text-base text-foreground-secondary" data-testid="folio-tests">
              {run.tests || t("folio.review.tests_none")}
            </p>
          </div>
          {!local && run.changed.length > 0 && (
            <div>
              <Label>{fill(t("folio.review.changed"), { n: run.changed.length })}</Label>
              <ul className="mt-1 flex flex-col gap-0.5" data-testid="folio-changed">
                {run.changed.map((path) => (
                  <li key={path} className="break-all font-mono text-sm text-foreground-secondary">
                    {path}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div
          className={cn("self-start rounded-md p-4", objects ? "bg-warning/[0.1]" : "bg-secondary")}
          data-testid="folio-critic"
          data-verdict={run.critic.verdict || "none"}
        >
          <Label>{t("folio.critic.title")}</Label>
          {run.critic.verdict === "pass" && (
            <p className="mt-1 flex items-start gap-1.5 text-base text-foreground">
              <ShieldCheck aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-success" />
              {t("folio.critic.pass")}
            </p>
          )}
          {objects && (
            <p className="mt-1 flex items-start gap-1.5 text-base font-medium text-warning">
              <TriangleAlert aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
              {t("folio.critic.object")}
            </p>
          )}
          {run.critic.verdict === "" && <p className="mt-1 text-base text-muted-foreground">{t("folio.critic.none")}</p>}
          {run.critic.findings.length > 0 && (
            <ul className="mt-2 flex list-disc flex-col gap-1 pl-5 text-base text-foreground">
              {run.critic.findings.map((finding, index) => (
                <li key={`${finding}-${index}`}>{finding}</li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {local && (
        <div className="flex flex-col gap-2">
          <Label>{t("folio.diff.title")}</Label>
          <DiffInlay run={run.id} />
        </div>
      )}

      {run.journal.length > 0 && (
        <details className="group flex flex-col">
          <summary className={cn(TEXT_LINK, "cursor-pointer list-none [&::-webkit-details-marker]:hidden")}>
            <ChevronRight aria-hidden="true" className="transition-transform group-open:rotate-90" />
            {t("folio.journal.title")}
          </summary>
          <div className="mt-2">
            <Journal lines={run.journal} locale={locale} />
          </div>
        </details>
      )}

      <div className="flex flex-wrap items-center gap-x-2 gap-y-2 border-t border-border pt-4">
        <Button
          type="button"
          disabled={busy}
          data-testid="folio-approve"
          onClick={() => void actions.run(keys.approve, () => folioApi.approve(run.id))}
        >
          {t(local ? "folio.review.approve_local" : "folio.review.approve")}
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={busy}
          aria-expanded={panel === "changes"}
          data-testid="folio-changes-open"
          onClick={() => setPanel(panel === "changes" ? "none" : "changes")}
        >
          {t("folio.review.changes")}
        </Button>
        <Button
          type="button"
          variant="ghost"
          disabled={busy}
          aria-expanded={panel === "reject"}
          data-testid="folio-reject-open"
          onClick={() => setPanel(panel === "reject" ? "none" : "reject")}
          className="text-destructive hover:text-destructive"
        >
          {t("folio.review.reject")}
        </Button>
        <ThreadLink thread={run.thread} className="ml-auto" />
      </div>

      {panel === "changes" && (
        <form
          className="flex flex-col gap-2"
          data-testid="folio-changes-form"
          onSubmit={(event) => {
            event.preventDefault();
            void sendChanges();
          }}
        >
          <label htmlFor={orderId} className="text-sm font-medium text-muted-foreground">
            {t("folio.review.changes_label")}
          </label>
          <Textarea
            id={orderId}
            value={order}
            rows={3}
            autoFocus
            data-testid="folio-changes-text"
            onChange={(event) => setOrder(event.target.value)}
          />
          <div>
            <Button type="submit" disabled={busy || !order.trim()} data-testid="folio-changes-send">
              {t("folio.review.changes_send")}
            </Button>
          </div>
        </form>
      )}

      {panel === "reject" && (
        <div className="flex flex-col gap-3 rounded-md bg-destructive/[0.1] p-4" data-testid="folio-reject-confirm">
          <p className="text-base text-foreground">
            {t(local ? "folio.review.reject_confirm_local" : "folio.review.reject_confirm")}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="destructive"
              disabled={busy}
              data-testid="folio-reject"
              onClick={() => void actions.run(keys.reject, () => folioApi.reject(run.id))}
            >
              {t("folio.review.reject_yes")}
            </Button>
            <Button type="button" variant="ghost" onClick={() => setPanel("none")}>
              {t("folio.review.keep")}
            </Button>
          </div>
        </div>
      )}

      {error && <ErrorLine>{error}</ErrorLine>}
    </li>
  );
}
