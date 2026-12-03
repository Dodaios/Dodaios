import { useState } from "react";
import { Cloud, Copy, Download, ExternalLink, FileDiff, Loader2, RefreshCw } from "lucide-react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import {
  applySessionCloudResult,
  fetchSessionCloudDiff,
  fetchSessionCloudStatus,
  type CloudCapability,
  type CloudStatusResponse,
} from "@/lib/agentCloudApi";
import { useEventStore } from "@/store/events";
import { useT } from "@/i18n";

function fallbackCloudUrl(cloud: CloudCapability, vendorSession: string): string {
  const sid = vendorSession.trim();
  if (!sid || !cloud.portal_url) return cloud.portal_url;
  if (sid.startsWith("http://") || sid.startsWith("https://")) return sid;
  if (cloud.mode === "session") return `${cloud.portal_url.replace(/\/$/, "")}/${sid}`;
  if (cloud.mode === "task") return `${cloud.portal_url.replace(/\/$/, "")}/tasks/${sid}`;
  return cloud.portal_url;
}

/**
 * Compact action bar above the composer for async provider-cloud threads
 * (Claude Cloud sessions and Codex Cloud tasks): open in web, refresh status,
 * inspect diff, apply locally or copy the CLI teleport command.
 */
export function ThreadCloudBar({
  session,
  cloud,
}: {
  session: AgentChatSession;
  cloud: CloudCapability;
}) {
  const t = useT();
  const pushToast = useEventStore((state) => state.pushToast);
  const [status, setStatus] = useState<CloudStatusResponse | null>(null);
  const [diff, setDiff] = useState<string | null>(null);
  const [diffOpen, setDiffOpen] = useState(false);
  const [busy, setBusy] = useState<"" | "status" | "diff" | "apply">("");

  const vendorSession = (session.vendor_session ?? "").trim();
  if (!vendorSession || cloud.mode === "stream") return null;

  const webUrl = status?.url || fallbackCloudUrl(cloud, vendorSession);

  const refreshStatus = async () => {
    setBusy("status");
    try {
      const next = await fetchSessionCloudStatus(session.session_id);
      setStatus(next);
      if (next.summary) pushToast("info", next.summary);
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setBusy("");
    }
  };

  const toggleDiff = async () => {
    if (diffOpen) {
      setDiffOpen(false);
      return;
    }
    setBusy("diff");
    try {
      const next = await fetchSessionCloudDiff(session.session_id);
      setDiff(next.diff || t("ide_threads.cloud_diff_empty"));
      setDiffOpen(true);
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setBusy("");
    }
  };

  const applyOrTeleport = async () => {
    setBusy("apply");
    try {
      const result = await applySessionCloudResult(session.session_id);
      if (result.applied) {
        pushToast("success", result.output || t("ide_threads.cloud_applied"));
      } else if (result.command) {
        if (navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(result.command);
        }
        pushToast("success", `${t("ide_threads.cloud_teleport_copied")}: ${result.command}`);
      }
    } catch (error) {
      pushToast("error", error instanceof Error ? error.message : String(error));
    } finally {
      setBusy("");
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
          {status?.status && (
            <span className="rounded-md bg-secondary px-1.5 py-0.5 text-[11px] text-foreground">
              {status.status}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {cloud.mode === "task" && (
            <button type="button" onClick={() => void refreshStatus()} disabled={busy !== ""}
              data-testid="thread-cloud-refresh"
              className="inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50">
              {busy === "status" ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden /> : <RefreshCw className="h-3 w-3" aria-hidden />}
              <span>{t("ide_threads.cloud_refresh")}</span>
            </button>
          )}
          {cloud.supports_diff && (
            <button type="button" onClick={() => void toggleDiff()} disabled={busy !== ""}
              data-testid="thread-cloud-diff"
              className="inline-flex h-6 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50">
              {busy === "diff" ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden /> : <FileDiff className="h-3 w-3" aria-hidden />}
              <span>{t("ide_threads.cloud_view_diff")}</span>
            </button>
          )}
          {cloud.supports_apply && (
            <button type="button" onClick={() => void applyOrTeleport()} disabled={busy !== ""}
              data-testid="thread-cloud-apply"
              className="inline-flex h-6 items-center gap-1 rounded-md bg-accent/15 px-2 text-xs font-medium text-accent transition-colors hover:bg-accent/25 disabled:opacity-50">
              {busy === "apply"
                ? <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                : cloud.mode === "task"
                  ? <Download className="h-3 w-3" aria-hidden />
                  : <Copy className="h-3 w-3" aria-hidden />}
              <span>
                {cloud.mode === "task"
                  ? t("ide_threads.cloud_apply_local")
                  : t("ide_threads.cloud_copy_teleport")}
              </span>
            </button>
          )}
          {webUrl && (
            <a href={webUrl} target="_blank" rel="noreferrer" data-testid="thread-cloud-open"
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
