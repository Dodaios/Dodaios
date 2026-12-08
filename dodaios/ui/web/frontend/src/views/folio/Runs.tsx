/**
 * Runs in the reading pane: work the loop is building, and work that waits
 * for the person.
 *
 * In work, a run shows where it stands in the loop (Observe, Hypothesize,
 * Experiment, Verify, Learn), its journal as dated lines (a nudge and an
 * answer show that the assistant kept the coding agent going), a stop, and the
 * way into the agent's own thread. For review, a run shows the decision first
 * (approve, request changes, reject), then what was done, the test result, the
 * critic's verdict, and the changed files or, for a project that is not on
 * GitHub, the diff itself.
 */
import { useId, useState, type ReactNode } from "react";
import { ArrowUpRight, BookOpen, Check, ChevronRight, Eye, FlaskConical, Lightbulb, Scale, ShieldCheck, TriangleAlert } from "lucide-react";
import { fill, useT } from "@/i18n";
import { openLinkInIdeBrowser } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { FolioActions } from "@/hooks/useFolio";
import { LOOP_STEPS, folioApi, loopDone, loopStep, type FolioJournalLine, type FolioRun, type LoopStep } from "@/lib/folioApi";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { DiffInlay } from "./DiffInlay";
import { Block, DetailHead, ErrorLine, PANE, TEXT_LINK, TextLink, joinFacts } from "./parts";
import { AgentBadge, PrBadge } from "./visual";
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
          <li key={step} className="flex items-center" data-step={step} data-state={state} aria-current={state === "now" ? "step" : undefined}>
            {index > 0 && <span aria-hidden="true" className="mx-2 h-px w-4 bg-border-strong" />}
            <span
              className={cn(
                "inline-flex items-center gap-1.5 text-body [&>svg]:h-4 [&>svg]:w-4 [&>svg]:shrink-0",
                state === "now" && "font-medium text-accent",
                state === "done" && "text-foreground-secondary",
                state === "ahead" && "text-muted-foreground",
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
  if (lines.length === 0) return <p className="text-body text-muted-foreground">{t("folio.journal.empty")}</p>;
  const ordered = [...lines].sort((a, b) => a.ts_ms - b.ts_ms);
  const hidden = all ? 0 : Math.max(0, ordered.length - JOURNAL_TAIL);
  return (
    <div className="flex flex-col gap-2" data-testid="folio-journal">
      {hidden > 0 && (
        <TextLink onClick={() => setAll(true)} data-testid="folio-journal-older" className="self-start">
          {fill(t("folio.journal.older"), { n: hidden })}
        </TextLink>
      )}
      <ol className="flex flex-col gap-2">
        {ordered.slice(hidden).map((line, index) => (
          <li key={`${line.ts_ms}-${index}`} className="flex items-baseline gap-4 text-body" data-kind={line.kind}>
            <time dateTime={new Date(line.ts_ms).toISOString()} className="w-20 shrink-0 text-meta tabular-nums text-muted-foreground">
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

/**
 * Go to a run's coding thread, with its pull request beside it: the thread
 * opens in the coding view and, in the desktop app, the pull request in the
 * side panel's browser. Outside the desktop app there is no side browser, so
 * only the thread opens and no window is thrown at the person.
 */
export function openRunThread(run: Pick<FolioRun, "thread" | "pr">): void {
  if (!run.thread) return;
  openCodingThread(run.thread);
  const url = run.pr && /^https?:\/\//.test(run.pr.url) ? run.pr.url : "";
  if (url && hasEmbeddedDesktopBridge()) void openLinkInIdeBrowser(url);
}

/** The link to a run's coding thread, in a detail: nothing when the run has no thread yet. */
export function ThreadLink({ run }: { run: Pick<FolioRun, "thread" | "pr"> }) {
  const t = useT();
  if (!run.thread) return null;
  return (
    <TextLink onClick={() => openRunThread(run)} title={t("folio.run.thread_title")} data-testid="folio-open-thread">
      {t("folio.run.thread")}
      <ArrowUpRight aria-hidden="true" />
    </TextLink>
  );
}

/**
 * Who built a run and where it went, in one line: the coding agent's mark and
 * name, the pull request with its state, and the checks GitHub reported.
 */
export function RunWho({ run }: { run: FolioRun }) {
  const t = useT();
  const checks = run.pr?.checks ? fill(t("folio.pr.checks"), { checks: word(t, "pr.check", run.pr.checks) }) : "";
  // The check run itself, when GitHub named one: the failing or running run first.
  const checksLink = run.pr?.checks_url && /^https?:\/\//.test(run.pr.checks_url) ? run.pr.checks_url : "";
  return (
    <p className="flex flex-wrap items-center gap-x-5 gap-y-2" data-testid="folio-run-who">
      <AgentBadge run={run} />
      <PrBadge run={run} />
      {checks &&
        (checksLink ? (
          <a href={checksLink} target="_blank" rel="noreferrer" className={TEXT_LINK} data-testid="folio-pr-checks">
            {checks}
            <ArrowUpRight aria-hidden="true" />
          </a>
        ) : (
          <span className="text-body text-muted-foreground" data-testid="folio-pr-checks">
            {checks}
          </span>
        ))}
    </p>
  );
}

export function WorkDetail({ run, title, actions, locale }: { run: FolioRun; title: string; actions: FolioActions; locale: string }) {
  const t = useT();
  const stopKey = `stop:${run.id}`;
  const error = actions.error(stopKey);
  return (
    <article className={PANE} data-testid="folio-run-building" data-run={run.id} data-stage={run.stage}>
      <DetailHead
        facts={joinFacts([run.started_ms > 0 && fill(t("folio.run.started"), { when: relativeTime(run.started_ms, locale) })])}
        title={title || run.branch}
      >
        <RunWho run={run} />
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Button
            type="button"
            variant="outline"
            disabled={actions.busy(stopKey)}
            data-testid="folio-stop"
            onClick={() => void actions.run(stopKey, () => folioApi.stop(run.id))}
          >
            {t("folio.run.stop")}
          </Button>
          <ThreadLink run={run} />
        </div>
        {error && <ErrorLine>{error}</ErrorLine>}
      </DetailHead>

      <Block title={t("folio.loop.title")}>
        <div className="flex flex-col gap-3">
          <LoopStrip stage={run.stage} />
          <p className="text-foreground" data-testid="folio-run-stage">
            {word(t, "stage", run.stage)}
          </p>
          <p className="flex flex-wrap gap-x-4 gap-y-1 text-body text-muted-foreground">
            {run.branch && (
              <span>
                {t("folio.run.branch")} <span className="font-mono text-sm">{run.branch}</span>
              </span>
            )}
            {run.nudges > 0 && <span data-testid="folio-run-nudges">{fill(t("folio.run.nudges"), { n: run.nudges })}</span>}
          </p>
        </div>
      </Block>

      <Block title={t("folio.journal.title")}>
        <Journal lines={run.journal} locale={locale} />
      </Block>
    </article>
  );
}

export function ReviewDetail({ run, title, actions, locale }: { run: FolioRun; title: string; actions: FolioActions; locale: string }) {
  const t = useT();
  const [panel, setPanel] = useState<"none" | "changes" | "reject">("none");
  const [journalOpen, setJournalOpen] = useState(false);
  const [order, setOrder] = useState("");
  const orderId = useId();
  const keys = { approve: `approve:${run.id}`, changes: `changes:${run.id}`, reject: `reject:${run.id}` };
  const busy = actions.busy(keys.approve) || actions.busy(keys.changes) || actions.busy(keys.reject);
  const error = actions.error(keys.approve) || actions.error(keys.changes) || actions.error(keys.reject);
  const local = run.host === "local";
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
    <article className={PANE} data-testid="folio-run-review" data-run={run.id} data-host={run.host}>
      <DetailHead title={title || run.branch}>
        {run.pr ? (
          <div data-testid="folio-pr">
            <RunWho run={run} />
          </div>
        ) : (
          <>
            <RunWho run={run} />
            {local && (
              <p className="text-body text-muted-foreground" data-testid="folio-local-note">
                {t("folio.local.note")} <span className="font-mono text-sm text-foreground-secondary">{run.branch}</span>
              </p>
            )}
          </>
        )}
        <div className="flex flex-wrap items-center gap-2">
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
          <span className="ml-auto">
            <ThreadLink run={run} />
          </span>
        </div>

        {panel === "changes" && (
          <form
            className="flex flex-col gap-2 pt-2"
            data-testid="folio-changes-form"
            onSubmit={(event) => {
              event.preventDefault();
              void sendChanges();
            }}
          >
            <label htmlFor={orderId} className="text-body font-medium text-foreground">
              {t("folio.review.changes_label")}
            </label>
            <Textarea
              id={orderId}
              value={order}
              rows={3}
              autoFocus
              className="text-reading"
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
          <div className="flex flex-col gap-3 border-l-2 border-destructive pl-4 pt-1" data-testid="folio-reject-confirm">
            <p className="text-reading text-foreground">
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
      </DetailHead>

      {run.summary && (
        <Block title={t("folio.review.summary")}>
          <p className="text-foreground">{run.summary}</p>
        </Block>
      )}

      <Block title={t("folio.review.tests")}>
        <p data-testid="folio-tests">{run.tests || t("folio.review.tests_none")}</p>
      </Block>

      <Block
        title={t("folio.critic.title")}
        tone={objects ? "warning" : undefined}
        testid="folio-critic"
        data-verdict={run.critic.verdict || "none"}
      >
        {run.critic.verdict === "pass" && (
          <p className="flex items-start gap-2 text-foreground">
            <ShieldCheck aria-hidden="true" className="mt-1 h-4 w-4 shrink-0 text-success" />
            {t("folio.critic.pass")}
          </p>
        )}
        {objects && (
          <p className="flex items-start gap-2 font-medium text-foreground">
            <TriangleAlert aria-hidden="true" className="mt-1 h-4 w-4 shrink-0 text-warning" />
            {t("folio.critic.object")}
          </p>
        )}
        {run.critic.verdict === "" && <p>{t("folio.critic.none")}</p>}
        {run.critic.findings.length > 0 && (
          <ul className="mt-2 flex list-disc flex-col gap-1 pl-5 text-foreground">
            {run.critic.findings.map((finding, index) => (
              <li key={`${finding}-${index}`}>{finding}</li>
            ))}
          </ul>
        )}
      </Block>

      {local ? (
        <Block title={t("folio.diff.title")}>
          <DiffInlay run={run.id} />
        </Block>
      ) : (
        run.changed.length > 0 && (
          <Block title={fill(t("folio.review.changed"), { n: run.changed.length })}>
            <ul className="flex flex-col gap-1" data-testid="folio-changed">
              {run.changed.map((path) => (
                <li key={path} className="break-all font-mono text-sm">
                  {path}
                </li>
              ))}
            </ul>
          </Block>
        )
      )}

      {run.journal.length > 0 && (
        <div className="flex flex-col gap-3">
          <TextLink aria-expanded={journalOpen} onClick={() => setJournalOpen((open) => !open)} className="self-start">
            <ChevronRight aria-hidden="true" className={cn("transition-transform", journalOpen && "rotate-90")} />
            {t("folio.journal.title")}
          </TextLink>
          {journalOpen && <Journal lines={run.journal} locale={locale} />}
        </div>
      )}
    </article>
  );
}
