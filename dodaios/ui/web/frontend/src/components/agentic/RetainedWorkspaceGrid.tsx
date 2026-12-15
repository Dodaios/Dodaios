import { useLayoutEffect, useRef, type ComponentProps } from "react";
import { WorkspaceTerminalGrid } from "./WorkspaceTerminalGrid";

type GridProps = ComponentProps<typeof WorkspaceTerminalGrid>;

/*
 * How much stays mounted behind the workspace on screen.
 *
 * A workspace that is let go comes back the slow way: every pane builds a new
 * terminal, opens a new socket and parses its whole scrollback replay behind a
 * curtain before it shows — 2-4 s for a grid of eight or sixteen panes
 * (measured in headless Chromium, 2026-12-15). The bound used to be twelve
 * panes, which let go of EVERY workspace of eight panes or more the moment
 * another one was opened, so going back to the workspace just left always took
 * that path.
 *
 * Three workspaces of up to sixteen panes each now stay warm. A hidden pane
 * costs its xterm buffer, which its scrollback limit bounds, an open socket,
 * and one coalesced parse of its agent's output per OFFSCREEN_MAX_HOLD_MS
 * (./offscreenBuffer). It does not keep a GPU context a pane on screen needs:
 * those go to the panes being looked at first (./terminalRenderer). A larger
 * active workspace is always allowed, and keeps fewer background ones alive.
 */
const MAX_WARM_PANES = 48;
const MAX_WARM_WORKSPACES = 3;

type Props = GridProps & {
  onScreen: boolean;
  workspaceIds?: readonly string[];
};

/** Keep recent terminal views alive instead of replaying their history on every switch. */
export function RetainedWorkspaceGrid({ onScreen, workspaceIds, ...current }: Props) {
  const retained = useRef<GridProps[]>([]);
  const order = useRef<Map<string, number>>(new Map());
  const nextSeq = useRef(0);
  if (!order.current.has(current.session.id)) {
    order.current.set(current.session.id, nextSeq.current++);
  }
  const activePaneIds = new Set(current.session.terminals.flatMap((pane) => pane.history_id ? [pane.history_id] : []));
  const entries = [current];
  let panes = current.session.terminals.length;
  for (const previous of retained.current) {
    if (previous.session.id === current.session.id) continue;
    if (workspaceIds && !workspaceIds.includes(previous.session.id)) continue;
    // A transferred pane belongs to its new workspace. Do not retain another
    // viewer from the source workspace's stale snapshot.
    if (previous.session.terminals.some((pane) => pane.history_id && activePaneIds.has(pane.history_id))) continue;
    if (entries.length >= MAX_WARM_WORKSPACES || panes + previous.session.terminals.length > MAX_WARM_PANES) continue;
    entries.push(previous);
    panes += previous.session.terminals.length;
  }
  useLayoutEffect(() => {
    retained.current = entries;
    const kept = new Set(entries.map((entry) => entry.session.id));
    for (const id of order.current.keys()) {
      if (!kept.has(id)) order.current.delete(id);
    }
  });

  // Render in stable mount order rather than LRU order so switching between
  // warm workspaces never reorders DOM siblings via `insertBefore` (which
  // forces Chromium to detach/repaint xterm canvases and reset scroll state).
  const ordered = [...entries].sort(
    (left, right) => (order.current.get(left.session.id) ?? 0) - (order.current.get(right.session.id) ?? 0),
  );

  return <>{ordered.map((entry) => {
    const visible = entry.session.id === current.session.id;
    const active = onScreen && visible;
    return <div key={entry.session.id} hidden={!visible} className="h-full min-h-0" data-workspace-terminal-view={entry.session.id}>
      <WorkspaceTerminalGrid {...entry} active={active} disabled={!active || entry.disabled} />
    </div>;
  })}</>;
}
