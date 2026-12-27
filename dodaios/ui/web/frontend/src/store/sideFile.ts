import { create } from "zustand";

import type { DiffFile } from "@/components/agentchat/toolDiff";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { notePlace, registerPlacePart } from "@/store/viewHistory";

/**
 * The file a thread's work log points at, shown in the side panel's File tab.
 *
 * A click on a file an agent read, wrote or edited puts it here and brings the
 * tab forward, so the file reads beside the conversation instead of in it.
 */
export interface SideFile {
  /** The path as the tool named it: absolute, or relative to `folder`. */
  path: string;
  /** The thread's folder, which a relative path is read from. */
  folder: string;
  /** What the clicked call changed in the file, when it was an edit. */
  diff: DiffFile[] | null;
  /** The line the answer pointed at (`config.py:3134`); the tab opens there. */
  line?: number;
  /** An HTML page no web browser can show: the tab opens on its static preview. */
  preview?: boolean;
  /** Resolve references written in a chat answer, including folders. */
  fromChat?: boolean;
  /** Folders the answer named in full, searched for a relative name. */
  folders?: string[];
  /** Concrete paths observed in the turn or thread that match a relative name. */
  candidates?: string[];
  /** Additional absolute folders observed earlier in the thread (e.g. a worktree or archive). */
  extraFolders?: string[];
  /** Folder to return to after opening an entry from its listing. */
  parent?: SideFile;
  /** Commit SHAs named or created by the clicked turn/thread, for diffing landed work. */
  commits?: string[];
  /** Turn start time (epoch ms) when an editing tool without inline lines touched this file. */
  sinceMs?: number;
  /** Read the file's git diff in the side tab when no inline tool diff was captured. */
  lookupGitDiff?: boolean;
  /** Prefer git diff (working tree or named commits) over `diff` when git has changes for this file. */
  preferGitDiff?: boolean;
}

/** What a thread knows about a named file's changes when it opens it beside the conversation. */
export interface BesideDiffContext {
  diff?: DiffFile[] | null;
  commits?: string[];
  sinceMs?: number;
  preferGitDiff?: boolean;
  candidates?: string[];
  extraFolders?: string[];
}

/**
 * The side file a path named in a chat answer opens. A click and its hover
 * prefetch both build it here, so the prefetch fills exactly the cache
 * entries the File tab reads on the click.
 */
export function chatSideFile(
  path: string,
  folder: string,
  line?: number,
  folders?: string[],
  context?: BesideDiffContext,
): SideFile {
  return {
    path,
    folder,
    diff: context?.diff?.length ? context.diff : null,
    fromChat: true,
    line,
    folders,
    ...(context?.candidates?.length ? { candidates: context.candidates } : {}),
    ...(context?.extraFolders?.length ? { extraFolders: context.extraFolders } : {}),
    ...(context?.commits?.length ? { commits: context.commits } : {}),
    ...(context?.sinceMs ? { sinceMs: context.sinceMs } : {}),
    ...(context?.preferGitDiff ? { preferGitDiff: true } : {}),
  };
}

interface SideFileState {
  file: SideFile | null;
  /** Counts the clicks, so a second click on the same file reads it again. */
  nonce: number;
  show: (file: SideFile) => void;
}

export const useSideFileStore = create<SideFileState>((set, get) => ({
  file: null,
  nonce: 0,
  show: (file) => {
    set({ file, nonce: get().nonce + 1 });
    useIdeSidePanelStore.getState().openTab("file");
  },
}));

/** The path a thread file reads from: absolute (or under `~`) as named, else joined to the thread's folder. */
export function absoluteFilePath(path: string, folder: string): string {
  const clean = path.trim();
  // `~/Downloads/x` is in the home folder, where the server reads it from.
  if (/^(?:[a-z]:[\\/]|[\\/]|~(?:[\\/]|$))/i.test(clean) || !folder) return clean;
  const separator = folder.includes("\\") && !folder.includes("/") ? "\\" : "/";
  const relative = clean.replace(/^\.[\\/]/, "").split(/[\\/]/).join(separator);
  return `${folder.replace(/[\\/]+$/, "")}${separator}${relative}`;
}

/** The file in the File tab, for Back; null while another tab is in front. */
registerPlacePart<SideFile | null>({
  name: "ide-side-file",
  window: "agentic-ide",
  read: () => {
    const { open, active } = useIdeSidePanelStore.getState();
    return open && active === "file" ? useSideFileStore.getState().file : null;
  },
  key: (file) => (file ? JSON.stringify([absoluteFilePath(file.path, file.folder), file.line]) : ""),
  show: (file) => {
    if (file) useSideFileStore.setState((state) => ({ file, nonce: state.nonce + 1 }));
  },
});
useSideFileStore.subscribe(notePlace);
