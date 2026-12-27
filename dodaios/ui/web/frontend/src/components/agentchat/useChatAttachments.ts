/**
 * Files waiting to go in with the next chat message — the drop, the paste and
 * the paperclip.
 *
 * The Agentic IDE's terminal composer has taken files since 2026-08
 * (components/agentic/PromptAttachments). The two CHATS — the front page and
 * the IDE's chat mode, which share one composer — never did: a dropped
 * screenshot landed on a bare `<textarea>`, where the browser's own default is
 * to NAVIGATE to the file, replacing the whole app with the picture. A gesture
 * that works one click away and destroys the view here reads as the app being
 * broken, not as two surfaces with different features (maintainer, 2026-08-24).
 *
 * The pieces are deliberately the terminal path's own — the same drag tracking
 * (`usePaneFileDrag`) and the same payload extraction (`paneDrop`) so the two surfaces
 * cannot drift into disagreeing about what a drop is. Only the endpoint
 * differs: a chat has no pane to type a path into, so the files are HELD here
 * and travel with the sentence when it is sent.
 */
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import {
  extractPaneDrop,
  extractPasteFiles,
  isEmptyPayload,
  nameClipboardFile,
  type PaneDropPayload,
} from "@/components/agentic/paneDrop";
import { usePaneFileDrag } from "@/components/agentic/paneFileDrag";
import type { PullRequestDragPayload } from "@/components/agentic/threads/prMentions";
import {
  attachChatFilesIn,
  attachmentFileUrl,
  type AgentChatSurface,
  type ChatAttachment,
} from "@/lib/agentChatApi";
import { translate } from "@/i18n";
import {
  NOTHING_HELD,
  attachmentTarget,
  discardHeldFiles,
  forgetHeldFiles,
  heldFor,
  moveHeldFiles,
  releaseHeldFiles,
  restoreHeldFiles,
  revokePreview,
  subscribeHeld,
  updateHeld,
  type HeldFiles,
  type PendingAttachment,
} from "./heldFiles";

export {
  discardHeldFiles,
  forgetHeldFiles,
  moveHeldFiles,
  releaseHeldFiles,
  restoreHeldFiles,
  type HeldFiles,
  type PendingAttachment,
};

const EMPTY_PENDING: PendingAttachment[] = [];
let pendingSeq = 0;
function nextPendingId(): string {
  pendingSeq += 1;
  return `pending-${pendingSeq}`;
}

export interface ChatAttachments {
  /** What will travel with the next message. */
  attachments: ChatAttachment[];
  /**
   * Optimistic entries for files currently uploading / being analysed so dropped
   * or pasted screenshots appear immediately instead of waiting on the backend.
   */
  pending: PendingAttachment[];
  /**
   * A picture for each held image or video, keyed by the attachment's reference:
   * a local `blob:` URL when its bytes passed through this window (a paste,
   * the file picker, a claimed appshot), else the backend's copy of the file
   * (a drag from the Appshots gallery or Explorer arrives by path only).
   */
  previews: Record<string, string>;
  /** How many files are being read right now — 0 when nothing is in flight. */
  analyzing: number;
  /** Subset of `analyzing` started silently (e.g. background browser-annotation screenshots). */
  silentAnalyzing?: number;
  /** True while a file drag hovers the composer; drives the drop styling. */
  dragging: boolean;
  /** True while a sidebar pull request drag hovers the composer. */
  prDragging: boolean;
  /** Spread onto the element that should accept drops. */
  dragHandlers: ReturnType<typeof usePaneFileDrag>["handlers"];
  /** Attach files chosen by hand (the paperclip) or read off the clipboard. */
  attachFiles: (files: File[], options?: { silent?: boolean }) => void;
  /** Attach local paths granted by the desktop clipboard bridge. */
  attachPaths: (paths: string[]) => void;
  /** Put on the text box: claims a pasted IMAGE, never a pasted text. */
  onPaste: (event: React.ClipboardEvent) => void;
  remove: (reference: string) => void;
  /** Cancel an in-flight upload immediately and drop its optimistic preview. */
  removePending: (id: string) => void;
  clear: () => void;
  /** Hand over the held files and empty the draft WITHOUT releasing their pictures. */
  take: () => HeldFiles;
  /** Put files handed over by `take` back into the draft. */
  restore: (files: HeldFiles) => void;
}

