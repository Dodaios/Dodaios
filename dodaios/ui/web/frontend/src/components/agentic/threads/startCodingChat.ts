import type { IdeProject } from "@/lib/agenticIdeApi";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { showCodingThreads } from "./openCodingThread";
import { projectIdFor, threadOrderMs, useThreadChatStore } from "./threadModel";

/**
 * The projects a new chat can start in, the most recently used first: the
 * newest prompt among a project's threads, else when it was last opened.
 */
export function newChatProjects(projects: IdeProject[]): IdeProject[] {
  const open = projects.filter((project) => !project.archived && !project.scratch);
  const used = new Map(open.map((project) => [project.id, project.last_opened_at * 1000]));
  const { projectOf } = useIdeThreadsStore.getState();
  for (const session of useThreadChatStore.getState().sessions) {
    const id = projectIdFor(session, open, projectOf);
    if (id) used.set(id, Math.max(used.get(id) ?? 0, threadOrderMs(session)));
  }
  return open.sort((a, b) => (used.get(b.id) ?? 0) - (used.get(a.id) ?? 0));
}

/** No project to start in: connect a folder first. The coding view answers with its own dialog. */
export function connectNewProject(): void {
  useIdeProjectsStore.getState().connectProject();
  showCodingThreads();
}

/**
 * Start something in the project the person picked, from any page. The folder
 * opens for the new row by itself (`ThreadTree` follows the draft).
 */
function startInProject(projectId: string, start: (projectId: string) => void): void {
  start(projectId);
  showCodingThreads();
}

/** "New chat": an empty chat with a coding agent. */
export const startCodingChat = (projectId: string): void =>
  startInProject(projectId, (id) => useIdeThreadsStore.getState().newThread(id));

/** "New team thread": several coding agents on one task. */
export const startTeamChat = (projectId: string): void =>
  startInProject(projectId, (id) => useIdeThreadsStore.getState().newTeam(id));
