import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Cloud, Copy, Download, ExternalLink, FileDiff, Laptop, Loader2, RefreshCw } from "lucide-react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import {
  applySessionCloudResult,
  cloudSessionUrl,
  fetchSessionCloudDiff,
  fetchSessionCloudStatus,
  syncSessionCloud,
  type CloudCapability,
  type CloudStatusResponse,
} from "@/lib/agentCloudApi";
import { openExternalUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { useSocketAwarePoll } from "@/lib/socketAwarePoll";
import { useT } from "@/i18n";

const AUTO_POLL_MS = 10_000;

function statusPillClass(state: string): string {
  const low = state.toLowerCase();
  if (low === "ready" || low === "applied" || low === "active" || low === "idle") {
    return "bg-emerald-500/15 text-emerald-400";
  }
  if (low === "failed" || low === "error") {
    return "bg-destructive/15 text-destructive";
  }
  return "bg-secondary text-foreground";
}

/**
 * Compact action bar above the composer for async provider-cloud threads
 * (Claude Cloud, Codex Cloud, Devin Cloud): auto-polls status, triggers live
 * reattachment sync, opens in web, inspects diff, applies locally or copies
 * the CLI teleport command. A cloud whose session can come to this computer
 * (`continues_locally`) offers that first: the thread moves here and its next
 * message continues the session there.
 */
export function ThreadCloudBar({
  session,
  cloud,
  running = false,
  onContinueHere,
}: {
  session: AgentChatSession;
  cloud: CloudCapability;
  running?: boolean;
  /** Move the thread to this computer (the machine picker's "this computer"). */
  onContinueHere?: () => void;
}) {
  const t = useT();
  const pushToast = useEventStore((state) => state.pushToast);
  const [status, setStatus] = useState<CloudStatusResponse | null>(null);
  const [diff, setDiff] = useState<string | null>(null);
  const [diffOpen, setDiffOpen] = useState(false);
  const [busy, setBusy] = useState<"" | "status" | "diff" | "apply">("");
  const vendorSession = (session.vendor_session ?? "").trim();
  const taskRunning = cloud.mode === "task" && running;
  const canPollStatus = cloud.mode === "task" || cloud.supports_live_reattach === true;
  // A slow read for an earlier turn may finish after the next turn is done.
  const requestKey = useMemo(() => ({ sessionId: session.session_id, vendorSession, running }),
    [session.session_id, vendorSession, running]);
  const activeRequest = useRef(requestKey);
  activeRequest.current = requestKey;

  // Reset per-thread state when switching sessions.
  useEffect(() => {
    setStatus(null);
    setDiff(null);
    setDiffOpen(false);
    setBusy("");
  }, [requestKey]);

  const loadStatus = useCallback(async (announce: boolean) => {
    const sid = session.session_id;
    if (!vendorSession || !canPollStatus) return;
    if (announce) setBusy("status");
    try {
      if (announce) {
        try {
          await syncSessionCloud(sid);
        } catch {
          /* best-effort wake; status read below still runs */
        }
      }
      if (running) return;
      const next = await fetchSessionCloudStatus(sid);
      if (activeRequest.current !== requestKey) return;
      setStatus(next);
      if (announce && next.summary) pushToast("info", next.summary);
    } catch (error) {
      if (activeRequest.current === requestKey && announce) {
        pushToast("error", error instanceof Error ? error.message : String(error));
      }
    } finally {
      if (activeRequest.current === requestKey && announce) setBusy("");
    }
  }, [session.session_id, vendorSession, canPollStatus, running, requestKey, pushToast]);

  // Initial status fetch + auto-poll while task/session is pending or running remotely.
  useEffect(() => {
    if (!vendorSession || !canPollStatus || running) return;
    void loadStatus(false);
  }, [vendorSession, canPollStatus, running, loadStatus]);

  const statusText = status?.status ?? "";
  // The task runs in the provider's cloud, so nothing on this machine can say
  // when it moved on: the read itself asks the provider. Every 10 s while the
  // socket is down, as before; while it is live, the slow fallback cadence
  // (ADR-0049, item 7), so a window full of cloud threads does not keep the
  // serving process busy asking.
  useSocketAwarePoll(() => loadStatus(false), {
    fastMs: AUTO_POLL_MS,
    immediate: false,
    enabled: Boolean(vendorSession && canPollStatus && !running)
      && (!statusText || statusText === "pending" || statusText === "running"),
  });

  if (!vendorSession || cloud.mode === "stream") return null;

  const webUrl = status?.url || cloudSessionUrl(cloud, vendorSession);
  const statusLabel = running ? t("common.running") : statusText;
  const canDiff = cloud.supports_diff && !taskRunning && (status?.can_diff ?? cloud.mode !== "task");
  const canApply = cloud.supports_apply && !taskRunning && (status?.can_apply ?? cloud.mode !== "task");
  // While the agent works the move waits for its answer (the picker shows it).
  const continuesHere = Boolean(cloud.continues_locally && onContinueHere);

  const toggleDiff = async () => {
    if (diffOpen) {
      setDiffOpen(false);
      return;
    }
    const sid = session.session_id;
    setBusy("diff");
    try {
      const next = await fetchSessionCloudDiff(sid);
      if (activeRequest.current !== requestKey) return;
      setDiff(next.diff || t("ide_threads.cloud_diff_empty"));
      setDiffOpen(true);
    } catch (error) {
      if (activeRequest.current === requestKey) {
        pushToast("error", error instanceof Error ? error.message : String(error));
      }
    } finally {
      if (activeRequest.current === requestKey) setBusy("");
    }
  };

  const applyOrTeleport = async () => {
    const sid = session.session_id;
    setBusy("apply");
    try {
      const result = await applySessionCloudResult(sid);
      if (activeRequest.current !== requestKey) return;
      if (result.applied) {
        pushToast("success", result.output || t("ide_threads.cloud_applied"));
        void loadStatus(false);
      } else if (result.command) {
        let copied = false;
        if (navigator.clipboard?.writeText) {
          try {
            await navigator.clipboard.writeText(result.command);
            copied = true;
          } catch {
            copied = false;
          }
        }
        pushToast(
          copied ? "success" : "info",
          copied ? `${t("ide_threads.cloud_teleport_copied")}: ${result.command}` : result.command,
        );
      }
    } catch (error) {
      if (activeRequest.current === requestKey) {
        pushToast("error", error instanceof Error ? error.message : String(error));
      }
    } finally {
      if (activeRequest.current === requestKey) setBusy("");
    }
  };

  return (
    <div className="mx-auto mb-2 w-full max-w-3xl rounded-xl border border-border bg-sidebar/95 px-3 py-1.5 text-xs text-muted-foreground shadow-sm"
      data-testid="thread-cloud-bar">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <Cloud aria-hidden className="h-3.5 w-3.5 shrink-0 text-accent" />
          <span className="font-medium text-foreground">{cloud.label}</span>
          <span className="max-w-[180px] truncate font-mono text-[11px]">{vendorSession}</span>
          {statusLabel && (
            <span className={cn("rounded-md px-1.5 py-0.5 text-[11px]", statusPillClass(running ? "running" : statusText))}>
              {statusLabel}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {continuesHere && (
            <button type="button" onClick={() => onContinueHere?.()} disabled={busy !== "" || Boolean(session.pending_move)}
              data-testid="thread-cloud-continue-here" title={t("ide_threads.cloud_continue_here_title")}
              className="inline-flex h-6 items-center gap-1 rounded-md bg-accent/15 px-2 text-xs font-medium text-accent transition-colors hover:bg-accent/25 disabled:opacity-50">
              <Laptop className="h-3 w-3" aria-hidden />
              <span>{t("ide_threads.cloud_continue_here")}</span>
            </button>
          )}
          {canPollStatus && (
            <button type="button" onClick={() => void loadStatus(true)} disabled={busy !== ""}
              data-testid="thread-cloud-refresh"
              className="inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50">
              {busy === "status" ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden /> : <RefreshCw className="h-3 w-3" aria-hidden />}
              <span>{t("ide_threads.cloud_refresh")}</span>
            </button>
          )}
          {cloud.supports_diff && (
            <button type="button" onClick={() => void toggleDiff()} disabled={busy !== "" || !canDiff}
              data-testid="thread-cloud-diff"
              className="inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50">
              {busy === "diff" ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden /> : <FileDiff className="h-3 w-3" aria-hidden />}
              <span>{t("ide_threads.cloud_view_diff")}</span>
            </button>
          )}
          {cloud.supports_apply && (
            <button type="button" onClick={() => void applyOrTeleport()} disabled={busy !== "" || !canApply}
              data-testid="thread-cloud-apply"
              aria-label={continuesHere ? t("ide_threads.cloud_copy_teleport") : undefined}
              title={continuesHere ? t("ide_threads.cloud_copy_teleport") : undefined}
              className={cn("inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs font-medium transition-colors disabled:opacity-50",
                continuesHere
                  ? "text-muted-foreground hover:bg-secondary hover:text-foreground"
                  : "bg-accent/15 text-accent hover:bg-accent/25")}>
              {busy === "apply"
                ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                : cloud.mode === "task"
                  ? <Download className="h-3 w-3" aria-hidden />
                  : <Copy className="h-3 w-3" aria-hidden />}
              {!continuesHere && <span>
                {cloud.mode === "task"
                  ? t("ide_threads.cloud_apply_local")
                  : t("ide_threads.cloud_copy_teleport")}
              </span>}
            </button>
          )}
          {webUrl && (
            // The desktop WebView drops `target="_blank"`: the person's real browser opens it.
            <a href={webUrl} target="_blank" rel="noreferrer" data-testid="thread-cloud-open"
              onClick={(event) => { event.preventDefault(); void openExternalUrl(webUrl); }}
              className="inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground">
              <span>{t("ide_threads.cloud_open_web")}</span>
              <ExternalLink className="h-3 w-3" aria-hidden />
            </a>
          )}
        </div>
      </div>
      {diffOpen && diff !== null && (
        <pre data-testid="thread-cloud-diff-body"
          className="mt-2 max-h-56 overflow-auto rounded-lg border border-border bg-background p-2 font-mono text-[11px] leading-relaxed text-foreground">
          {diff}
        </pre>
      )}
    </div>
  );
}