/**
 * Hold files for one chat's next message.
 *
 * `onProblem` is where the caller puts its own error line — this hook does not
 * decide how a surface reports things. It DOES decide how bad the news is: a
 * drop that carried nothing usable is a warning about what was dragged, while
 * an attach that threw is an error about the app, and collapsing the two
 * buries the second.
 *
 * `draft` keeps the files across unmounts: the same owner and key get them
 * back, the way a composer gets its unsent text back. Without it the files
 * live and die with the composer.
 */
export function useChatAttachments(
  target: {
    sessionId: string | null;
    voiceSessionId?: string;
    cwd: string;
    provider: string;
    surface: AgentChatSurface;
  },
  onProblem: (message: string, severity: "warning" | "error") => void,
  draft?: { owner: object; key: string },
  onPullRequest?: (pr: PullRequestDragPayload) => void,
): ChatAttachments {
  const ownRef = useRef<object | null>(null);
  ownRef.current ??= {};
  const owner = draft?.owner ?? ownRef.current;
  const key = draft?.key ?? "";
  const kept = draft !== undefined;
  const held = useSyncExternalStore(subscribeHeld, () => heldFor(owner, key));
  const { attachments, previews } = held;
  const pending = held.pending ?? EMPTY_PENDING;
  const [silentAnalyzing, setSilentAnalyzing] = useState(0);
  const analyzing = pending.length + silentAnalyzing;
  const { sessionId, voiceSessionId, cwd, provider, surface } = target;

  // Object URLs hold the picture in memory until revoked. Files that are not
  // kept for a draft go with the composer; kept ones wait for send or remove.
  useEffect(() => {
    if (kept) return;
    return () => updateHeld(owner, key, (current) => {
      releaseHeldFiles(current);
      return NOTHING_HELD;
    });
  }, [kept, owner, key]);

  const attach = useCallback(
    async (payload: PaneDropPayload, silent = false) => {
      if (isEmptyPayload(payload)) return;
      const uploadTarget = attachmentTarget(owner, key);
      const pendingItems = silent ? [] : buildPendingItems(payload, voiceSessionId ? "" : cwd);
      const batchIds = new Set(pendingItems.map((item) => item.id));
      if (pendingItems.length > 0) {
        updateHeld(owner, uploadTarget.key, (current) => ({
          ...current,
          pending: [...(current.pending ?? []), ...pendingItems],
        }));
      }
      if (silent) setSilentAnalyzing((n) => n + 1);

      const clearBatchPending = () => {
        if (batchIds.size === 0 || uploadTarget.discarded) return;
        updateHeld(owner, uploadTarget.key, (current) => {
          const currentPending = current.pending ?? [];
          if (currentPending.length === 0) return current;
          const keptPending: PendingAttachment[] = [];
          for (const item of currentPending) {
            if (batchIds.has(item.id)) {
              if (item.previewUrl) revokePreview(item.previewUrl);
            } else {
              keptPending.push(item);
            }
          }
          return {
            attachments: current.attachments,
            previews: current.previews,
            ...(keptPending.length ? { pending: keptPending } : {}),
          };
        });
      };

      try {
        let paths = payload.paths;
        if (payload.chatRef && paths.length === 1) {
          const { resolveDroppedChatPath } = await import("@/components/agentic/threads/openPathBeside");
          const resolved = await resolveDroppedChatPath(payload.chatRef, cwd);
          if (resolved) paths = [resolved];
        }
        const { attachments: found, cwd: folder } = await attachChatFilesIn({
          files: payload.files,
          paths,
          sessionId,
          voiceSessionId,
          cwd,
          provider,
          surface,
        });
        watchPendingAnalyses(owner, uploadTarget.key, folder, found);
        if (uploadTarget.discarded) return;
        if (found.length === 0) {
          clearBatchPending();
          onProblem(translate("agent_chat.drop_nothing_usable"), "warning");
          return;
        }
        const silentPictures = silent ? matchPreviews(found, payload.files) : {};
        const paired = pendingItems.length > 0 ? pairWithPending(found, pendingItems) : null;

        // Written to the draft this drop was made in, even when the person
        // switched away while the file was still being read.
        updateHeld(owner, uploadTarget.key, (current) => {
          const currentPending = current.pending ?? [];
          const stillActive = new Set(currentPending.map((item) => item.id));
          const usedPendingIds = new Set<string>();
          const nextPreviews = { ...current.previews };
          // Different images dragged from a chat can all be called image.png.
          const references = new Set(current.attachments.map((item) => item.reference));
          const accepted: ChatAttachment[] = [];

          for (let i = 0; i < found.length; i += 1) {
            const item = found[i];
            const matched = paired ? paired[i] : undefined;
            if (matched && !stillActive.has(matched.id)) {
              // The user removed this optimistic thumbnail while the upload was in flight.
              continue;
            }
            if (references.has(item.reference)) continue;
            references.add(item.reference);
            accepted.push(item);

            let previewUrl: string | undefined;
            if (matched?.previewUrl && attachmentMedia(item) !== null && matchesPreview(matched.previewUrl, folder, item.reference)) {
              previewUrl = matched.previewUrl;
              usedPendingIds.add(matched.id);
            } else if (silentPictures[item.reference]) {
              previewUrl = silentPictures[item.reference];
            } else if (folder && attachmentMedia(item) !== null) {
              previewUrl = attachmentFileUrl(folder, item.reference);
            }

            if (previewUrl) nextPreviews[item.reference] = previewUrl;
          }

          const remainingPending: PendingAttachment[] = [];
          for (const item of currentPending) {
            if (batchIds.has(item.id)) {
              if (!usedPendingIds.has(item.id) && item.previewUrl) {
                revokePreview(item.previewUrl);
              }
            } else {
              remainingPending.push(item);
            }
          }

          return {
            attachments: [...current.attachments, ...accepted],
            previews: nextPreviews,
            ...(remainingPending.length ? { pending: remainingPending } : {}),
          };
        });
      } catch (e) {
        clearBatchPending();
        onProblem((e as Error).message, "error");
      } finally {
        if (silent) setSilentAnalyzing((n) => Math.max(0, n - 1));
      }
    },
    [sessionId, voiceSessionId, cwd, provider, surface, onProblem, owner, key],
  );

  const { dragging: paneDragging, carrying: paneCarrying, handlers: dragHandlers } = usePaneFileDrag(
    useCallback(
      (dt: DataTransfer) => {
        // Read before returning: browsers clear DataTransfer after this event.
        // Native path hints are not a file-read grant on every WebView backend;
        // use the granted File bytes or our own explorer's receipt everywhere.
        void attach(extractPaneDrop(dt));
      },
      [attach],
    ),
    undefined,
    onPullRequest,
  );
  const dragging = paneDragging && paneCarrying === "files";
  const prDragging = paneDragging && paneCarrying === "pr";

  const attachFiles = useCallback(
    (files: File[], options?: { silent?: boolean }) => {
      if (files.length > 0) void attach({ paths: [], files }, Boolean(options?.silent));
    },
    [attach],
  );

  const attachPaths = useCallback(
    (paths: string[]) => {
      if (paths.length > 0) void attach({ paths, files: [] });
    },
    [attach],
  );

  const onPaste = useCallback(
    (event: React.ClipboardEvent) => {
      // Text paste belongs to the browser and must keep working — this only
      // claims what a text box would otherwise DISCARD: an image on the
      // clipboard, which is what PrintScreen and Ctrl+V produce.
      const files = extractPasteFiles(event.clipboardData).map((f) =>
        nameClipboardFile(f, "chat"),
      );
      if (files.length === 0) return;
      event.preventDefault();
      void attach({ paths: [], files });
    },
    [attach],
  );

  const remove = useCallback((reference: string) => {
    updateHeld(owner, key, (current) => {
      const rest = { ...current.previews };
      if (rest[reference]) revokePreview(rest[reference]);
      delete rest[reference];
      return {
        attachments: current.attachments.filter((a) => a.reference !== reference),
        previews: rest,
        ...(current.pending?.length ? { pending: current.pending } : {}),
      };
    });
  }, [owner, key]);

  const removePending = useCallback((id: string) => {
    updateHeld(owner, key, (current) => {
      const currentPending = current.pending ?? [];
      const targetItem = currentPending.find((item) => item.id === id);
      if (!targetItem) return current;
      if (targetItem.previewUrl) revokePreview(targetItem.previewUrl);
      const nextPending = currentPending.filter((item) => item.id !== id);
      return {
        attachments: current.attachments,
        previews: current.previews,
        ...(nextPending.length ? { pending: nextPending } : {}),
      };
    });
  }, [owner, key]);

  const clear = useCallback(() => {
    updateHeld(owner, key, (current) => {
      releaseHeldFiles(current);
      return NOTHING_HELD;
    });
  }, [owner, key]);

  const take = useCallback((): HeldFiles => {
    const current = heldFor(owner, key);
    const remainingPending = current.pending?.length ? current.pending : undefined;
    updateHeld(owner, key, () =>
      remainingPending ? { attachments: [], previews: {}, pending: remainingPending } : NOTHING_HELD,
    );
    return { attachments: current.attachments, previews: current.previews };
  }, [owner, key]);

  const restore = useCallback((files: HeldFiles) => {
    restoreHeldFiles(owner, key, files);
  }, [owner, key]);

  return {
    attachments,
    pending,
    previews,
    analyzing,
    silentAnalyzing,
    dragging,
    prDragging,
    dragHandlers,
    attachFiles,
    attachPaths,
    onPaste,
    remove,
    removePending,
    clear,
    take,
    restore,
  };
}

