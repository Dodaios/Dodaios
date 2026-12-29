import { useState, type RefObject } from "react";
import { Archive, ArchiveRestore, ArrowDown, ArrowUp, Columns2, Hash, History, ListTree, Pencil, Pin, PinOff, SquarePlus, Trash2, Ungroup } from "lucide-react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { fill, useT } from "@/i18n";
import { MAX_THREAD_COLUMNS, useIdeThreadsStore } from "@/store/ideThreads";
import { groupOfThread, useThreadGroupsStore } from "@/store/threadGroups";
import { ThreadGroupPicker } from "./ThreadGroupPicker";
import { ThreadMenuItem, ThreadMenuSeparator, ThreadPopover } from "./ThreadPopover";
import { ThreadFlagMenuItems, ThreadFlagNamesEditor } from "./ThreadFlags";
import { copyThreadCode, shownThreadCode } from "./threadCode";

/**
 * A thread row's own menu, the same from every list that shows the row:
 * rename, pin, its group, side by side, its place in the project, a new
 * thread beside it, its code, the archive, its flag and delete. Delete asks
 * once more in place; the group is picked and the flag names are edited in
 * place of the rows.
 */
export function ThreadRowMenu({ anchor, projectId, session, siblings, onClose, onRename, onCreateGroup, onMove, onNewThread, onRemove }: {
  anchor: RefObject<HTMLElement | null>;
  /** The project the row belongs to; "" while no menu is open. */
  projectId: string;
  /** The thread the menu is for, or null while it is shut. */
  session: AgentChatSession | null;
  /** The project's threads in list order, without the archived ones. */
  siblings: readonly AgentChatSession[];
  onClose: () => void;
  onRename: (session: AgentChatSession) => void;
  onCreateGroup: (projectId: string, name: string, sessionId: string) => void;
  onMove: (projectId: string, sourceId: string, targetId: string, before: boolean) => void;
  onNewThread: (projectId: string) => void;
  onRemove: (sessionId: string) => void;
}) {
  const t = useT();
  const archived = useIdeThreadsStore((state) => state.archived);
  const pinned = useIdeThreadsStore((state) => state.pinned);
  const threadOrder = useIdeThreadsStore((state) => state.threadOrder);
  const threadOrderAt = useIdeThreadsStore((state) => state.threadOrderAt);
  const selection = useIdeThreadsStore((state) => state.selection);
  const split = useIdeThreadsStore((state) => state.split);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // The menu shows the flag names to edit in place of its rows.
  const [editingFlags, setEditingFlags] = useState(false);
  const groups = useThreadGroupsStore((state) => state.groups);
  const group = session ? groupOfThread(groups, session.session_id) : undefined;
  const [pickingGroup, setPickingGroup] = useState(false);
  const close = () => { setConfirmDelete(false); setEditingFlags(false); setPickingGroup(false); onClose(); };
  const store = useIdeThreadsStore.getState;

  const isArchived = session !== null && session.session_id in archived;
  const isPinned = session !== null && session.session_id in pinned;
  const index = siblings.findIndex((thread) => thread.session_id === session?.session_id);
  const above = siblings[index - 1];
  const below = index >= 0 ? siblings[index + 1] : undefined;
  // A thread that is working or waiting for an answer stays in view: archived, nobody would see it ask.
  const busy = Boolean(session?.running) || Boolean(session?.pending_approvals?.length);
  // "Open side by side": not for the thread the main column shows, nor when every column is taken.
  const inMain = session !== null && selection.sessionId === session.session_id;
  const inSide = session !== null && split.some((thread) => thread.sessionId === session.session_id);
  const columnsFull = split.length + 1 >= MAX_THREAD_COLUMNS;

  return <ThreadPopover anchor={anchor} open={session !== null} onClose={close} label={t("ide_threads.thread_actions")} width={250}>
    {session && (editingFlags
      ? <ThreadFlagNamesEditor onClose={() => setEditingFlags(false)} />
      : pickingGroup
      ? <ThreadGroupPicker groups={groups.filter((entry) => entry.project_id === projectId)} current={group?.group_id ?? null}
        onPick={(groupId) => { close(); void useThreadGroupsStore.getState().assign(session.session_id, groupId); }}
        onCreate={(name) => { close(); onCreateGroup(projectId, name, session.session_id); }} />
      : confirmDelete
      ? <div className="p-2">
        <p className="text-sm text-foreground">{t("ide_threads.delete_confirm")}</p>
        <p className="mt-1 text-xs text-muted-foreground">{t("ide_threads.delete_body")}</p>
        <div className="mt-3 flex justify-end gap-2">
          <button type="button" onClick={() => setConfirmDelete(false)} className="rounded-md px-2.5 py-1 text-sm text-muted-foreground hover:bg-secondary">{t("common.cancel")}</button>
          <button type="button" onClick={() => { const id = session.session_id; close(); onRemove(id); }}
            className="rounded-md bg-destructive px-2.5 py-1 text-sm text-destructive-foreground">{t("common.delete")}</button>
        </div>
      </div>
      : <div role="menu">
        <ThreadMenuItem icon={<Pencil className="h-3.5 w-3.5" />} label={t("ide_threads.rename")}
          onSelect={() => { onRename(session); close(); }} />
        {!isArchived && <ThreadMenuItem icon={isPinned ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}
          label={t(isPinned ? "sidebar.unpin_chat" : "sidebar.pin_chat")}
          onSelect={() => { store().setPinned(session.session_id, !isPinned); close(); }} />}
        {!isArchived && <ThreadMenuItem icon={<ListTree className="h-3.5 w-3.5" />} label={t(group ? "ide_threads.groups.move_to" : "ide_threads.groups.add_to")}
          onSelect={() => setPickingGroup(true)} />}
        {group && <ThreadMenuItem icon={<Ungroup className="h-3.5 w-3.5" />} label={fill(t("ide_threads.groups.remove_from"), { group: group.name })}
          onSelect={() => { close(); void useThreadGroupsStore.getState().assign(session.session_id, null); }} />}
        <ThreadMenuItem icon={<Columns2 className="h-3.5 w-3.5" />} label={t("ide_threads.open_side_by_side")}
          disabled={inMain || inSide || columnsFull}
          onSelect={() => { store().placeColumn({ sessionId: session.session_id, projectId }, split.length + 1); close(); }} />
        {!isArchived && <>
          <ThreadMenuItem icon={<ArrowUp className="h-3.5 w-3.5" />} label={t("ide_threads.move_up")} disabled={!above}
            onSelect={() => { if (above) onMove(projectId, session.session_id, above.session_id, true); close(); }} />
          <ThreadMenuItem icon={<ArrowDown className="h-3.5 w-3.5" />} label={t("ide_threads.move_down")} disabled={!below}
            onSelect={() => { if (below) onMove(projectId, session.session_id, below.session_id, false); close(); }} />
          {Boolean(threadOrder[projectId]?.length && (threadOrderAt[projectId] ?? 0) > 0) && <ThreadMenuItem icon={<History className="h-3.5 w-3.5" />} label={t("ide_threads.sort_by_activity")}
            onSelect={() => { store().setThreadOrder(projectId, null); close(); }} />}
        </>}
        <ThreadMenuItem icon={<SquarePlus className="h-3.5 w-3.5" />} label={t("ide_threads.new_thread_here")}
          onSelect={() => { onNewThread(projectId); close(); }} />
        {shownThreadCode(session) && <ThreadMenuItem icon={<Hash className="h-3.5 w-3.5" />} label={t("ide_threads.code.copy")}
          hint={<span className="font-mono">{shownThreadCode(session)}</span>}
          onSelect={() => { void copyThreadCode(shownThreadCode(session)); close(); }} />}
        {isArchived
          ? <ThreadMenuItem icon={<ArchiveRestore className="h-3.5 w-3.5" />} label={t("ide_threads.restore")}
            onSelect={() => { store().restoreThread(session.session_id); close(); }} />
          : <ThreadMenuItem icon={<Archive className="h-3.5 w-3.5" />} label={t("ide_threads.archive")} disabled={busy}
            onSelect={() => { store().archiveThread(session.session_id); close(); }} />}
        <ThreadMenuSeparator />
        <ThreadFlagMenuItems sessionId={session.session_id} onDone={close} onEditNames={() => setEditingFlags(true)} />
        <ThreadMenuSeparator />
        <ThreadMenuItem icon={<Trash2 className="h-3.5 w-3.5" />} label={t("common.delete")} danger disabled={Boolean(session.running)}
          onSelect={() => setConfirmDelete(true)} />
      </div>)}
  </ThreadPopover>;
}
