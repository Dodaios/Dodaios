import { create } from "zustand";
import {
  ThreadGroupError, addToThreadGroup, createThreadGroup, deleteThreadGroup, fetchThreadGroups, removeFromThreadGroup,
  reorderThreadGroups, updateThreadGroup, type ThreadGroup, type ThreadGroupColor,
} from "@/lib/threadGroupsApi";
import { translate } from "@/i18n";
import { useEventStore } from "@/store/events";

/**
 * The sidebar's thread groups. The backend owns them, so an agent's change and
 * another window's arrive like the person's own; a change made here shows at
 * once and is read back after it was stored, which also undoes a refused one.
 */
interface ThreadGroupsState {
  groups: ThreadGroup[];
  read: () => Promise<void>;
  /** A new group with its first chats; null when it was refused (a toast says why). */
  create: (projectId: string, name: string, sessionIds: string[]) => Promise<ThreadGroup | null>;
  update: (groupId: string, changes: { name?: string; color?: ThreadGroupColor; icon?: string }) => Promise<void>;
  /** The group goes, its chats stay in the project. */
  dissolve: (groupId: string) => Promise<void>;
  /** Move a chat into a group, or out of its group with null. */
  assign: (sessionId: string, groupId: string | null) => Promise<void>;
  reorder: (projectId: string, groupIds: string[]) => Promise<void>;
}

/** The group a chat stands in. */
export function groupOfThread(groups: readonly ThreadGroup[], sessionId: string): ThreadGroup | undefined {
  return groups.find((group) => group.session_ids.includes(sessionId));
}

const without = (sessionId: string) => (group: ThreadGroup): ThreadGroup =>
  group.session_ids.includes(sessionId) ? { ...group, session_ids: group.session_ids.filter((id) => id !== sessionId) } : group;

function refused(error: unknown): void {
  const taken = error instanceof ThreadGroupError && error.status === 409;
  const text = taken ? translate("ide_threads.groups.name_taken") : error instanceof Error ? error.message : String(error);
  useEventStore.getState().pushToast("error", text);
}

export const useThreadGroupsStore = create<ThreadGroupsState>((set, get) => {
  // A read that left before a write may answer after it and would undo it on screen.
  let version = 0;
  let writing = 0;
  const change = async <T,>(show: (groups: ThreadGroup[]) => ThreadGroup[], send: () => Promise<T>): Promise<T | null> => {
    version += 1;
    writing += 1;
    set((state) => ({ groups: show(state.groups) }));
    try {
      return await send();
    } catch (error) {
      refused(error);
      return null;
    } finally {
      writing -= 1;
      version += 1;
      await get().read();
    }
  };
  return {
    groups: [],
    read: async () => {
      const mine = version;
      try {
        const groups = await fetchThreadGroups();
        if (mine === version && writing === 0) set({ groups });
      } catch (error) {
        // The last known groups stay; the next notice or poll reads again.
        console.warn("Chat groups refresh failed:", error);
      }
    },
    create: (projectId, name, sessionIds) =>
      change((groups) => groups, () => createThreadGroup({ project_id: projectId, name, session_ids: sessionIds })),
    update: async (groupId, changes) => {
      await change((groups) => groups.map((group) => group.group_id === groupId ? { ...group, ...changes } : group),
        () => updateThreadGroup(groupId, changes));
    },
    dissolve: async (groupId) => {
      await change((groups) => groups.filter((group) => group.group_id !== groupId), () => deleteThreadGroup(groupId));
    },
    assign: async (sessionId, groupId) => {
      const from = groupOfThread(get().groups, sessionId);
      if ((from?.group_id ?? null) === groupId) return;
      await change(
        (groups) => groups.map(without(sessionId))
          .map((group) => group.group_id === groupId ? { ...group, session_ids: [...group.session_ids, sessionId] } : group),
        () => groupId ? addToThreadGroup(groupId, [sessionId]) : removeFromThreadGroup(from!.group_id, [sessionId]),
      );
    },
    reorder: async (projectId, groupIds) => {
      const rank = new Map(groupIds.map((id, index) => [id, index]));
      await change(
        (groups) => [...groups].sort((a, b) => (rank.get(a.group_id) ?? -1) - (rank.get(b.group_id) ?? -1)),
        () => reorderThreadGroups(projectId, groupIds),
      );
    },
  };
});