const IMAGE_EXT = /\.(png|jpe?g|gif|webp|avif|bmp|ico|heic|heif|tiff?)$/i;
const VIDEO_EXT = /\.(mp4|m4v|webm|mov)$/i;
const PDF_EXT = /\.pdf$/i;
const SVG_EXT = /\.svg$/i;

function mediaForFile(file: File): "image" | "video" | null {
  const name = file.name || "";
  if (file.type === "image/svg+xml" || SVG_EXT.test(name)) return null;
  if (file.type.startsWith("video/") || VIDEO_EXT.test(name)) return "video";
  if (file.type.startsWith("image/") || IMAGE_EXT.test(name)) return "image";
  return null;
}

/**
 * Internal explorer drops and desktop paste carry authorized paths. For a
 * picture already inside the active workspace, ask the existing sandboxed
 * attachment route while analysis runs. A path hint from a chat still needs
 * resolution first. Outside files must wait for the backend's own copy.
 */
function workspaceImage(cwd: string, path: string): string | undefined {
  const root = cwd.replaceAll("\\", "/").replace(/\/+$/, "") + "/";
  const file = path.replaceAll("\\", "/");
  if (!cwd || !/^(?:[a-z]:\/|\/(?!\/))/i.test(root) || !file.startsWith(root)) return;
  const relative = file.slice(root.length);
  if (relative.split("/").some(part => !part || part === "." || part === ".." || part.includes(":"))) return;
  // A workspace file can change without changing its name.
  return attachmentFileUrl(cwd, '"' + relative + '"') + "&draft=" + Date.now();
}

