import { useMemo, useRef, useState, type RefObject } from "react";
import { Folder, FolderPlus } from "lucide-react";
import { useT } from "@/i18n";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { ThreadMenuHeading, ThreadMenuItem, ThreadMenuSearch, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";
import { connectNewProject, newChatProjects, startCodingChat } from "./startCodingChat";

/**
 * A "New chat" button that belongs to no project asks which project first.
 *
 * The project on screen is no answer: the person may be looking at another
 * repository than the one the task is for (a feature once started in the
 * marketing repo). With one project there is nothing to ask.
 */
export function useNewChatPicker() {
  const anchor = useRef<HTMLButtonElement | null>(null);
  const [open, setOpen] = useState(false);
  const start = () => {
    const projects = newChatProjects(useIdeProjectsStore.getState().projects);
    if (projects.length === 0) connectNewProject();
    else if (projects.length === 1) startCodingChat(projects[0].id);
    else setOpen((was) => !was);
  };
  return { anchor, open, close: () => setOpen(false), start };
}

/** The project list: the most recently opened first, Enter takes the top row. */
export function NewChatProjectPicker({ anchor, open, onClose }: {
  anchor: RefObject<HTMLElement | null>;
  open: boolean;
  onClose: () => void;
}) {
  const t = useT();
  const projects = useIdeProjectsStore((state) => state.projects);
  const [query, setQuery] = useState("");
  const rows = useMemo(() => {
    const wanted = query.trim().toLowerCase();
    return newChatProjects(projects).filter((project) =>
      !wanted || project.name.toLowerCase().includes(wanted) || project.path.toLowerCase().includes(wanted));
  }, [projects, query]);
  const close = () => { setQuery(""); onClose(); };
  const pick = (projectId: string) => { close(); startCodingChat(projectId); };
  const title = t("ide_threads.pick_project_title");

  return <ThreadPopover anchor={anchor} open={open} onClose={close} label={title} width={300}>
    <form onSubmit={(event) => { event.preventDefault(); if (rows[0]) pick(rows[0].id); }}>
      <ThreadMenuSearch value={query} onChange={setQuery} placeholder={t("ide_threads.pick_project_search")}
        testId="new-chat-project-search" />
    </form>
    <ThreadMenuHeading>{title}</ThreadMenuHeading>
    {rows.map((project, index) => <ThreadMenuItem key={project.id} selected={index === 0}
      icon={<Folder className="h-4 w-4" />} label={project.name} onSelect={() => pick(project.id)} />)}
    <ThreadMenuSeparator />
    <ThreadMenuItem icon={<FolderPlus className="h-4 w-4" />} label={t("ide_threads.connect_folder")}
      onSelect={() => { close(); connectNewProject(); }} />
  </ThreadPopover>;
}
