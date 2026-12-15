import { useEffect, type MutableRefObject } from "react";
import { mountTerminal } from "./mountTerminal";
import { installPaneOutput } from "./installPaneOutput";
import { installPaneSizing } from "./installPaneSizing";
import { installPaneSocket } from "./installPaneSocket";
import { installPaneObservers } from "./installPaneObservers";
import { teardownPane } from "./teardownPane";
import { schedulePaneSetup } from "../../paneSetupQueue";
import type { PanePorts, PaneState } from "./paneRuntime";

export type TerminalConnectionArgs = Omit<PanePorts, "container"> & {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  restartToken: number;
  geometryReady: boolean;
  fontReady: boolean;
  /**
   * Build through the shared setup queue (../../paneSetupQueue) rather than
   * inside the effect. A grid sets it: its panes all mount in one commit, and
   * building them in one task is what froze the window. Read when the effect
   * runs; a pane on its own builds at once, as it always has.
   */
  staggerBuild?: boolean;
};

/**
 * Build the xterm, open the pane's socket and keep both wired until the pane's
 * identity changes. One effect, in the order the pane has always run it: the
 * segments are called in sequence and torn down by `teardownPane`.
 */
export function useTerminalConnection(args: TerminalConnectionArgs) {
  const { containerRef, restartToken, geometryReady, fontReady, staggerBuild = false, ...ports } = args;
  const { name, workspaceId } = ports;
  useEffect(() => {
    if (!geometryReady || !fontReady) return;
    const container = containerRef.current;
    if (!container) return;
    let teardown: (() => void) | null = null;
    const build = () => {
      const p: PanePorts = { ...ports, container };
      const s = {} as PaneState;
      const mounted = mountTerminal(p, s);
      const output = installPaneOutput(p, s, mounted);
      const sizing = installPaneSizing(p, s, { ...mounted, ...output });
      installPaneSocket(p, s, { ...mounted, ...output, ...sizing });
      const observers = installPaneObservers(p, s, { ...mounted, ...output, ...sizing });
      teardown = () =>
        teardownPane(p, s, { ...mounted, ...output, ...sizing, ...observers });
    };
    const cancel = staggerBuild ? schedulePaneSetup(build) : (build(), undefined);
    return () => {
      // A build still waiting for its slice never ran: there is nothing of it
      // to tear down, and it must not run for a pane that has moved on.
      cancel?.();
      teardown?.();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- see the header of
    // ../../AgenticTerminal: appearance/fontSize must NOT rebuild the pane (it
    // would kill the agent).
  }, [name, workspaceId, restartToken, geometryReady, fontReady]);
}
