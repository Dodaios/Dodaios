import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { showCodingThreads } from "./openCodingThread";

/**
 * Start something in a project, from any page: it goes into the project in
 * view, else the first pinned one, else the first. With no project at all a
 * folder is connected first. The folder opens for the new row by itself
 * (`ThreadTree` follows the draft).
 */
function startInProject(start: (projectId: string) => void): void {
  const ide = useIdeProjectsStore.getState();
  const projects = ide.projects.filter((project) => !project.archived && !project.scratch);
  const inView = useIdeThreadsStore.getState().selection.projectId;
  const target = projects.find((project) => project.id === inView) ?? projects.find((project) => project.pinned) ?? projects[0];
  if (target) start(target.id);
  // The coding view answers this one with its own dialog, so it comes on screen below.
  else ide.connectProject();
  showCodingThreads();
}

/** "New chat": an empty chat with a coding agent. */
export const startCodingChat = (): void => startInProject((id) => useIdeThreadsStore.getState().newThread(id));

/** "New team thread": several coding agents on one task. */
export const startTeamChat = (): void => startInProject((id) => useIdeThreadsStore.getState().newTeam(id));
