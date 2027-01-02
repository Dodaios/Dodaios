import { useMemo, useRef, useState } from "react";
import { ArrowLeftRight, Check, ChevronRight, FolderGit2, Loader2 } from "lucide-react";
import {
  DEFAULT_HANDOVER_CONTINUE_PROMPT,
  pendingHandover,
  seatDisplayLabel,
} from "@/components/agentchat/contextHandover";
import type { Timeline } from "@/components/agentchat/reduce";
import { fill, useT } from "@/i18n";
import type { AgentChatSession, CuratedModel } from "@/lib/agentChatApi";
import { isProviderEnabled, offeredModels, useSavedDisabledProviders, useSavedHiddenModels } from "@/lib/agentProviderPrefs";
import { effortLadder, snapEffort } from "@/lib/effortLadder";
import { rankModels } from "@/lib/modelRanking";
import { cn } from "@/lib/utils";
import { joinProviderOptions, type ProviderOption } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { ProviderMark, agentName, modelsOf } from "./ThreadPickers";
import { ThreadMenuSearch, ThreadPopover } from "./ThreadPopover";
import { executeThreadHandover } from "./threadHandoverAction";
import { threadAgents, useThreadChat } from "./threadModel";

export type HandoverChipMode = "in_place" | "new_thread";

export interface ThreadHandoverTarget {
  session: AgentChatSession;
  projectId: string;
  title: string;
  folder: string;
  timeline: Timeline;
}

interface ModelRow {
  provider: ProviderOption;
  id: string;
  label: string;
  note?: string;
}

function modelRowsFor(
  provider: ProviderOption,
  liveModels: Record<string, CuratedModel[]>,
  currentProvider: string,
  currentModel: string,
  savedHidden: Record<string, string[]> | null,
): { current: ModelRow[]; older: ModelRow[] } {
  const active = provider.id === currentProvider ? currentModel : "";
  const raw = offeredModels(provider, modelsOf(provider, liveModels), active, savedHidden).filter(
    (entry) => entry.id,
  );
  const toRow = (entry: CuratedModel): ModelRow => ({
    provider,
    id: entry.id,
    label: entry.label || entry.id,
    note: entry.note,
  });
  const ranked = rankModels(raw);
  if (ranked.current.length === 0 && ranked.older.length === 0) {
    return {
      current: [{ provider, id: "", label: agentName(provider) }],
      older: [],
    };
  }
  return {
    current: ranked.current.map(toRow),
    older: ranked.older.map(toRow),
  };
}

/**
 * Context Handover action placed beside the dictation mic and send button in
 * `ThreadComposer`. Idle it is a compact round icon button matching the mic;
 * clicking it opens a self-contained upward popover with every connected coding
 * agent & model, This thread / New thread (+ git worktree), and an optional
 * next instruction. When a handover is already armed (e.g. after switching
 * agents in the composer picker), the icon highlights and a compact Continue
 * pill appears beside it.
 */
