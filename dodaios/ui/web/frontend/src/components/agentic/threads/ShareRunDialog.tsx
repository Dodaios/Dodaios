import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Check, Copy, FileDown, Loader2, RotateCcw, Share2, ShieldAlert, ShieldCheck } from "lucide-react";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import { fetchFolderFileStats, type FolderFileStat } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { loadCapabilities } from "@/hooks/useCapabilities";
import { fill, useT } from "@/i18n";
import { fetchAgentChatSession, type AgentChatSession } from "@/lib/agentChatApi";
import { mimeFor, robustCopy, saveOrDownload } from "@/lib/clipboard";
import { markdownFilename } from "@/lib/conversationMarkdown";
import { inspectGit, type GitRepoInfo } from "@/lib/gitApi";
import type { TeamThread } from "@/lib/teamThreadsApi";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { collectThreadChanges } from "./chatFileDiff";
import { formatThreadMarkdown } from "./exportThread";
import { useRecalledMessages } from "./recalledMessages";
import {
  buildSingleThreadRunSummary,
  buildTeamThreadRunSummary,
  redactShareText,
  type RedactionCounts,
  type ShareSummaryLabels,
} from "./shareRunSummary";

export type ShareRunTarget =
  | {
      kind: "thread";
      session: AgentChatSession;
      title: string;
      folder: string;
      agentLabel: string;
      providerLabels?: Readonly<Record<string, string>>;
    }
  | {
      kind: "team";
      thread: TeamThread;
      folder: string;
      seatLabels?: Readonly<Record<string, string>>;
    };

export interface ShareRunDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  target: ShareRunTarget;
}

type ShareFormat = "summary" | "transcript";

interface LoadedPayloads {
  rawSummary: string;
  rawTranscript: string | null;
  baseTitle: string;
}

const ZERO_COUNTS: RedactionCounts = { secrets: 0, paths: 0, emails: 0, total: 0 };

async function loadGitContext(
  folder: string,
  options: { commits?: string[]; sinceMs?: number } = {},
): Promise<{ stats: readonly FolderFileStat[] | null; repo: GitRepoInfo | null }> {
  if (!folder) return { stats: null, repo: null };
  const stats = await fetchFolderFileStats(folder, options)
    .then((res) => (res?.available && Array.isArray(res.files) ? res.files : null))
    .catch(() => null);
  if (stats && stats.length > 0) return { stats, repo: null };
  const repo = await inspectGit(folder).catch(() => null);
  return { stats, repo };
}

/**
 * Lazy-loaded dialog for previewing, redacting, editing, copying, and saving a
 * shareable Markdown run summary (for both single and team threads) or a
 * redacted full conversation transcript (for single threads).
 */
