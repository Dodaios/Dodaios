import type { ChatAttachment } from "@/lib/agentChatApi";

/** A dropped, pasted or picked file shown immediately while the backend stores and reads it. */
export interface PendingAttachment {
  /** Stable per-item id so duplicates, renames and cancellations reconcile cleanly. */
  id: string;
  name: string;
  kind: "image" | "text" | "pdf" | "other";
  media: "image" | "video" | null;
  /** An object URL for uploaded bytes or the sandboxed viewer for an existing workspace image. */
  previewUrl?: string;
}

/** The files one draft holds, with their pictures. */
export interface HeldFiles {
  attachments: ChatAttachment[];
  previews: Record<string, string>;
  /** Optimistic entries currently being uploaded or analysed. */
  pending?: PendingAttachment[];
}

export const NOTHING_HELD: HeldFiles = { attachments: [], previews: {} };

/**
 * Held files per draft, outside React. Kept in a dependency-free leaf module
 * so `store/agentChat.ts` can move/discard draft files without pulling
 * `useChatAttachments.ts` and `paneDrop.ts` into the startup entry chunk.
 */
const parked = new WeakMap<object, Map<string, HeldFiles>>();
export type AttachmentTarget = { key: string; discarded?: boolean };
const attachmentTargets = new WeakMap<object, Map<string, AttachmentTarget>>();
const listeners = new Set<() => void>();

const blobOwners = new Map<string, number>();

/**
 * Keep a local `blob:` preview alive across an additional owner (e.g. a sent
 * message bubble displaying the picture immediately after the composer clears).
 * Non-blob URLs need no ref-counting.
 */
export function retainPreview(url: string): void {
  if (!url.startsWith("blob:")) return;
  const current = blobOwners.get(url);
  // First retain adds a second owner alongside the creator's own reference.
  blobOwners.set(url, current === undefined ? 2 : current + 1);
}

/** Only a local object URL holds memory; a backend URL has nothing to free. */
export function revokePreview(url: string): void {
  if (!url.startsWith("blob:")) return;
  const current = blobOwners.get(url);
  if (current === undefined) {
    URL.revokeObjectURL(url);
    return;
  }
  if (current > 1) {
    blobOwners.set(url, current - 1);
    return;
  }
  blobOwners.delete(url);
  URL.revokeObjectURL(url);
}

export function attachmentTarget(owner: object, key: string): AttachmentTarget {
  let targets = attachmentTargets.get(owner);
  if (!targets) {
    targets = new Map();
    attachmentTargets.set(owner, targets);
  }
  let target = targets.get(key);
  if (!target) {
    target = { key };
    targets.set(key, target);
  }
  return target;
}

export function heldFor(owner: object, key: string): HeldFiles {
  return parked.get(owner)?.get(key) ?? NOTHING_HELD;
}

export function updateHeld(
  owner: object,
  key: string,
  update: (current: HeldFiles) => HeldFiles,
): void {
  const current = heldFor(owner, key);
  const next = update(current);
  if (next === current) return;
  let drafts = parked.get(owner);
  if (!drafts) {
    drafts = new Map();
    parked.set(owner, drafts);
  }
  if (next.attachments.length === 0 && Object.keys(next.previews).length === 0 && !(next.pending?.length)) {
    drafts.delete(key);
  } else {
    drafts.set(key, next);
  }
  listeners.forEach((listener) => listener());
}

/** Let go of the pictures of files handed over by `take` and never restored. */
export function releaseHeldFiles(files: HeldFiles): void {
  Object.values(files.previews).forEach(revokePreview);
  files.pending?.forEach((item) => {
    if (item.previewUrl) revokePreview(item.previewUrl);
  });
}

/** Restore a submission to its assigned chat, including after session creation. */
export function restoreHeldFiles(owner: object, key: string, files: HeldFiles): void {
  updateHeld(owner, key, (current) => {
    const incomingPending = files.pending ?? [];
    const currentPending = current.pending ?? [];
    const mergedPending =
      incomingPending.length || currentPending.length
        ? [
            ...incomingPending,
            ...currentPending.filter((item) => !incomingPending.some((back) => back.id === item.id)),
          ]
        : undefined;
    return {
      attachments: [
        ...files.attachments,
        ...current.attachments.filter((item) => !files.attachments.some((back) => back.reference === item.reference)),
      ],
      previews: { ...files.previews, ...current.previews },
      ...(mergedPending ? { pending: mergedPending } : {}),
    };
  });
}

/** Session creation gives the blank draft a stable key without losing new files. */
export function moveHeldFiles(owner: object, from: string, to: string): void {
  if (from === to) return;
  // Uploads already in flight follow this draft to its assigned session.
  // A later blank chat gets a fresh target instead of inheriting this alias.
  attachmentTarget(owner, from).key = to;
  attachmentTargets.get(owner)?.delete(from);
  const held = heldFor(owner, from);
  updateHeld(owner, from, () => NOTHING_HELD);
  restoreHeldFiles(owner, to, held);
}

/** Explicit New Chat discards the previous blank draft, including late uploads. */
export function discardHeldFiles(owner: object, key: string): void {
  attachmentTarget(owner, key).discarded = true;
  attachmentTargets.get(owner)?.delete(key);
  updateHeld(owner, key, (current) => {
    releaseHeldFiles(current);
    return NOTHING_HELD;
  });
}

/** Let go of every draft's held files for one owner, pictures included. */
export function forgetHeldFiles(owner: object): void {
  attachmentTargets.delete(owner);
  const drafts = parked.get(owner);
  if (!drafts) return;
  drafts.forEach((held) => releaseHeldFiles(held));
  parked.delete(owner);
  listeners.forEach((listener) => listener());
}

export function subscribeHeld(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
