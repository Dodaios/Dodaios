import { useEffect, useMemo, useState, type ReactNode } from "react";
import { X } from "lucide-react";
import { shortModelLabel } from "@/components/agentchat/brainValue";
import { useModeText } from "@/components/agentchat/useModeText";
import { fill, useT } from "@/i18n";
import type { ChatAttachment } from "@/lib/agentChatApi";
import { fetchSiblingAccess, startSibling, type SiblingAccess } from "@/lib/threadSiblingsApi";
import { cn } from "@/lib/utils";
import { joinProviderOptions } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { AgentModelPicker, ProviderMark, agentName, modelsOf } from "./ThreadPickers";
import { threadAgents, useThreadChat, useThreadChatStore } from "./threadModel";

/** A further model that gets a new thread's first message. */
interface Pick {
  provider: string;
  model: string;
}

const NONE: readonly Pick[] = [];

/** What the composer needs of it. */
export interface FanOut {
  /** The plus beside the composer's own model pick. */
  add: ReactNode;
  /**
   * The message goes out: its further models leave the draft with its words, so
   * the next new thread starts without them. The answer is told how it went.
   */
  take: () => Settle;
}

/**
 * `sent`: thread `sessionId` of the first model has the message, now the others
 * get it; true when there are others. Otherwise they come back into the draft.
 */
type Settle = (sent: boolean, sessionId: string | null, text: string, attachments: ChatAttachment[]) => boolean;

/**
 * The same first message for several models. Each further model gets a thread
 * and a worktree of its own, so no two agents write to the same files, and
 * the threads open side by side. Only a new thread in a Git project on this
 * computer offers it (`enabled`).
 */
export function useAlsoModels({ enabled, project, base }: {
  enabled: boolean;
  project: { id: string; path: string } | null;
  /** The branch the worktrees start from; "" = the current one. */
  base: string;
}): FanOut & { count: number; tray: ReactNode } {
  const t = useT();
  const chat = useThreadChat();
  const draft = chat((state) => state.draft);
  const catalog = chat((state) => state.catalog);
  const connections = chat((state) => state.connections);
  const maxColumns = useIdeThreadsStore((state) => state.maxColumns);
  const liveModels = chat((state) => state.liveModels);
  const agents = useMemo(() => threadAgents(catalog ? joinProviderOptions(catalog.providers, connections) : []), [catalog, connections]);
  const projectId = project?.id ?? "";
  const [chosen, setChosen] = useState<{ projectId: string; picks: readonly Pick[] }>({ projectId: "", picks: NONE });
  const picks = enabled && chosen.projectId === projectId ? chosen.picks : NONE;
  const choose = (next: readonly Pick[]) => setChosen({ projectId, picks: next });

  // What each may do without asking. Not every agent has a mode as strict as the one picked.
  const modeText = useModeText();
  const [access, setAccess] = useState<Record<string, SiblingAccess> | null>({});
  const asked = picks.map((pick) => pick.provider).sort().join("\n");
  useEffect(() => {
    setAccess({});
    if (!asked || !draft.provider) return;
    const controller = new AbortController();
    const first = { provider: draft.provider, permissionMode: draft.permissionMode, buildMode: draft.buildMode, accountId: draft.accountId };
    fetchSiblingAccess(first, asked.split("\n"), controller.signal)
      .then(setAccess)
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        console.debug("sibling access: unavailable", error);
        setAccess(null);
      });
    return () => controller.abort();
  }, [asked, draft.provider, draft.permissionMode, draft.buildMode, draft.accountId]);

  const nameOf = (pick: Pick): string => {
    const agent = agents.find((row) => row.id === pick.provider);
    if (!agent) return pick.model || pick.provider;
    const model = modelsOf(agent, liveModels).find((row) => row.id === pick.model)?.label || pick.model;
    return model ? shortModelLabel(model, agentName(agent)) : agentName(agent);
  };

  const take = (): Settle => {
    if (picks.length) choose(NONE);
    return (sent, ...message) => {
      if (sent) return start(...message);
      // Never over models picked since.
      if (picks.length) setChosen((now) => (now.picks.length ? now : { projectId, picks }));
      return false;
    };
  };

  const start = (sessionId: string | null, text: string, attachments: ChatAttachment[]): boolean => {
    if (!picks.length || !project || !sessionId) return false;
    const { pushToast } = useEventStore.getState();
    pushToast("info", fill(t("ide_threads.also.starting"), { models: picks.map(nameOf).join(", ") }));
    void Promise.all(picks.map(async (pick) => {
      try {
        const thread = await startSibling(sessionId, { ...pick, folder: project.path, base, text, attachments });
        const threads = useIdeThreadsStore.getState();
        threads.rememberProject(thread.session_id, project.id);
        // Beside the first one, while the person still looks at it.
        if (chat.getState().activeSessionId === sessionId && !threads.selection.team) {
          threads.placeColumn({ sessionId: thread.session_id, projectId: project.id }, threads.split.length + 1);
        }
      } catch (error) {
        const reason = error instanceof Error ? error.message : String(error);
        pushToast("error", fill(t("ide_threads.also.failed"), { model: nameOf(pick), reason }), { ttlMs: 12_000 });
      }
    })).then(() => useThreadChatStore.getState().loadSessions());
    return true;
  };

  // With the first one, as many as fit side by side.
  const add = enabled && picks.length < maxColumns - 1 && agents.some((agent) => agent.connected)
    ? <AgentModelPicker providers={agents} liveModels={liveModels} draft={{ ...draft, provider: "", model: "" }} lockedProvider={null}
      adding={t("ide_threads.also.add")} testId="thread-also-add" onOpen={() => chat.getState().refreshCatalog()}
      onPick={(provider, model) => choose([...picks, { provider, model }])} />
    : null;

  const tray = picks.length > 0 ? <div data-testid="thread-also"
    className="relative mx-auto -mb-4 flex w-[calc(100%-2.75rem)] flex-wrap items-center gap-1.5 rounded-t-2xl border border-b-0 border-border bg-sidebar px-3 pb-[1.375rem] pt-1.5 text-xs text-muted-foreground">
    <span title={t("ide_threads.also.hint")}>{t("ide_threads.also.label")}</span>
    {picks.map((pick, index) => {
      const agent = agents.find((row) => row.id === pick.provider);
      // An access that could not be read is said, never left out.
      const may: SiblingAccess | undefined = access ? access[pick.provider] : { label: t("ide_threads.also.access_unknown"), description: "", more: true };
      const name = nameOf(pick);
      return <span key={index} data-testid="thread-also-model" className="flex h-6 min-w-0 items-center gap-1.5 rounded-md bg-secondary pl-1.5 text-foreground">
        {agent && <ProviderMark provider={agent} />}
        <span className="truncate" title={agent ? `${agentName(agent)} · ${name}` : name}>{name}</span>
        {may && <span title={[may.more && access && t("ide_threads.also.more_access"), may.modes?.map(modeText).join("\n") ?? may.description].filter(Boolean).join("\n")}
          className={cn("shrink-0", may.more ? "text-warning" : "text-muted-foreground")}>{may.label}</span>}
        <button type="button" aria-label={fill(t("ide_threads.also.remove"), { model: name })} title={fill(t("ide_threads.also.remove"), { model: name })}
          onClick={() => choose(picks.filter((_, at) => at !== index))}
          className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <X aria-hidden className="h-3 w-3" />
        </button>
      </span>;
    })}
  </div> : null;

  return { count: picks.length, add, tray, take };
}
