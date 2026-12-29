import { useState, type RefObject } from "react";
import { ArrowDown, ArrowUp, Pencil, SquarePen, Ungroup } from "lucide-react";
import type { ThreadGroup } from "@/lib/threadGroupsApi";
import { fill, useT } from "@/i18n";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";
import { ThreadGroupIcon } from "./threadGroupIcons";
import { ThreadGroupLook } from "./ThreadGroupLook";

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
  // The menu shows the icons and colours in place of its rows.
  const [look, setLook] = useState(false);
  if (!group) return null;
  const label = fill(t("ide_threads.groups.actions_for"), { group: group.name });
  const close = () => { setLook(false); onClose(); };
  const run = (action: () => void) => () => { close(); action(); };
  const icon = "h-3.5 w-3.5";
  return <ThreadPopover anchor={anchor} point={point} open onClose={close} label={label} width={264}>
    {look ? <ThreadGroupLook group={group} /> : <div role="menu" aria-label={label} data-testid="thread-group-menu">
      <ThreadMenuItem icon={<SquarePen className={icon} strokeWidth={1.75} />} label={t("ide_threads.groups.new_chat")} onSelect={run(() => onNewThread(group))} />
      <ThreadMenuItem icon={<Pencil className={icon} strokeWidth={1.75} />} label={t("ide_threads.groups.rename")} onSelect={run(() => onRename(group))} />
      <ThreadMenuItem icon={<ThreadGroupIcon group={group} className="h-3.5 w-3.5" />} label={t("ide_threads.groups.look")} onSelect={() => setLook(true)} />
      <ThreadMenuItem icon={<ArrowUp className={icon} />} label={t("ide_threads.move_up")} disabled={!above}
        onSelect={run(() => { if (above) onMove(group.group_id, above.group_id, true); })} />
      <ThreadMenuItem icon={<ArrowDown className={icon} />} label={t("ide_threads.move_down")} disabled={!below}
        onSelect={run(() => { if (below) onMove(group.group_id, below.group_id, false); })} />
      <ThreadMenuSeparator />
      <ThreadMenuItem icon={<Ungroup className={icon} strokeWidth={1.75} />} label={t("ide_threads.groups.dissolve")}
        hint={t("ide_threads.groups.dissolve_hint")}
        onSelect={run(() => void useThreadGroupsStore.getState().dissolve(group.group_id))} />
    </div>}
  </ThreadPopover>;
}
