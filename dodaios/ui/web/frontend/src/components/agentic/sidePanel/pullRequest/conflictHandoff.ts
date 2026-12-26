import { useRef, useState } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { createAgentChatSession, sendAgentChatMessage } from "@/lib/agentChatApi";
import { fetchLinkedFolders, fetchRemotes, prepareGit } from "@/lib/gitApi";
import { useEventStore } from "@/store/events";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { rememberedSeat, useThreadChatStore } from "@/components/agentic/threads/threadModel";
import { threadShowing } from "@/components/agentic/useSessionGitHub";
import { openWebLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { urlOf, type Detail } from "@/views/codeReview/api";
import { usePrText } from "./pullRequestParts";

/** The local folder that holds `repo`, if one is connected. One git call per project: asked on use. */
export async function repoFolder(client: QueryClient, repo: string): Promise<string | undefined> {
  const folders = await client.fetchQuery({
    queryKey: ["git", "linked-folders"], queryFn: ({ signal }) => fetchLinkedFolders(signal), staleTime: 300_000,
  });
  return folders?.[repo.toLowerCase()];
}

/** The agent and model a new thread starts on: the last pick, else the newest thread's. */
function seat() {
  const picked = rememberedSeat();
  if (picked) return picked;
  const store = useThreadChatStore.getState();
  const newest = [...store.sessions].sort((a, b) => b.created_ms - a.created_ms)[0];
  return newest
    ? { provider: newest.provider, model: newest.model, effort: newest.effort, speed: newest.speed ?? "", permissionMode: newest.permission_mode }
    : { ...store.draft, speed: store.draft.speed ?? "" };
}

/**
 * "Resolve conflicts" hands the conflicts to a coding agent, the way every
 * other pull request task is done here: the thread that opened the pull
 * request gets the task, or a new thread on its branch, in a worktree of the
 * project's folder. GitHub's web editor is what is left without a folder.
 */
export function useConflictHandoff(pr: Detail) {
  const client = useQueryClient();
  const t = usePrText();
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const words = { number: pr.number, url: urlOf(pr), head: pr.headRefName, base: pr.baseRefName };
  const prompt = (where: "conflicts_here" | "conflicts_there") =>
    [t("conflicts_intro", words), t(where, words), t("conflicts_task", words)].join("\n");
  const start = async () => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    const toast = useEventStore.getState().pushToast;
    try {
      const owner = pr.agents?.[0]?.thread || threadShowing(pr.repo, pr.number);
      if (owner) {
        await sendAgentChatMessage(owner, prompt("conflicts_there"));
        openCodingThread(owner);
        return;
      }
      const fork = !!pr.headRepository && pr.headRepository.nameWithOwner.toLowerCase() !== pr.repo.toLowerCase();
      const folder = fork || !pr.headRef ? undefined : await repoFolder(client, pr.repo);
      if (!folder) {
        toast("info", t("conflicts_on_github", { repo: pr.repo }));
        openWebLink(urlOf(pr) + "/conflicts");
        return;
      }
      await fetchRemotes(folder);
      const place = await prepareGit(folder, { mode: "new_worktree", branch: pr.headRefName, base: `origin/${pr.headRefName}` });
      const agent = seat();
      if (!agent.provider) throw new Error(t("conflicts_no_agent"));
      const session = await createAgentChatSession({
        provider: agent.provider, model: agent.model, effort: agent.effort, ...(agent.speed ? { speed: agent.speed } : {}),
        permission_mode: agent.permissionMode, cwd: place.folder, surface: "agent",
      });
      await sendAgentChatMessage(session.session_id, prompt("conflicts_here"));
      openCodingThread(session.session_id);
    } catch (error) {
      toast("error", error instanceof Error ? error.message : String(error));
    } finally {
      running.current = false;
      setBusy(false);
    }
  };
  return { busy, start };
}
