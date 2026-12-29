import type { RefObject } from "react";
import { ArrowDown, ArrowUp, Pencil, SquarePen, Ungroup } from "lucide-react";
import { THREAD_GROUP_COLORS, type ThreadGroup } from "@/lib/threadGroupsApi";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";
import { FOCUS_RING } from "./threadTreeParts";
import { THREAD_GROUP_TINT } from "./threadGroupModel";

/** A group heading's menu, by right-click or its ⋯ button. Dissolving asks nothing: no chat is lost. */
export function ThreadGroupMenu({ anchor, point, group, above, below, onClose, onNewThread, onRename, onMove }: {
  anchor: RefObject<HTMLElement | null>;
  point: { x: number; y: number } | null;
  /** The group the menu is for, or null while it is shut. */
  group: ThreadGroup | null;
  /** Its neighbours in the project, for moving it without a mouse. */
  above?: ThreadGroup;
  below?: ThreadGroup;
  onClose: () => void;
  onNewThread: (group: ThreadGroup) => void;
  onRename: (group: ThreadGroup) => void;
  onMove: (sourceId: string, targetId: string, before: boolean) => void;
}) {
  const t = useT();
  if (!group) return null;
  const label = fill(t("ide_threads.groups.actions_for"), { group: group.name });
  const run = (action: () => void) => () => { onClose(); action(); };
  const icon = "h-3.5 w-3.5";
  return <ThreadPopover anchor={anchor} point={point} open onClose={onClose} label={label} width={230}>
    <div role="menu" aria-label={label} data-testid="thread-group-menu">
      <ThreadMenuItem icon={<SquarePen className={icon} strokeWidth={1.75} />} label={t("ide_threads.groups.new_chat")} onSelect={run(() => onNewThread(group))} />
      <ThreadMenuItem icon={<Pencil className={icon} strokeWidth={1.75} />} label={t("ide_threads.groups.rename")} onSelect={run(() => onRename(group))} />
      <ThreadMenuItem icon={<ArrowUp className={icon} />} label={t("ide_threads.move_up")} disabled={!above}
        onSelect={run(() => { if (above) onMove(group.group_id, above.group_id, true); })} />
      <ThreadMenuItem icon={<ArrowDown className={icon} />} label={t("ide_threads.move_down")} disabled={!below}
        onSelect={run(() => { if (below) onMove(group.group_id, below.group_id, false); })} />
      <ThreadMenuSeparator />
      <div role="group" aria-label={t("ide_threads.groups.color")} className="flex items-center gap-1 px-1 py-1">
        {THREAD_GROUP_COLORS.map((color) => <button key={color} type="button" role="menuitemradio" aria-checked={group.color === color}
          aria-label={t(`ide_threads.groups.color_${color || "none"}`)} title={t(`ide_threads.groups.color_${color || "none"}`)}
          data-testid={`thread-group-color-${color || "none"}`}
          onClick={run(() => void useThreadGroupsStore.getState().update(group.group_id, { color }))}
          className={cn("flex h-7 w-7 items-center justify-center rounded-md hover:bg-secondary", THREAD_GROUP_TINT[color], FOCUS_RING,
            group.color === color && "bg-secondary")}>
          <span aria-hidden className="h-3 w-3 rounded-full bg-current" />
        </button>)}
      </div>
      <ThreadMenuSeparator />
      <ThreadMenuItem icon={<Ungroup className={icon} strokeWidth={1.75} />} label={t("ide_threads.groups.dissolve")}
        hint={t("ide_threads.groups.dissolve_hint")}
        onSelect={run(() => void useThreadGroupsStore.getState().dissolve(group.group_id))} />
    </div>
  </ThreadPopover>;
}
