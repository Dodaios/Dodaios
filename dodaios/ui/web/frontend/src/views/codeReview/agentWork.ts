import { useEffect, useMemo } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { fetchAgentChatSessions, type AgentChatSession } from "@/lib/agentChatApi";
import { fetchWorkspacePanes, type WorkspacePaneRow } from "@/lib/agenticIdeApi";
import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import { useThreadMarks } from "@/components/agentic/threads/threadMarks";
import { chatProviderLabel } from "@/lib/boardInsights";
import { useT } from "@/i18n";
import { folderViewId } from "@/store/panelWorkspace";
import { fetchBranchContents, fetchBranchFileDiff } from "@/components/agentic/sidePanel/git/gitOverviewApi";
import { errorKey, read, type Check, type Commit, type Ref } from "./api";

export type Card = {
  id: string; thread?: string; pane?: string; workspace?: string; paneKey?: string;
  title: string; agent: string; provider: string; mark: string; model: string; time: number; folder: string;
  description: string; pulls: Ref[]; remote?: boolean;
};
type Session = Pick<AgentChatSession, "session_id" | "cwd" | "provider" | "title" | "cli_title" | "updated_ms" | "model" | "computer_id"> & { pulls?: Ref[]; preview?: string };
type Page = { sessions: Session[]; more: boolean };
export type LocalFile = { commit?: string; path: string; added: number | null; removed: number | null; status: string };
export type Work = {
  branch?: string; head?: string; repo?: string; commits?: Commit[];
  localMain?: boolean | null; githubMain?: boolean | null; files?: LocalFile[];
  checks?: Check[]; pending?: LocalFile[]; partial?: boolean; legacy?: boolean;
};

export function useLabels() {
  const t = useT();
  return (key: string) => t("agent_reviews." + key);
}

export function asThread(s: Session): Card {
  return { id: "thread:" + s.session_id, thread: s.session_id, time: s.updated_ms,
    title: s.cli_title || s.title, agent: chatProviderLabel(s.provider), provider: s.provider, mark: s.provider,
    folder: s.cwd, model: s.model, remote: Boolean(s.computer_id), pulls: s.pulls ?? [],
    description: s.preview && s.preview !== s.title ? s.preview : "" };
}

function asPane(p: WorkspacePaneRow): Card {
  return { id: "pane:" + p.workspace_id + ":" + p.history_id, pane: p.history_id, workspace: p.workspace_id, paneKey: p.key,
    agent: p.display_name || chatProviderLabel(p.agent), provider: p.agent, mark: p.agent, model: "",
    title: p.recap || p.last_prompt || p.name, description: p.workspace_name, folder: p.folder,
    time: (p.last_prompt_at ?? p.started_at ?? 0) * 1000, pulls: [] };
}

async function threads(offset: number, search: string): Promise<Page> {
  try {
    const page = await read<Page>("/threads", { offset, search });
    if (Array.isArray(page.sessions)) return page;
  } catch (reason) {
    if (errorKey(reason) !== "unavailable") throw reason;
  }
  const sessions = (await fetchAgentChatSessions(1000, "agent")) ?? [];
  return { sessions: sessions.filter((s) => matches(asThread(s), search)), more: false };
}

const matches = (c: Card, search: string) => [c.title, c.agent, c.model, c.folder, c.provider].join(" ").toLowerCase().includes(search.toLowerCase());

export function useCards(search: string) {
  const marks = useThreadMarks();
  const sessions = useThreadChatStore((state) => state.sessions);
  const titles = useMemo(() => new Map(sessions.map((s) => [s.session_id, s.cli_title])), [sessions]);
  useEffect(() => {
    // A standalone review can open without the thread sidebar.
    const chat = useThreadChatStore.getState();
    if (!chat.catalog) void chat.loadCatalog();
  }, []);
  const list = useInfiniteQuery({
    queryKey: ["code-review", "agents", search], initialPageParam: 0,
    queryFn: ({ pageParam }) => threads(pageParam, search),
    getNextPageParam: (last, pages) => last.more ? pages.reduce((n, p) => n + p.sessions.length, 0) : undefined,
    refetchInterval: 30_000, retry: false,
  });
  const terminals = useQuery({ queryKey: ["code-review", "panes"], queryFn: fetchWorkspacePanes, retry: false, refetchInterval: 30_000 });
  const cards = [
    ...(list.data?.pages.flatMap((page) => page.sessions.map((session) => {
      const card = asThread({ ...session, cli_title: titles.get(session.session_id) || session.cli_title });
      const mark = marks.get(card.provider);
      return mark ? { ...card, agent: mark.label, mark: mark.agent } : card;
    })) ?? []),
    ...(terminals.data?.panes ?? []).filter((p) => p.agent && p.history_id && p.accepts_prompts).map(asPane).filter((c) => matches(c, search)),
  ].sort((a, b) => b.time - a.time);
  return { cards, list, waiting: list.isLoading || terminals.isLoading };
}

function source(card: Card) {
  return card.thread ? { thread: card.thread, workspace: "", pane: "" } :
    { thread: "", workspace: card.workspace ?? "", pane: card.pane ?? "" };
}

export async function fetchWork(card: Card, branch: string): Promise<Work> {
  try { return await read<Work>("/work", source(card)); }
  catch (reason) {
    if (errorKey(reason) !== "unavailable") throw reason;
    if (!card.folder || card.remote || !branch || branch === "main") return {};
    const data = await fetchBranchContents(folderViewId(card.folder), branch, "main", false);
    if (!data.available) return {};
    return { branch, legacy: true, partial: data.files_truncated || data.commits_truncated,
      commits: data.commits.map((c) => ({ oid: c.sha, messageHeadline: c.subject, author: { name: c.author }, timestamp: c.committed_at })),
      files: data.files };
  }
}

export function localDiff(card: Card, work: Work, path: string, pending: boolean) {
  if (work.legacy) return fetchBranchFileDiff(folderViewId(card.folder), work.branch!, "main", false, path);
  return read<Awaited<ReturnType<typeof fetchBranchFileDiff>>>("/work", {
    ...source(card), file: path, revision: work.head!, pending: Number(pending),
  });
}