function matchesPreview(url: string, folder: string, reference: string): boolean {
  if (url.startsWith("blob:")) return true;
  // A changed target, copied file or resolved link owns the server's receipt.
  const quoted = reference.startsWith("@") ? '"' + reference.slice(1) + '"' : reference;
  return !!folder && url.startsWith(attachmentFileUrl(folder, quoted) + "&draft=");
}

function buildPendingItems(payload: PaneDropPayload, cwd: string): PendingAttachment[] {
  const out: PendingAttachment[] = [];
  const canPreview = typeof URL.createObjectURL === "function";
  for (const path of payload.paths) {
    const name = path.split(/[/\\]/).filter(Boolean).pop() || path;
    const media = attachmentMedia({ name, kind: IMAGE_EXT.test(name) ? "image" : "other" });
    const kind = media === "image" ? "image" : PDF_EXT.test(name) ? "pdf" : "other";
    const previewUrl = media === "image" && !payload.chatRef ? workspaceImage(cwd, path) : undefined;
    out.push({ id: nextPendingId(), name, kind, media, ...(previewUrl ? { previewUrl } : {}) });
  }
  for (const file of payload.files) {
    const name = file.name || "file";
    const media = mediaForFile(file);
    const kind = media === "image" ? "image" : file.type === "application/pdf" || PDF_EXT.test(name) ? "pdf" : "other";
    const previewUrl = media && canPreview ? URL.createObjectURL(file) : undefined;
    out.push({ id: nextPendingId(), name, kind, media, ...(previewUrl ? { previewUrl } : {}) });
  }
  return out;
}

function pairWithPending(
  found: ChatAttachment[],
  pendingItems: PendingAttachment[],
): Array<PendingAttachment | undefined> {
  const paired: Array<PendingAttachment | undefined> = new Array(found.length).fill(undefined);
  const used = new Set<string>();

  // Pass 1: exact filename match.
  for (let i = 0; i < found.length; i += 1) {
    const match = pendingItems.find((p) => p.name === found[i].name && !used.has(p.id));
    if (match) {
      used.add(match.id);
      paired[i] = match;
    }
  }
  // Pass 2: suffix match (timestamped or sanitized names returned by the backend).
  for (let i = 0; i < found.length; i += 1) {
    if (paired[i]) continue;
    const item = found[i];
    const itemMedia = attachmentMedia(item);
    const match = pendingItems.find(
      (p) =>
        !used.has(p.id) &&
        p.media === itemMedia &&
        (item.name.endsWith(p.name) || p.name.endsWith(item.name)),
    );
    if (match) {
      used.add(match.id);
      paired[i] = match;
    }
  }
  // Pass 3: single-file drop/paste whose filename was renamed (e.g. clipboard paste).
  if (found.length === 1 && pendingItems.length === 1 && !paired[0]) {
    used.add(pendingItems[0].id);
    paired[0] = pendingItems[0];
  }
  // Pass 4: positional match when backend preserved arrival order 1:1.
  if (found.length === pendingItems.length) {
    for (let i = 0; i < found.length; i += 1) {
      if (!paired[i] && !used.has(pendingItems[i].id)) {
        used.add(pendingItems[i].id);
        paired[i] = pendingItems[i];
      }
    }
  }
  return paired;
}