export function ShareRunDialog({ open, onOpenChange, target }: ShareRunDialogProps) {
  const t = useT();
  const pushToast = useEventStore((state) => state.pushToast);

  const [format, setFormat] = useState<ShareFormat>("summary");
  const [redact, setRedact] = useState(true);
  const [payloads, setPayloads] = useState<LoadedPayloads | null>(null);
  const [draft, setDraft] = useState("");
  const [edited, setEdited] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [copied, setCopied] = useState(false);
  const [saving, setSaving] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const targetRef = useRef(target);
  targetRef.current = target;
  const tRef = useRef(t);
  tRef.current = t;

  const targetKey = target.kind === "thread"
    ? `thread:${target.session.session_id}:${target.folder}`
    : `team:${target.thread.team_id}:${target.thread.updated_ms}:${target.folder}`;

  const summaryLabels = useMemo<ShareSummaryLabels>(
    () => ({
      agents: t("ide_threads.share_run.label_agents"),
      status: t("ide_threads.share_run.label_status"),
      task: t("ide_threads.share_run.section_task"),
      changedFiles: t("ide_threads.share_run.section_files"),
      result: t("ide_threads.share_run.section_result"),
      openFindings: t("ide_threads.share_run.section_open_findings"),
      noResult: t("ide_threads.share_run.no_result"),
      moreFiles: (count) => fill(t("ide_threads.share_run.more_files"), { count }),
      footer: t("ide_threads.share_run.footer"),
    }),
    [t],
  );
  const labelsRef = useRef(summaryLabels);
  labelsRef.current = summaryLabels;

  useEffect(() => {
    return () => {
      if (copiedTimer.current) clearTimeout(copiedTimer.current);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setFormat("summary");
    setRedact(true);
    setEdited(false);
    setLoadError("");
    setActionError("");
    setCopied(false);
    setSaving(false);
    setLoading(true);

    const load = async () => {
      try {
        const current = targetRef.current;
        if (current.kind === "thread") {
          const { events } = await fetchAgentChatSession(current.session.session_id);
          const timeline = reduceEvents(EMPTY_TIMELINE, events);
          const changes = collectThreadChanges(timeline.items);
          const git = await loadGitContext(current.folder || current.session.cwd, {
            commits: changes.commits.length ? changes.commits : undefined,
            sinceMs: changes.sinceMs > 0 ? changes.sinceMs : undefined,
          });
          const recalledIds = useRecalledMessages.getState().bySession[current.session.session_id];
          const summary = buildSingleThreadRunSummary({
            session: current.session,
            events,
            title: current.title,
            folder: current.folder,
            agentLabel: current.agentLabel,
            providerLabels: current.providerLabels,
            recalledIds,
            gitFileStats: git.stats,
            gitRepoInfo: git.repo,
            redact: false,
            labels: labelsRef.current,
          });
          const transcript = formatThreadMarkdown({
            sessionId: current.session.session_id,
            title: current.title,
            agentLabel: current.agentLabel,
            events,
            redact: false,
          });
          if (cancelled) return;
          setPayloads({
            rawSummary: summary.rawMarkdown,
            rawTranscript: transcript.rawText,
            baseTitle: current.title,
          });
          setDraft(redactShareText(summary.rawMarkdown).text);
        } else {
          const git = await loadGitContext(current.folder || current.thread.cwd, {
            sinceMs: current.thread.created_ms > 0 ? current.thread.created_ms : undefined,
          });
          const summary = buildTeamThreadRunSummary({
            thread: current.thread,
            folder: current.folder,
            seatLabels: current.seatLabels,
            gitFileStats: git.stats,
            gitRepoInfo: git.repo,
            redact: false,
            labels: labelsRef.current,
          });
          if (cancelled) return;
          setPayloads({
            rawSummary: summary.rawMarkdown,
            rawTranscript: null,
            baseTitle: current.thread.title || current.thread.task,
          });
          setDraft(redactShareText(summary.rawMarkdown).text);
        }
      } catch (err) {
        if (cancelled) return;
        console.warn("share run summary load failed", err);
        setPayloads(null);
        setDraft("");
        setLoadError(tRef.current("ide_threads.share_run.load_failed"));
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [open, targetKey, reloadNonce]);

  const activeRaw = useMemo(() => {
    if (!payloads) return "";
    if (format === "transcript" && payloads.rawTranscript !== null) return payloads.rawTranscript;
    return payloads.rawSummary;
  }, [payloads, format]);

  const detectedCounts = useMemo(
    () => (activeRaw ? redactShareText(activeRaw).counts : ZERO_COUNTS),
    [activeRaw],
  );

  const draftSensitiveCounts = useMemo(
    () => (draft ? redactShareText(draft).counts : ZERO_COUNTS),
    [draft],
  );

  const onSwitchFormat = useCallback(
    (next: ShareFormat) => {
      if (!payloads || next === format) return;
      const source = next === "transcript" && payloads.rawTranscript !== null ? payloads.rawTranscript : payloads.rawSummary;
      setFormat(next);
      setEdited(false);
      setActionError("");
      setDraft(redact ? redactShareText(source).text : source);
    },
    [payloads, format, redact],
  );

  const onToggleRedact = useCallback(
    (next: boolean) => {
      setRedact(next);
      setActionError("");
      if (!payloads) return;
      if (!edited) {
        setDraft(next ? redactShareText(activeRaw).text : activeRaw);
      } else if (next) {
        setDraft((current) => redactShareText(current).text);
      }
    },
    [payloads, edited, activeRaw],
  );

  const onReset = useCallback(() => {
    if (!payloads) return;
    setEdited(false);
    setActionError("");
    setDraft(redact ? redactShareText(activeRaw).text : activeRaw);
  }, [payloads, redact, activeRaw]);

  /** Enforce mandatory privacy redaction immediately before copying or saving when enabled. */
  const prepareFinalMarkdown = useCallback((): string => {
    if (!redact) return draft;
    const checked = redactShareText(draft);
    if (checked.text !== draft) setDraft(checked.text);
    return checked.text;
  }, [redact, draft]);

  const onCopy = async () => {
    if (loading || !draft.trim()) return;
    setActionError("");
    const output = prepareFinalMarkdown();
    const ok = await robustCopy(output);
    if (ok) {
      setCopied(true);
      if (copiedTimer.current) clearTimeout(copiedTimer.current);
      copiedTimer.current = setTimeout(() => setCopied(false), 2000);
      pushToast("success", t("ide_threads.share_run.copied_toast"));
    } else {
      const msg = t("ide_threads.share_run.copy_failed");
      setActionError(msg);
      pushToast("error", msg);
    }
  };

  const onSave = async () => {
    if (loading || saving || !draft.trim()) return;
    setSaving(true);
    setActionError("");
    try {
      const output = prepareFinalMarkdown();
      const rawTitle = payloads?.baseTitle || t("ide_threads.export.file_fallback");
      const safeTitle = redact ? redactShareText(rawTitle).text : rawTitle;
      const suffix = format === "summary" ? `-${t("ide_threads.share_run.file_suffix")}` : "";
      const filename = markdownFilename(`${safeTitle}${suffix}`, t("ide_threads.export.file_fallback"));
      const native = await loadCapabilities().then((caps) => caps.native_file_actions, () => false);
      const savedPath = await saveOrDownload({
        filename,
        text: output,
        mime: mimeFor("markdown"),
        native,
        strict: true,
      });
      if (savedPath) {
        pushToast("success", `${t("session_detail.saved_to_downloads")} ${savedPath}`, {
          filePath: savedPath,
          filename,
        });
      } else {
        pushToast("success", fill(t("ide_threads.share_run.saved_toast"), { filename }));
      }
    } catch (err) {
      console.warn("share run summary save failed", err);
      const msg = t("ide_threads.share_run.save_failed");
      setActionError(msg);
      pushToast("error", msg);
    } finally {
      setSaving(false);
    }
  };

  const canAct = !loading && !saving && !loadError && draft.trim().length > 0;
  const shownCounts = edited
    ? {
        secrets: detectedCounts.secrets + draftSensitiveCounts.secrets,
        paths: detectedCounts.paths + draftSensitiveCounts.paths,
        emails: detectedCounts.emails + draftSensitiveCounts.emails,
        total: detectedCounts.total + draftSensitiveCounts.total,
      }
    : detectedCounts;

  return <Dialog.Root open={open} onOpenChange={(next) => { if (!saving) onOpenChange(next); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[80] bg-background/70 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0" />
      <Dialog.Content data-testid="share-run-dialog"
        className="fixed left-1/2 top-1/2 z-[90] flex max-h-[88vh] w-[min(640px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95">
        <div className="flex items-start gap-3.5">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent/15 text-accent">
            <Share2 className="h-[18px] w-[18px]" aria-hidden />
          </div>
          <div className="min-w-0 flex-1">
            <Dialog.Title className="text-base font-semibold">{t("ide_threads.share_run.dialog_title")}</Dialog.Title>
            <Dialog.Description className="mt-1 text-sm leading-relaxed text-muted-foreground">
              {t("ide_threads.share_run.dialog_description")}
            </Dialog.Description>
          </div>
        </div>

        {target.kind === "thread" && (
          <div role="tablist" aria-label={t("ide_threads.share_run.dialog_title")}
            className="mt-4 inline-flex self-start rounded-lg border border-border bg-card p-0.5">
            {(["summary", "transcript"] as const).map((tab) => {
              const active = format === tab;
              return <button key={tab} type="button" role="tab" aria-selected={active}
                data-testid={`share-run-tab-${tab}`}
                disabled={loading}
                onClick={() => onSwitchFormat(tab)}
                className={cn(
                  "rounded-md px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
                  active ? "bg-secondary text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                )}>
                {t(tab === "summary" ? "ide_threads.share_run.tab_summary" : "ide_threads.share_run.tab_transcript")}
              </button>;
            })}
          </div>
        )}

        <div className="mt-4 flex min-h-0 flex-1 flex-col gap-3">
          <div className={cn(
            "rounded-xl border px-3.5 py-2.5 transition-colors",
            redact
              ? "border-border bg-card"
              : "border-warning/50 bg-warning/10",
          )}>
            <label className="flex cursor-pointer items-start gap-2.5 text-sm">
              <input type="checkbox" checked={redact} onChange={(event) => onToggleRedact(event.target.checked)}
                data-testid="share-run-redact-toggle"
                className="mt-0.5 h-4 w-4 shrink-0 rounded border-border accent-accent" />
              <span className="min-w-0 flex-1">
                <span className="block font-medium text-foreground">{t("ide_threads.share_run.redact_toggle")}</span>
                <span className="mt-0.5 block text-xs text-muted-foreground">{t("ide_threads.share_run.redact_hint")}</span>
              </span>
            </label>
            {!loading && !loadError && (
              <div data-testid="share-run-redact-status"
                className={cn(
                  "mt-2 flex items-center gap-1.5 border-t border-border/60 pt-2 text-xs",
                  redact ? "text-muted-foreground" : "text-warning",
                )}>
                {redact
                  ? <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-success" aria-hidden />
                  : <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-warning" aria-hidden />}
                <span>
                  {redact
                    ? (shownCounts.total > 0
                        ? fill(t("ide_threads.share_run.redacted_count"), {
                            count: shownCounts.total,
                            secrets: shownCounts.secrets,
                            paths: shownCounts.paths,
                            emails: shownCounts.emails,
                          })
                        : t("ide_threads.share_run.redacted_none"))
                    : (draftSensitiveCounts.total > 0
                        ? fill(t("ide_threads.share_run.redact_off_detected"), { count: draftSensitiveCounts.total })
                        : t("ide_threads.share_run.redact_off_warning"))}
                </span>
              </div>
            )}
          </div>

          {loading ? (
            <div role="status" data-testid="share-run-loading"
              className="flex min-h-[220px] flex-col items-center justify-center gap-2 rounded-xl border border-border bg-background text-sm text-muted-foreground">
              <Loader2 className="h-5 w-5 animate-spin" aria-hidden />
              <span>{t("ide_threads.share_run.loading")}</span>
            </div>
          ) : loadError ? (
            <div role="alert" data-testid="share-run-error"
              className="flex min-h-[180px] flex-col items-center justify-center gap-3 rounded-xl border border-destructive/40 bg-destructive/5 px-4 text-center">
              <p className="text-sm text-destructive">{loadError}</p>
              <button type="button" data-testid="share-run-retry" onClick={() => setReloadNonce((n) => n + 1)}
                className="rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-medium text-foreground hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                {t("common.retry")}
              </button>
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col gap-1.5">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor="share-run-preview" className="text-xs font-medium text-muted-foreground">
                  {t("ide_threads.share_run.preview_label")}
                </label>
                {edited && (
                  <button type="button" data-testid="share-run-reset" onClick={onReset}
                    className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                    <RotateCcw className="h-3 w-3" aria-hidden />
                    {t("ide_threads.share_run.reset")}
                  </button>
                )}
              </div>
              <textarea id="share-run-preview" data-testid="share-run-preview"
                value={draft}
                onChange={(event) => {
                  setDraft(event.target.value);
                  setEdited(true);
                  setCopied(false);
                }}
                spellCheck={false}
                className="min-h-[240px] flex-1 resize-y rounded-xl border border-border bg-background p-3 font-mono text-xs leading-relaxed text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring" />
            </div>
          )}

          {actionError && <p role="alert" data-testid="share-run-action-error" className="text-xs text-destructive">{actionError}</p>}
        </div>

        <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
          <button type="button" disabled={saving} onClick={() => onOpenChange(false)}
            className="rounded-lg px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {t("common.close")}
          </button>
          <button type="button" data-testid="share-run-save" disabled={!canAct}
            onClick={() => void onSave()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm font-medium text-foreground hover:bg-secondary disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <FileDown className="h-3.5 w-3.5" aria-hidden />}
            {t("ide_threads.share_run.save")}
          </button>
          <button type="button" data-testid="share-run-copy" disabled={!canAct}
            onClick={() => void onCopy()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3.5 py-1.5 text-sm font-medium text-accent-foreground hover:opacity-90 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {copied ? <Check className="h-3.5 w-3.5" aria-hidden /> : <Copy className="h-3.5 w-3.5" aria-hidden />}
            {copied ? t("ide_threads.share_run.copied") : t("ide_threads.share_run.copy")}
          </button>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
