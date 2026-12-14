/**
 * Concise WAITING_CAPACITY checkpoint resume banner.
 *
 * Surfaces the persisted checkpoint metadata (provider, reason, completed vs.
 * pending task counts, auto-resume window) and exposes explicit controls to
 * resume on the subscription or opt in to a paid API override (requiring a
 * second confirmation click so paid spend is never triggered accidentally).
 */
import { useEffect, useState } from "react";
import { Clock3, CreditCard, Loader2, Play, ShieldAlert } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { fill, useT } from "@/i18n";
import type {
  CapacityWaitCheckpoint,
  MissionState,
  ResumeCapacityResponse,
} from "@/types/missions";
import {
  capacityCheckpointQueryKey,
  fetchCapacityCheckpoint,
  resumeCapacityWait,
} from "./api";

const CHECKPOINT_REFRESH_MS = 15_000;

export interface CapacityWaitBannerProps {
  missionId: string | null;
  state: MissionState | null;
  checkpoint?: CapacityWaitCheckpoint | null;
  onResumed?: (result: ResumeCapacityResponse) => void;
}

function formatEpoch(epochSeconds: number): string {
  if (!epochSeconds) return "";
  return new Date(epochSeconds * 1000).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function CapacityWaitBanner({
  missionId,
  state,
  checkpoint: providedCheckpoint,
  onResumed,
}: CapacityWaitBannerProps) {
  const t = useT();
  const queryClient = useQueryClient();
  const waiting = missionId !== null && state === "WAITING_CAPACITY";
  const [confirmingPaid, setConfirmingPaid] = useState(false);

  useEffect(() => setConfirmingPaid(false), [missionId, state]);

  const shouldFetch = waiting && providedCheckpoint === undefined;
  const checkpointQuery = useQuery({
    queryKey: capacityCheckpointQueryKey(missionId),
    queryFn: () => fetchCapacityCheckpoint(missionId as string),
    enabled: shouldFetch,
    refetchInterval: shouldFetch ? CHECKPOINT_REFRESH_MS : false,
  });

  const checkpoint =
    providedCheckpoint !== undefined
      ? providedCheckpoint
      : (checkpointQuery.data?.checkpoint ?? null);

  const resumeMutation = useMutation({
    mutationFn: (approvePaidApi: boolean) =>
      resumeCapacityWait(missionId as string, {
        approve_paid_api: approvePaidApi,
        force: !approvePaidApi,
      }),
    onSuccess: (data) => {
      setConfirmingPaid(false);
      onResumed?.(data);
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["missions"] });
      void queryClient.invalidateQueries({ queryKey: ["outputs"] });
    },
  });

  if (!waiting || !checkpoint) return null;

  const busy = resumeMutation.isPending;
  const resumeAtLabel = formatEpoch(checkpoint.resume_after);

  return (
    <div
      role="status"
      aria-label={t("capacity_wait.title")}
      data-testid="capacity-wait-banner"
      className="space-y-2 rounded-md border border-warning/40 bg-warning/10 p-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 font-medium text-warning">
          <Clock3 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{t("capacity_wait.title")}</span>
        </div>
        {checkpoint.provider && (
          <span className="rounded border border-warning/30 bg-background/60 px-1.5 py-0.5 font-mono text-[10px] text-foreground">
            {checkpoint.provider}
          </span>
        )}
      </div>

      <p className="text-foreground">
        {fill(t("capacity_wait.summary"), {
          completed: checkpoint.completed_task_ids.length,
          pending: checkpoint.pending_task_ids.length,
        })}
        {resumeAtLabel
          ? ` ${fill(t("capacity_wait.auto_resume_at"), { time: resumeAtLabel })}`
          : ""}
      </p>

      {checkpoint.detail && (
        <p className="text-muted-foreground">{checkpoint.detail}</p>
      )}

      {!confirmingPaid ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            data-testid="capacity-wait-resume-subscription"
            onClick={() => resumeMutation.mutate(false)}
          >
            {busy ? (
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Play className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
            )}
            {t("capacity_wait.resume_subscription")}
          </Button>
          <Button
            size="sm"
            disabled={busy}
            data-testid="capacity-wait-approve-paid"
            onClick={() => setConfirmingPaid(true)}
          >
            <CreditCard className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
            {t("capacity_wait.resume_paid")}
          </Button>
        </div>
      ) : (
        <div className="space-y-2 rounded border border-warning/50 bg-background/70 p-2.5">
          <p className="flex items-start gap-1.5 text-foreground">
            <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" aria-hidden="true" />
            <span>{t("capacity_wait.confirm_paid")}</span>
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              disabled={busy}
              data-testid="capacity-wait-confirm-paid"
              onClick={() => resumeMutation.mutate(true)}
            >
              {busy && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
              {t("capacity_wait.confirm")}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => setConfirmingPaid(false)}
            >
              {t("capacity_wait.cancel")}
            </Button>
          </div>
        </div>
      )}

      {resumeMutation.isError && (
        <p className="text-destructive" role="alert">
          {fill(t("capacity_wait.error"), { detail: resumeMutation.error.message })}
        </p>
      )}
      {resumeMutation.isSuccess && !resumeMutation.data.resumed && (
        <p className="text-muted-foreground">{t("capacity_wait.cooldown_active")}</p>
      )}
    </div>
  );
}