/** Whether a held file can be drawn as a picture or a video, from its name. */
export function attachmentMedia(item: Pick<ChatAttachment, "name" | "kind">): "image" | "video" | null {
  if (VIDEO_EXT.test(item.name)) return "video";
  if (item.kind === "image" || IMAGE_EXT.test(item.name)) return "image";
  return null;
}

/**
 * How often a still-reading attachment is asked about its analysis, and the
 * longest the composer keeps asking. A vision describe can take a minute on a
 * local model; past the deadline the chip simply stays "not described" — the
 * same outcome an analysis that never finished always had.
 */
const ANALYSIS_POLL_MS = 2500;
const ANALYSIS_POLL_DEADLINE_MS = 90_000;

/**
 * Poll ``/attachments/analysis`` for every attachment the backend marked
 * ``pending`` and fold the finished reading into the held draft, so the chip
 * flips from "not described" to the description the send will actually carry.
 * A removed chip or a switched draft simply finds nothing to update.
 */
function watchPendingAnalyses(
  owner: object,
  key: string,
  cwd: string,
  found: ChatAttachment[],
): void {
  const waiting = found.filter((item) => item.pending);
  if (waiting.length === 0 || !cwd) return;
  const deadline = Date.now() + ANALYSIS_POLL_DEADLINE_MS;
  const remaining = new Map(waiting.map((item) => [item.name, item]));

  const step = async (): Promise<void> => {
    for (const [name, item] of [...remaining]) {
      if (Date.now() > deadline) {
        remaining.clear();
        return;
      }
      let status = "";
      let analysis: ChatAttachment | null = null;
      try {
        const query = new URLSearchParams({ cwd, reference: item.reference });
        const res = await fetch(`/api/agent-chat/attachments/analysis?${query}`, {
          credentials: "same-origin",
        });
        if (res.ok) {
          const data = (await res.json().catch(() => null)) as {
            status?: string;
            analysis?: ChatAttachment;
          } | null;
          status = data?.status ?? "";
          analysis = data?.analysis ?? null;
        }
      } catch {
        // A dropped poll is not an answer: try again on the next tick.
        continue;
      }
      if (status === "ready" && analysis) {
        remaining.delete(name);
        updateHeld(owner, key, (current) => ({
          attachments: current.attachments.map((held) =>
            held.name === name ? { ...held, ...analysis, pending: false } : held,
          ),
          previews: current.previews,
        }));
      } else if (status !== "running") {
        remaining.delete(name);
      }
    }
    if (remaining.size > 0) window.setTimeout(() => void step(), ANALYSIS_POLL_MS);
  };
  void step();
}

/**
 * Pair the images and videos the backend read with the bytes that went up,
 * for a picture in the composer. The backend may store a file under another name
 * (a clipboard image gets one, a clash gets a suffix), so an exact name match
 * comes first and a lone image on both sides pairs by being alone. Anything
 * still unpaired gets no picture rather than the wrong one.
 */
export function matchPreviews(found: ChatAttachment[], files: File[]): Record<string, string> {
  if (typeof URL.createObjectURL !== "function") return {};
  const images = files.filter((f) => f.type.startsWith("image/") || f.type.startsWith("video/"));
  const read = found.filter((item) => attachmentMedia(item) !== null);
  const out: Record<string, string> = {};
  const used = new Set<File>();
  for (const item of read) {
    const file = images.find((f) => f.name === item.name && !used.has(f));
    if (file) {
      used.add(file);
      out[item.reference] = URL.createObjectURL(file);
    }
  }
  if (Object.keys(out).length === 0 && images.length === 1 && read.length === 1) {
    out[read[0].reference] = URL.createObjectURL(images[0]);
  }
  return out;
}
