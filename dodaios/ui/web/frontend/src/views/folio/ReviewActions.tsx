/**
 * Shared review decision controls (Approve, Request changes, Reject) and their
 * inline expandable forms, reused by both the local PR view and remote review.
 */
import { useId, useState, type ReactNode } from "react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { FolioActions } from "@/hooks/useFolio";
import { folioApi, type FolioProposal, type FolioRun } from "@/lib/folioApi";
import { ErrorLine } from "./parts";

export type ReviewPanel = "none" | "changes" | "reject";

/** A feature bet's prototype is looked at, never merged: the server refuses its approval. */
export function neverMerged(proposal?: FolioProposal): boolean {
  return proposal?.source === "bet" && proposal.kind === "prototype";
}

export function useReviewDecision(run: FolioRun, actions: FolioActions) {
  const [panel, setPanel] = useState<ReviewPanel>("none");
  const [order, setOrder] = useState("");
  const keys = { approve: `approve:${run.id}`, changes: `changes:${run.id}`, reject: `reject:${run.id}` };
  const busy = actions.busy(keys.approve) || actions.busy(keys.changes) || actions.busy(keys.reject);
  const error = actions.error(keys.approve) || actions.error(keys.changes) || actions.error(keys.reject);

  const approve = () => void actions.run(keys.approve, () => folioApi.approve(run.id, run.head));
  const reject = () => void actions.run(keys.reject, () => folioApi.reject(run.id));
  const sendChanges = async () => {
    if (!order.trim()) return;
    const done = await actions.run(keys.changes, () => folioApi.requestChanges(run.id, order.trim()));
    if (done) {
      setOrder("");
      setPanel("none");
    }
  };

  return { panel, setPanel, order, setOrder, busy, error, approve, reject, sendChanges };
}

export type ReviewDecisionState = ReturnType<typeof useReviewDecision>;

export function ReviewActionButtons({
  decision,
  local,
  trailing,
  merges = true,
}: {
  decision: ReviewDecisionState;
  local: boolean;
  trailing?: ReactNode;
  /** False for work that is never merged (a bet's prototype): no approval is offered. */
  merges?: boolean;
}) {
  const t = useT();
  return (
    <div className="flex flex-wrap items-center gap-2">
      {merges ? (
        <Button type="button" disabled={decision.busy} data-testid="folio-approve" onClick={decision.approve}>
          {t(local ? "folio.review.approve_local" : "folio.review.approve")}
        </Button>
      ) : (
        <span className="text-body text-muted-foreground" data-testid="folio-never-merged">
          {t("folio.review.never_merged")}
        </span>
      )}
      <Button
        type="button"
        variant="outline"
        disabled={decision.busy}
        aria-expanded={decision.panel === "changes"}
        data-testid="folio-changes-open"
        onClick={() => decision.setPanel(decision.panel === "changes" ? "none" : "changes")}
      >
        {t("folio.review.changes")}
      </Button>
      <Button
        type="button"
        variant="ghost"
        disabled={decision.busy}
        aria-expanded={decision.panel === "reject"}
        data-testid="folio-reject-open"
        onClick={() => decision.setPanel(decision.panel === "reject" ? "none" : "reject")}
        className="text-destructive hover:text-destructive"
      >
        {t("folio.review.reject")}
      </Button>
      {trailing}
    </div>
  );
}

export function ReviewActionPanels({
  decision,
  local,
  boxed = false,
}: {
  decision: ReviewDecisionState;
  local: boolean;
  boxed?: boolean;
}) {
  const t = useT();
  const orderId = useId();
  return (
    <>
      {decision.panel === "changes" && (
        <form
          className={boxed ? "flex flex-col gap-2 rounded-lg border border-border bg-card p-3" : "flex flex-col gap-2 pt-2"}
          data-testid="folio-changes-form"
          onSubmit={(event) => {
            event.preventDefault();
            void decision.sendChanges();
          }}
        >
          <label htmlFor={orderId} className="text-body font-medium text-foreground">
            {t("folio.review.changes_label")}
          </label>
          <Textarea
            id={orderId}
            value={decision.order}
            rows={3}
            autoFocus
            className="text-reading"
            data-testid="folio-changes-text"
            onChange={(event) => decision.setOrder(event.target.value)}
          />
          <div>
            <Button type="submit" disabled={decision.busy || !decision.order.trim()} data-testid="folio-changes-send">
              {t("folio.review.changes_send")}
            </Button>
          </div>
        </form>
      )}

      {decision.panel === "reject" && (
        <div
          className={
            boxed
              ? "flex flex-col gap-3 rounded-lg border border-destructive/40 bg-card p-3"
              : "flex flex-col gap-3 border-l-2 border-destructive pl-4 pt-1"
          }
          data-testid="folio-reject-confirm"
        >
          <p className="text-reading text-foreground">
            {t(local ? "folio.review.reject_confirm_local" : "folio.review.reject_confirm")}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" variant="destructive" disabled={decision.busy} data-testid="folio-reject" onClick={decision.reject}>
              {t("folio.review.reject_yes")}
            </Button>
            <Button type="button" variant="ghost" onClick={() => decision.setPanel("none")}>
              {t("folio.review.keep")}
            </Button>
          </div>
        </div>
      )}

      {decision.error && <ErrorLine>{decision.error}</ErrorLine>}
    </>
  );
}