export function ThreadHandoverChip({
  session,
  projectId,
  title,
  folder,
  timeline,
  locked,
}: ThreadHandoverTarget & {
  locked: boolean;
}) {
  const t = useT();
  const chat = useThreadChat();
  const pushToast = useEventStore((state) => state.pushToast);
  const catalog = chat((state) => state.catalog);
  const connections = chat((state) => state.connections);
  const liveModels = chat((state) => state.liveModels);
  const busy = chat((state) => state.busy);
  const savedHidden = useSavedHiddenModels((state) => state.hidden);
  const savedDisabled = useSavedDisabledProviders((state) => state.disabled);

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeAgentId, setActiveAgentId] = useState("");
  const [targetProvider, setTargetProvider] = useState("");
  const [targetModel, setTargetModel] = useState("");
  const [mode, setMode] = useState<HandoverChipMode>("in_place");
  const [worktree, setWorktree] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [showOlder, setShowOlder] = useState(false);
  const [submitting, setSubmitting] = useState<"prepare" | "continue" | null>(null);
  const [error, setError] = useState("");
  const anchor = useRef<HTMLButtonElement | null>(null);

  const providers = useMemo(
    () => threadAgents(catalog ? joinProviderOptions(catalog.providers, connections) : []),
    [catalog, connections],
  );
  const connected = useMemo(
    () => providers.filter(
      (row) => row.connected && isProviderEnabled(row, savedDisabled) && (!row.successor || row.cli_installed !== false || row.id === session.provider),
    ),
    [providers, savedDisabled, session.provider],
  );
  const pending = useMemo(
    () => (!locked ? pendingHandover(session, timeline, providers, liveModels) : null),
    [locked, session, timeline, providers, liveModels],
  );

  const pickDefaultModel = (row: ProviderOption | undefined): string => {
    if (!row) return "";
    if (row.default_model) return row.default_model;
    const rows = modelRowsFor(row, liveModels, session.provider, session.model, savedHidden);
    return rows.current[0]?.id ?? "";
  };

  const openPopover = () => {
    const initial =
      (pending ? connected.find((row) => row.id === pending.toProvider) : undefined)
      ?? connected.find((row) => row.id !== session.provider)
      ?? connected[0];
    const nextProvider = initial?.id ?? "";
    const nextModel =
      pending && nextProvider === pending.toProvider
        ? pending.toModel || pickDefaultModel(initial)
        : nextProvider === session.provider
          ? session.model || pickDefaultModel(initial)
          : pickDefaultModel(initial);
    setActiveAgentId(nextProvider);
    setTargetProvider(nextProvider);
    setTargetModel(nextModel);
    setQuery("");
    setMode("in_place");
    setWorktree(false);
    setPrompt("");
    setShowOlder(false);
    setSubmitting(null);
    setError("");
    setOpen(true);
    chat.getState().refreshCatalog();
    if (nextProvider) void chat.getState().loadModels(nextProvider);
  };

  const activeAgent = connected.find((row) => row.id === activeAgentId) ?? connected[0] ?? null;
  const pickedProvider = connected.find((row) => row.id === targetProvider) ?? null;

  const needle = query.trim().toLowerCase();
  const activeModels = useMemo(
    () => (activeAgent
      ? modelRowsFor(activeAgent, liveModels, session.provider, session.model, savedHidden)
      : { current: [], older: [] }),
    [activeAgent, liveModels, session.provider, session.model, savedHidden],
  );
  const searchMatches = useMemo<ModelRow[]>(() => {
    if (!needle) return [];
    const out: ModelRow[] = [];
    for (const row of connected) {
      const name = agentName(row).toLowerCase();
      const { current, older } = modelRowsFor(row, liveModels, session.provider, session.model, savedHidden);
      for (const item of [...current, ...older]) {
        const hay = `${item.label} ${item.id} ${name} ${row.id}`.toLowerCase();
        if (hay.includes(needle)) out.push(item);
      }
    }
    return out;
  }, [needle, connected, liveModels, session.provider, session.model, savedHidden]);

  const selectAgent = (row: ProviderOption) => {
    setActiveAgentId(row.id);
    setShowOlder(false);
    void chat.getState().loadModels(row.id);
    if (row.id !== targetProvider) {
      setTargetProvider(row.id);
      setTargetModel(pickDefaultModel(row));
    }
  };

  const selectModel = (row: ModelRow) => {
    setActiveAgentId(row.provider.id);
    setTargetProvider(row.provider.id);
    setTargetModel(row.id);
  };

  const continuePending = () => {
    if (locked || busy || !pending) return;
    const current = providers.find((row) => row.id === session.provider);
    if (!current?.connected) {
      pushToast("error", t("ide_threads.choose_connected_agent"));
      return;
    }
    void chat.getState().send(DEFAULT_HANDOVER_CONTINUE_PROMPT, []);
  };

  const runHandover = async (sendNow: boolean) => {
    if (submitting || !pickedProvider?.connected) return;
    setSubmitting(sendNow ? "continue" : "prepare");
    setError("");
    try {
      const ladder = effortLadder(pickedProvider, modelsOf(pickedProvider, liveModels), targetModel);
      const effort = snapEffort(
        pickedProvider.id === session.provider ? session.effort : pickedProvider.default_effort,
        ladder,
        pickedProvider.default_effort,
      );
      await executeThreadHandover({
        chat,
        sessionId: session.session_id,
        projectId,
        input: {
          provider: targetProvider,
          model: targetModel,
          effort,
          mode,
          worktree: mode === "new_thread" && Boolean(folder) && worktree,
          title: mode === "new_thread" ? fill(t("ide_threads.handover.new_title"), { thread: title }) : "",
          prompt: prompt.trim(),
          send_now: sendNow,
        },
      });
      setOpen(false);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setError(msg);
      pushToast("error", msg);
    } finally {
      setSubmitting(null);
    }
  };

  const targetSummary = pickedProvider
    ? seatDisplayLabel(pickedProvider.id, targetModel, providers, liveModels)
    : "";
  const canSubmit = Boolean(pickedProvider?.connected) && submitting === null;

  const chipTitle = locked
    ? t("ide_threads.hint_turn_running")
    : pending
      ? pending.kind === "provider_switch" && pending.fromLabel !== pending.toLabel
        ? fill(t("ide_threads.handover.banner_switch"), { from: pending.fromLabel, to: pending.toLabel })
        : fill(t("ide_threads.handover.banner_fresh"), { to: pending.toLabel })
      : t("ide_threads.handover.chip_title");

  return <>
    <div className="flex shrink-0 items-center gap-1">
      {pending && (
        <button type="button" data-testid="thread-handover-continue" disabled={locked || busy}
          onClick={continuePending}
          title={chipTitle}
          className="inline-flex h-8 shrink-0 items-center rounded-full bg-accent/15 px-2.5 text-xs font-medium text-accent transition-colors hover:bg-accent/25 disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {t("ide_threads.handover.continue_now")}
        </button>
      )}
      <button ref={anchor} type="button" disabled={locked} aria-haspopup="dialog" aria-expanded={open}
        aria-label={t("ide_threads.handover.dialog_title")}
        data-testid="thread-handover-chip" title={chipTitle}
        onClick={() => (open ? setOpen(false) : openPopover())}
        className={cn(
          "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-strong",
          pending
            ? "bg-accent/15 text-accent hover:bg-accent/25"
            : "text-muted-foreground hover:bg-secondary hover:text-foreground",
        )}>
        <ArrowLeftRight aria-hidden className="h-4 w-4" />
      </button>
    </div>

    <ThreadPopover anchor={anchor} open={open} onClose={() => { if (!submitting) setOpen(false); }}
      align="end" side="top" width={368} label={t("ide_threads.handover.dialog_title")} className="p-0">
      <div data-testid="thread-handover-popover" className="flex flex-col">
        <div className="flex items-center justify-between gap-2 border-b border-border px-2.5 py-2">
          <span className="flex min-w-0 items-center gap-1.5 text-xs font-semibold text-foreground-strong">
            <ArrowLeftRight aria-hidden className="h-3.5 w-3.5 shrink-0 text-accent" />
            <span className="truncate">{t("ide_threads.handover.dialog_title")}</span>
          </span>
          <div role="radiogroup" aria-label={t("ide_threads.handover.where_label")}
            className="inline-flex shrink-0 rounded-lg border border-border bg-secondary/50 p-0.5 text-[11px]">
            {([
              { id: "in_place" as const, label: t("ide_threads.handover.mode_in_place") },
              { id: "new_thread" as const, label: t("ide_threads.handover.mode_new_thread") },
            ]).map(({ id, label }) => {
              const active = mode === id;
              return <button key={id} type="button" role="radio" aria-checked={active}
                data-testid={`handover-chip-mode-${id}`}
                onClick={() => setMode(id)}
                className={cn(
                  "rounded-md px-2 py-0.5 font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
                )}>
                {label}
              </button>;
            })}
          </div>
        </div>

        <ThreadMenuSearch value={query} onChange={setQuery}
          placeholder={t("ide_threads.handover.search_placeholder")} testId="handover-chip-search" />

        {connected.length === 0 ? (
          <p className="px-3 py-5 text-center text-xs text-muted-foreground">
            {t("ide_threads.handover.no_connected")}
          </p>
        ) : (
          <div className="flex h-[200px] min-h-0">
            {!needle && (
              <div role="tablist" aria-label={t("ide_threads.handover.target_label")}
                className="flex w-11 shrink-0 flex-col items-center gap-1 overflow-y-auto border-r border-border py-1.5 scrollbar-jarvis">
                {connected.map((row) => {
                  const selected = row.id === activeAgent?.id;
                  return <button key={row.id} type="button" role="tab" aria-selected={selected}
                    aria-label={agentName(row)} title={agentName(row)}
                    data-testid={`handover-agent-${row.id}`}
                    onClick={() => selectAgent(row)}
                    className={cn(
                      "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      selected ? "bg-secondary text-foreground ring-1 ring-border" : "text-muted-foreground hover:bg-secondary/60 hover:text-foreground",
                    )}>
                    <ProviderMark provider={row} />
                  </button>;
                })}
              </div>
            )}

            <div role="listbox" aria-label={t("ide_threads.handover.target_label")}
              className="min-w-0 flex-1 overflow-y-auto p-1 scrollbar-jarvis">
              {needle ? (
                searchMatches.length === 0 ? (
                  <p className="px-2.5 py-4 text-center text-xs text-muted-foreground">{t("ide_threads.no_matches")}</p>
                ) : searchMatches.map((row) => {
                  const selected = row.provider.id === targetProvider && row.id === targetModel;
                  return <ModelOptionButton key={`${row.provider.id}:${row.id}`} row={row} selected={selected} showAgent onSelect={selectModel} />;
                })
              ) : <>
                {activeAgent && (
                  <div className="px-2 pb-1 pt-0.5 text-[11px] font-medium text-muted-foreground">
                    {agentName(activeAgent)}
                  </div>
                )}
                {activeModels.current.map((row) => {
                  const selected = row.provider.id === targetProvider && row.id === targetModel;
                  return <ModelOptionButton key={`${row.provider.id}:${row.id}`} row={row} selected={selected} showAgent={false} onSelect={selectModel} />;
                })}
                {activeModels.older.length > 0 && <>
                  <button type="button" onClick={() => setShowOlder((was) => !was)}
                    className="mt-1 flex w-full items-center gap-1 rounded-md px-2 py-1 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground">
                    <ChevronRight aria-hidden className={cn("h-3 w-3 transition-transform", showOlder && "rotate-90")} />
                    <span>{t("agent_chat.older_models")}</span>
                  </button>
                  {showOlder && activeModels.older.map((row) => {
                    const selected = row.provider.id === targetProvider && row.id === targetModel;
                    return <ModelOptionButton key={`${row.provider.id}:${row.id}`} row={row} selected={selected} showAgent={false} onSelect={selectModel} />;
                  })}
                </>}
              </>}
            </div>
          </div>
        )}

        <div className="space-y-2 border-t border-border px-2.5 py-2">
          {mode === "new_thread" && folder && (
            <label className="flex cursor-pointer items-center gap-1.5 text-xs text-foreground">
              <input type="checkbox" checked={worktree} onChange={(e) => setWorktree(e.target.checked)}
                data-testid="handover-chip-worktree"
                className="h-3.5 w-3.5 rounded border-border accent-accent" />
              <FolderGit2 aria-hidden className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{t("ide_threads.handover.new_worktree")}</span>
            </label>
          )}

          <input type="text" value={prompt} onChange={(e) => setPrompt(e.target.value)}
            data-testid="handover-chip-prompt"
            placeholder={t("ide_threads.handover.prompt_placeholder")}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing && canSubmit) {
                e.preventDefault();
                void runHandover(true);
              }
            }}
            className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground outline-none placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring" />

          {error && <p role="alert" className="text-xs text-destructive">{error}</p>}

          <div className="flex items-center justify-between gap-2">
            <span className="min-w-0 truncate text-[11px] text-muted-foreground" title={targetSummary}>
              {targetSummary ? `→ ${targetSummary}` : ""}
            </span>
            <div className="flex shrink-0 items-center gap-1.5">
              <button type="button" data-testid="handover-chip-prepare" disabled={!canSubmit}
                onClick={() => void runHandover(false)}
                className="inline-flex h-7 items-center gap-1 rounded-md border border-border px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-secondary disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                {submitting === "prepare" && <Loader2 aria-hidden className="h-3 w-3 animate-spin" />}
                {t("ide_threads.handover.action_prepare")}
              </button>
              <button type="button" data-testid="handover-chip-continue" disabled={!canSubmit}
                onClick={() => void runHandover(true)}
                className="inline-flex h-7 items-center gap-1 rounded-md bg-accent px-2.5 text-xs font-medium text-accent-foreground transition-opacity hover:opacity-90 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                {submitting === "continue" && <Loader2 aria-hidden className="h-3 w-3 animate-spin" />}
                {prompt.trim() ? t("ide_threads.handover.action_send") : t("ide_threads.handover.action_continue")}
              </button>
            </div>
          </div>
        </div>
      </div>
    </ThreadPopover>
  </>;
}

function ModelOptionButton({
  row,
  selected,
  showAgent,
  onSelect,
}: {
  row: ModelRow;
  selected: boolean;
  showAgent: boolean;
  onSelect: (row: ModelRow) => void;
}) {
  return <button type="button" role="option" aria-selected={selected}
    onClick={() => onSelect(row)}
    className={cn(
      "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
      selected ? "bg-secondary font-medium text-foreground-strong" : "text-foreground hover:bg-secondary/70",
    )}>
    <span className="min-w-0 flex-1">
      <span className="block truncate">{row.label}</span>
      {(showAgent || row.note) && (
        <span className="mt-0.5 flex items-center gap-1 text-[11px] font-normal text-muted-foreground">
          {showAgent && <span className="inline-flex shrink-0 scale-[0.8]"><ProviderMark provider={row.provider} /></span>}
          <span className="truncate">
            {showAgent && row.note ? `${agentName(row.provider)} · ${row.note}` : showAgent ? agentName(row.provider) : row.note}
          </span>
        </span>
      )}
    </span>
    {selected && <Check aria-hidden className="h-3.5 w-3.5 shrink-0 text-accent" />}
  </button>;
}
