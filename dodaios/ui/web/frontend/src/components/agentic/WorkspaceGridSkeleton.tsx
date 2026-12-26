import { fill, useT } from "@/i18n";
import { balancedColumns } from "./workspaceDocking";

/** Enough tiles to read as "this workspace's grid" without drawing a hundred empty boxes. */
const MAX_TILES = 36;

/**
 * The grid of a workspace whose panes this window has not seen yet, drawn the
 * moment it is asked for: a reopened workspace, or an open one this window
 * never showed. It holds the place of the real grid while the server answers,
 * so a click changes the stage at once instead of after the round trip. No
 * pane connects from here; the real grid replaces it when the state arrives.
 */
export function WorkspaceGridSkeleton({ workspaceId, name, panes }: { workspaceId: string; name: string; panes: number }) {
  const t = useT();
  const count = Math.max(1, Math.min(MAX_TILES, Math.floor(panes) || 1));
  const columns = balancedColumns(count);
  const rows = Math.ceil(count / columns);
  return <div data-testid="workspace-grid-skeleton" data-workspace-id={workspaceId} role="status" aria-busy="true"
    aria-label={fill(t("ide_projects.opening"), { label: name || t("ide_view.workspace_fallback") })}
    className="grid h-full min-h-0 gap-2 p-2"
    style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${rows}, minmax(0, 1fr))` }}>
    {Array.from({ length: count }, (_, index) => <div key={index} aria-hidden="true"
      className="flex min-h-0 min-w-0 flex-col overflow-hidden rounded-xl border border-border bg-card/40">
      <div className="h-7 shrink-0 border-b border-border/60 bg-muted/40" />
      <div className="flex-1 bg-muted/20 motion-safe:animate-pulse" />
    </div>)}
  </div>;
}
