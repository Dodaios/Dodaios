import type { IdeProject } from "@/lib/agenticIdeApi";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { showCodingThreads } from "./openCodingThread";

/** The projects a new chat can start in, the most recently opened first. */
export function newChatProjects(projects: IdeProject[]): IdeProject[] {
  return projects
    .filter((project) => !project.archived && !project.scratch)
    .sort((a, b) => b.last_opened_at - a.last_opened_at);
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
