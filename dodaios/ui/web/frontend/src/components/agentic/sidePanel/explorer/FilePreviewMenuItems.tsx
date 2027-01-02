import { BookOpen, Eye } from "lucide-react";

import { renderKindOf } from "@/components/agentic/editor/fileKinds";
import { ThreadMenuItem } from "@/components/agentic/threads/ThreadPopover";
import { useT } from "@/i18n";
import { isMacClient } from "@/lib/embeddedDesktop";
import { useCodeEditorStore } from "@/store/codeEditor";

/** The system file manager's label in the explorer context menu. */
export function revealLabelKey(): string {
  const agent = typeof navigator === "undefined" ? "" : navigator.userAgent;
  if (isMacClient(agent)) return "ide_side_panel.explorer.reveal_mac";
  return /win/i.test(agent) ? "ide_side_panel.explorer.reveal_windows" : "ide_side_panel.explorer.reveal_linux";
}

/** File-tree actions for opening a renderable document as its own preview tab. */
export function FilePreviewMenuItems({
  workspaceId,
  path,
  pick,
}: {
  workspaceId: string;
  path: string;
  pick: (action: () => void) => () => void;
}) {
  const t = useT();
  if (!renderKindOf(path)) return null;
  return (
    <>
      <ThreadMenuItem
        icon={<Eye className="h-4 w-4" />}
        label={t("ide_side_panel.explorer.open_preview")}
        onSelect={pick(() => useCodeEditorStore.getState().openFile(workspaceId, path, { mode: "rendered", preview: false }))}
      />
      <ThreadMenuItem
        icon={<BookOpen className="h-4 w-4" />}
        label={t("ide_side_panel.explorer.open_preview_side")}
        onSelect={pick(() => useCodeEditorStore.getState().openToSide(workspaceId, path, { mode: "rendered", preview: false }))}
      />
    </>
  );
}
