import { useEffect, useMemo, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ArrowLeftRight, FolderGit2, Loader2, MessagesSquare, RefreshCw } from "lucide-react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { handoverAgentChatSession } from "@/lib/threadSessionsApi";
import { effortLadder, snapEffort } from "@/lib/effortLadder";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { joinProviderOptions, type ComposerDraft } from "@/store/agentChat";
import { foldBuildMode, foldPermissionMode } from "@/store/agentChatDraft";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { AgentModelPicker, EffortPicker, modelsOf } from "./ThreadPickers";
import { threadAgents, useThreadChat, useThreadChatStore } from "./threadModel";

export type HandoverTargetMode = "in_place" | "new_thread";

/**
 * Explicit Context Handover dialog opened from a thread's header menu:
 * choose any connected coding agent/model, continue in this thread or fork
 * into a new thread (optionally in a fresh git worktree), and either prepare
 * the handover for the composer or hand over and continue immediately.
 */
export function ContextHandoverDialog({
  open,
  onOpenChange,
  session,
  projectId,
  title,
  folder,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  session: AgentChatSession;
  projectId: string;
  title: string;
  folder: string;
}) {
  const t = useT();
  const chat = useThreadChat();
  const pushToast = useEventStore((state) => state.pushToast);
  const catalog = chat((state) => state.catalog);
  const connections = chat((state) => state.connections);
  const liveModels = chat((state) => state.liveModels);

  const providers = useMemo(
    () => threadAgents(catalog ? joinProviderOptions(catalog.providers, connections) : []),
    [catalog, connections],
  );

  const defaultTarget = useMemo(() => {
    const other = providers.find((row) => row.connected && row.id !== session.provider);
    if (other) return { provider: other.id, model: other.default_model, effort: other.default_effort };
    const same = providers.find((row) => row.id === session.provider);
    return {
      provider: session.provider,
      model: session.model || same?.default_model || "",
      effort: session.effort || same?.default_effort || "",
    };
  }, [providers, session.provider, session.model, session.effort]);

  const [targetProvider, setTargetProvider] = useState(defaultTarget.provider);
  const [targetModel, setTargetModel] = useState(defaultTarget.model);
  const [targetEffort, setTargetEffort] = useState(defaultTarget.effort);
  const [targetSpeed, setTargetSpeed] = useState("");
  const [mode, setMode] = useState<HandoverTargetMode>("in_place");
  const [worktree, setWorktree] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [submitting, setSubmitting] = useState<"prepare" | "continue" | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    setTargetProvider(defaultTarget.provider);
    setTargetModel(defaultTarget.model);
    setTargetEffort(defaultTarget.effort);
    setTargetSpeed("");
    setMode("in_place");
    setWorktree(false);
    setPrompt("");
    setSubmitting(null);
    setError("");
    chat.getState().refreshCatalog();
  }, [open, defaultTarget.provider, defaultTarget.model, defaultTarget.effort, chat]);

  const pickedProvider = providers.find((row) => row.id === targetProvider) ?? null;

  const pickerDraft: ComposerDraft = useMemo(
    () => ({
      provider: targetProvider,
      model: targetModel,
      effort: targetEffort,
      speed: targetSpeed,
      // The source thread's mode folds onto the TARGET's ladder: a word the
      // new runner does not offer (another CLI's "full-access") never shows.
      permissionMode: foldPermissionMode(session.permission_mode, pickedProvider),
      buildMode: foldBuildMode(session.build_mode ?? "", pickedProvider),
      cwd: folder,
      computerId: "",
    }),
    [targetProvider, targetModel, targetEffort, targetSpeed, session.permission_mode, session.build_mode, folder, pickedProvider],
  );

  const onPickModel = (nextProvider: string, nextModel: string) => {
    const row = providers.find((entry) => entry.id === nextProvider) ?? null;
    setTargetProvider(nextProvider);
    setTargetModel(nextModel || row?.default_model || "");
    if (nextProvider !== targetProvider) {
      setTargetSpeed("");
      const ladder = row ? effortLadder(row, modelsOf(row, liveModels), nextModel) : [];
      setTargetEffort(row ? snapEffort(row.default_effort, ladder, row.default_effort) : "");
      void chat.getState().loadModels(nextProvider);
    }
  };

  const runHandover = async (sendNow: boolean) => {
    if (submitting || !pickedProvider?.connected) return;
    setSubmitting(sendNow ? "continue" : "prepare");
    setError("");
    try {
      const result = await handoverAgentChatSession(session.session_id, {
        provider: targetProvider,
        model: targetModel,
        effort: targetEffort,
        speed: targetSpeed,
        mode,
        worktree: mode === "new_thread" && worktree,
        title: mode === "new_thread" ? fill(t("ide_threads.handover.new_title"), { thread: title }) : "",
        prompt: prompt.trim(),
        send_now: sendNow,
      });
      await useThreadChatStore.getState().loadSessions();
      if (mode === "new_thread" && result.session_id !== session.session_id) {
        useIdeThreadsStore.getState().openThread(result.session_id, projectId);
      } else {
        // Keep the active column in sync even if the WebSocket frame lags slightly.
        const resultProvider = providers.find((row) => row.id === result.provider) ?? null;
        chat.setState((state) => (
          state.activeSessionId === result.session_id
            ? {
                activeSession: { ...state.activeSession, ...result },
                draft: {
                  ...state.draft,
                  provider: result.provider,
                  model: result.model,
                  effort: result.effort,
                  speed: result.speed ?? "",
                  permissionMode: foldPermissionMode(result.permission_mode, resultProvider),
                  buildMode: foldBuildMode(result.build_mode ?? "", resultProvider),
                },
              }
            : state
        ));
      }
      onOpenChange(false);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setError(msg);
      pushToast("error", msg);
    } finally {
      setSubmitting(null);
    }
  };

  const canSubmit = Boolean(pickedProvider?.connected) && submitting === null;

  return <Dialog.Root open={open} onOpenChange={(next) => { if (!submitting) onOpenChange(next); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[80] bg-background/70 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0" />
      <Dialog.Content data-testid="context-handover-dialog"
        className="fixed left-1/2 top-1/2 z-[90] w-[min(500px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95">
        <div className="flex items-start gap-3.5">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent/15 text-accent">
            <ArrowLeftRight className="h-[18px] w-[18px]" aria-hidden />
          </div>
          <div className="min-w-0 flex-1">
            <Dialog.Title className="text-base font-semibold">{t("ide_threads.handover.dialog_title")}</Dialog.Title>
            <Dialog.Description className="mt-1 text-sm leading-relaxed text-muted-foreground">
              {t("ide_threads.handover.dialog_description")}
            </Dialog.Description>
          </div>
        </div>

        <div className="mt-4 space-y-4">
          <div>
            <p className="mb-1.5 text-xs font-medium text-muted-foreground">{t("ide_threads.handover.target_label")}</p>
            <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-border bg-card px-2 py-1.5">
              <AgentModelPicker providers={providers} liveModels={liveModels} draft={pickerDraft}
                lockedProvider={null} testId="handover-target-picker"
                onOpen={() => chat.getState().refreshCatalog()}
                onPick={onPickModel} />
              <EffortPicker provider={pickedProvider} draft={pickerDraft} liveModels={liveModels} separated
                onPick={setTargetEffort} onPickSpeed={setTargetSpeed} />
            </div>
          </div>

          <div role="radiogroup" aria-label={t("ide_threads.handover.where_label")} className="grid grid-cols-2 gap-2">
            {([
              { id: "in_place" as const, Icon: RefreshCw, title: t("ide_threads.handover.mode_in_place"), body: t("ide_threads.handover.mode_in_place_hint") },
              { id: "new_thread" as const, Icon: MessagesSquare, title: t("ide_threads.handover.mode_new_thread"), body: t("ide_threads.handover.mode_new_thread_hint") },
            ]).map(({ id, Icon, title: label, body }) => {
              const active = mode === id;
              return <button key={id} type="button" role="radio" aria-checked={active}
                data-testid={`handover-mode-${id}`}
                onClick={() => setMode(id)}
                className={cn(
                  "flex flex-col items-start gap-1 rounded-xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active ? "border-accent bg-accent/10 text-foreground" : "border-border bg-card text-muted-foreground hover:bg-secondary/60 hover:text-foreground",
                )}>
                <span className="flex items-center gap-1.5 text-sm font-medium text-foreground">
                  <Icon className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden />
                  {label}
                </span>
                <span className="text-xs leading-snug text-muted-foreground">{body}</span>
              </button>;
            })}
          </div>

          {mode === "new_thread" && folder && (
            <label className="flex cursor-pointer items-center gap-2 text-sm text-foreground">
              <input type="checkbox" checked={worktree} onChange={(e) => setWorktree(e.target.checked)}
                data-testid="handover-worktree"
                className="h-4 w-4 rounded border-border accent-accent" />
              <FolderGit2 className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
              <span>{t("ide_threads.handover.new_worktree")}</span>
            </label>
          )}

          <div>
            <label htmlFor="handover-prompt" className="mb-1.5 block text-xs font-medium text-muted-foreground">
              {t("ide_threads.handover.prompt_label")}
            </label>
            <textarea id="handover-prompt" rows={2} value={prompt} onChange={(e) => setPrompt(e.target.value)}
              data-testid="handover-prompt-input"
              placeholder={t("ide_threads.handover.prompt_placeholder")}
              className="w-full resize-none rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring" />
          </div>

          {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
        </div>

        <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
          <button type="button" disabled={submitting !== null} onClick={() => onOpenChange(false)}
            className="rounded-lg px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {t("common.cancel")}
          </button>
          <button type="button" data-testid="handover-submit-prepare" disabled={!canSubmit}
            onClick={() => void runHandover(false)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm font-medium text-foreground hover:bg-secondary disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {submitting === "prepare" && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
            {t("ide_threads.handover.action_prepare")}
          </button>
          <button type="button" data-testid="handover-submit-continue" disabled={!canSubmit}
            onClick={() => void runHandover(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3.5 py-1.5 text-sm font-medium text-accent-foreground hover:opacity-90 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {submitting === "continue" && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
            {prompt.trim() ? t("ide_threads.handover.action_send") : t("ide_threads.handover.action_continue")}
          </button>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
