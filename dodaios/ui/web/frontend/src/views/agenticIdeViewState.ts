/**
 * Pure helpers of the Agentic IDE view: stored choices, the split directions
 * offered when adding a pane, and how a switch the server has not confirmed
 * yet is reconciled with its answer. Apart from the view so the component
 * file stays readable; nothing here holds React state.
 */
import { SplitRightIcon, SplitBelowIcon, SplitLeftIcon, SplitAboveIcon } from "@/components/agentic/splitIcons";
import type { PaneSplitDirection } from "@/components/agentic/WorkspaceTerminalHeader";
import type { IdeProject, IdeState, SessionState, TerminalState, WorkspaceCard } from "@/lib/agenticIdeApi";

export const APPEARANCE_KEY = "jarvis.agenticIde.terminalAppearance";
const SPLIT_DIRECTION_KEY = "jarvis.agenticIde.splitDirection";
export const EMPTY_WORKSPACES: NonNullable<IdeState["workspaces"]> = [];

/** Each direction's words are locale keys (`ide_view.split_<key>…`), translated where rendered. */
export const SPLIT_DIRECTIONS: { id: PaneSplitDirection; key: string; Icon: typeof SplitRightIcon }[] = [
  { id: "right", key: "right", Icon: SplitRightIcon },
  { id: "down", key: "down", Icon: SplitBelowIcon },
  { id: "left", key: "left", Icon: SplitLeftIcon },
  { id: "above", key: "up", Icon: SplitAboveIcon },
];

export const isSplitDirection = (value: unknown): value is PaneSplitDirection =>
  SPLIT_DIRECTIONS.some((item) => item.id === value);

/** The computer every pane of a workspace runs on, or null when it runs here (or mixed). */
export function workspaceRunsOn(terminals: readonly TerminalState[]): string | null {
  const places = new Set(terminals.map((terminal) => terminal.computer_id || ""));
  const [only] = [...places];
  return places.size === 1 && only ? only : null;
}

/** The direction last picked in the dialog; storage may be blocked, so never throw. */
export function storedSplitDirection(): PaneSplitDirection {
  try {
    const stored = localStorage.getItem(SPLIT_DIRECTION_KEY);
    return isSplitDirection(stored) ? stored : "right";
  } catch { return "right"; }
}
export function storeSplitDirection(direction: PaneSplitDirection): void {
  try { localStorage.setItem(SPLIT_DIRECTION_KEY, direction); } catch { /* a convenience only */ }
}

/**
 * A workspace the user switched to that the server has not confirmed yet, as
 * the stage shows it meanwhile. `session` is the grid as this window last saw
 * it; null when it never showed this workspace, and a skeleton stands in.
 */
export interface PendingFront {
  id: string;
  name: string;
  folder: string;
  panes: number;
  session: SessionState | null;
}

function sameJson(left: unknown, right: unknown): boolean {
  return left === right || JSON.stringify(left) === JSON.stringify(right);
}

/**
 * The server's state, keeping every object this window already holds that is
 * unchanged. A confirmed switch then re-renders nothing: the grid already
 * shows that very session, and a fresh copy of it would wake every pane.
 */
export function keepUnchanged(current: IdeState | null, next: IdeState, known: SessionState | undefined): IdeState {
  const session = next.session && known && known.id === next.session.id && sameJson(known, next.session) ? known : next.session;
  const workspaces = current && sameJson(current.workspaces, next.workspaces) ? current.workspaces : next.workspaces;
  const kept = session === next.session && workspaces === next.workspaces ? next : { ...next, session, workspaces };
  return current && sameJson(current, kept) ? current : kept;
}

/**
 * The sidebar's list after the server answered a switch: a reopened workspace
 * is open again, with its pane count. Returns the same list when nothing the
 * tree shows changed, so the tree does not re-render for a plain switch.
 */
export function withOpenCards(projects: IdeProject[], cards: readonly WorkspaceCard[]): IdeProject[] {
  const open = new Map(cards.map((card) => [card.id, card]));
  let changed = false;
  const next = projects.map((project) => {
    let touched = false;
    const workspaces = project.workspaces.map((workspace) => {
      const card = open.get(workspace.id);
      if (!card || (workspace.status === "open" && workspace.name === card.name
        && workspace.terminals === card.terminals && workspace.live_terminals === card.live_terminals)) return workspace;
      touched = true;
      return { ...workspace, name: card.name, terminals: card.terminals, live_terminals: card.live_terminals, status: "open" as const };
    });
    if (!touched) return project;
    changed = true;
    return { ...project, workspaces };
  });
  return changed ? next : projects;
}
