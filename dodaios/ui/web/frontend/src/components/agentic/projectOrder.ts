/**
 * Moving a project folder in a sidebar list by drag and drop or Alt+arrow.
 *
 * Both sidebars (the workspace tree and the thread tree) list the visible
 * projects in two sections, pinned first. A folder moves only inside its own
 * section; the whole visible order, both sections front to back, is what the
 * backend stores (`PUT /api/chat-library/projects/order`).
 */
import { ChatLibraryError } from "@/lib/chatLibraryApi";
import { IdeApiError } from "@/lib/agenticIdeApi";
import { translate } from "@/i18n";

/** The drag payload type of a project folder row. */
export const PROJECT_DRAG_MIME = "application/x-jarvis-project-id";

interface Orderable { id: string; pinned?: boolean }

/** Move an existing row relative to another, returning null for a no-op. */
export function orderAfterMove(ids: readonly string[], sourceId: string, targetId: string, before: boolean): string[] | null {
  const source = ids.indexOf(sourceId);
  const target = ids.indexOf(targetId);
  if (source < 0 || target < 0 || source === target) return null;
  const insertAt = target + Number(!before) - Number(source < target);
  if (source === insertAt) return null;
  const next = [...ids];
  next.splice(source, 1);
  next.splice(insertAt, 0, sourceId);
  return next;
}

/**
 * The visible order after `sourceId` is dropped before or after `targetId`,
 * or null when nothing would change (same row, other section, unknown id).
 */
export function projectOrderAfterMove<T extends Orderable>(visible: T[], sourceId: string, targetId: string, before: boolean): string[] | null {
  if (sourceId === targetId) return null;
  const pinned = visible.filter((project) => project.pinned);
  const unpinned = visible.filter((project) => !project.pinned);
  const section = pinned.some((project) => project.id === sourceId) ? pinned : unpinned;
  const sectionNext = orderAfterMove(section.map((project) => project.id), sourceId, targetId, before);
  if (!sectionNext) return null;
  const pinnedIds = section === pinned ? sectionNext : pinned.map((project) => project.id);
  const unpinnedIds = section === unpinned ? sectionNext : unpinned.map((project) => project.id);
  return [...pinnedIds, ...unpinnedIds];
}

/** The neighbour Alt+ArrowUp/ArrowDown swaps with inside the folder's section, if any. */
export function projectNeighbour<T extends Orderable>(visible: T[], projectId: string, up: boolean): T | null {
  const project = visible.find((entry) => entry.id === projectId);
  if (!project) return null;
  const section = visible.filter((entry) => Boolean(entry.pinned) === Boolean(project.pinned));
  const index = section.findIndex((entry) => entry.id === projectId);
  return section[up ? index - 1 : index + 1] ?? null;
}

/** `items` sorted to follow `ids`; items not named keep their place at the end. */
export function sortByIds<T extends { id: string }>(items: T[], ids: string[]): T[] {
  const rank = new Map(ids.map((id, index) => [id, index] as const));
  return [...items].sort((left, right) => (rank.get(left.id) ?? ids.length) - (rank.get(right.id) ?? ids.length));
}

/** Shown when the view is newer than the backend, instead of a bare "405 Method Not Allowed". */
const REORDER_NEEDS_RESTART = "ide_projects.reorder_needs_restart";

/** A reorder failure in the user's terms: a stale backend gets the fix, anything else the server's own words. */
export function reorderErrorMessage(error: unknown): string {
  if (error instanceof IdeApiError && error.status === 405) return translate(REORDER_NEEDS_RESTART);
  if (error instanceof ChatLibraryError && error.status === 405) return translate(REORDER_NEEDS_RESTART);
  return error instanceof Error ? error.message : String(error);
}
