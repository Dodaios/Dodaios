import { useState, type DragEvent, type RefObject } from "react";
import { THREAD_DRAG_MIME, threadTitle, useThreadChatStore } from "./threadModel";
import {
  caretRectInMirror,
  insertMention,
  mentionLabel,
  offsetInMirror,
  outsideMentions,
  type ThreadMention,
} from "./threadMentions";
import {
  CHAT_FILE_DRAG_MIME,
  draftFileMentions,
  prepareDroppedFileMention,
  readChatFileDrag,
  type FileMention,
} from "./fileMentions";

import {
  PR_DRAG_MIME, prepareDroppedPrMention, readPullRequestDrag, type PullRequestMention,
} from "./prMentions";

export interface InlineMentionDropOptions {
  threadKey: string;
  keyRef: RefObject<string>;
  cwd: string;
  value: string;
  setValue: (next: string) => void;
  mentions: readonly ThreadMention[];
  setMentions: (next: ThreadMention[]) => void;
  prMentions: readonly PullRequestMention[];
  setPrMentions: (next: PullRequestMention[]) => void;
  fileMentions: readonly FileMention[];
  setFileMentions: (next: FileMention[]) => void;
  setFileMentionsState: (next: FileMention[]) => void;
  allNamed: readonly { start: number; end: number }[];
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  magicRef: RefObject<HTMLDivElement | null>;
  frameRef: RefObject<HTMLDivElement | null>;
  onFocusDraft: () => void;
}

/**
 * Handles dragging a thread, pull request or chat-output file link into
 * the thread composer: measures the live drop caret on the text mirror and
 * inserts `@<label>` right at the dropped offset.
 */
export function useInlineMentionDrop(opts: InlineMentionDropOptions) {
  const [dropCaret, setDropCaret] = useState<{ offset: number; left: number; top: number; height: number } | null>(null);
  const [mentionDrag, setMentionDrag] = useState(false);

  const carriesInline = (event: DragEvent<HTMLElement>) =>
    [THREAD_DRAG_MIME, CHAT_FILE_DRAG_MIME, PR_DRAG_MIME].some(type => event.dataTransfer.types.includes(type));

  const offsetAt = (event: DragEvent<HTMLElement>): number | null => {
    const mirror = opts.magicRef.current;
    const box = opts.textareaRef.current;
    if (!mirror || !box) return null;
    const boxEvents = box.style.pointerEvents;
    const mirrorEvents = mirror.style.pointerEvents;
    box.style.pointerEvents = "none";
    mirror.style.pointerEvents = "auto";
    try {
      const offset = offsetInMirror(mirror, event.clientX, event.clientY);
      return outsideMentions(offset === null ? opts.value.length : Math.min(offset, opts.value.length), opts.allNamed, opts.value);
    } finally {
      box.style.pointerEvents = boxEvents;
      mirror.style.pointerEvents = mirrorEvents;
    }
  };

  const endMentionDrag = () => {
    setMentionDrag(false);
    setDropCaret(null);
  };

  const handlers = {
    onDragEnter: (event: DragEvent<HTMLDivElement>) => {
      if (!carriesInline(event)) return;
      event.preventDefault();
      setMentionDrag(true);
    },
    onDragOver: (event: DragEvent<HTMLDivElement>) => {
      if (!carriesInline(event)) return;
      event.preventDefault();
      event.stopPropagation();
      event.dataTransfer.dropEffect = event.dataTransfer.effectAllowed === "move" ? "move" : "copy";
      if (!mentionDrag) { setMentionDrag(true); return; }
      const offset = offsetAt(event);
      const mirror = opts.magicRef.current;
      const frame = opts.frameRef.current;
      const rect = offset !== null && mirror && frame ? caretRectInMirror(mirror, frame, offset) : null;
      setDropCaret((current) => {
        if (offset === null || !rect) return null;
        if (current && current.offset === offset && current.left === rect.left && current.top === rect.top) return current;
        return { offset, ...rect };
      });
    },
    onDragLeave: (event: DragEvent<HTMLDivElement>) => {
      const next = event.relatedTarget as Node | null;
      if (next && event.currentTarget.contains(next)) return;
      endMentionDrag();
    },
    onDrop: (event: DragEvent<HTMLDivElement>) => {
      const isThread = event.dataTransfer.types.includes(THREAD_DRAG_MIME);
      const isFile = !isThread && event.dataTransfer.types.includes(CHAT_FILE_DRAG_MIME);
      const isPr = !isThread && !isFile && event.dataTransfer.types.includes(PR_DRAG_MIME);
      if (!isThread && !isFile && !isPr) return;
      event.preventDefault();
      event.stopPropagation();
      const offset = dropCaret?.offset ?? offsetAt(event) ?? opts.value.length;
      endMentionDrag();
      let placed: { text: string; caret: number };
      if (isPr) {
        const payload = readPullRequestDrag(event.dataTransfer);
        if (!payload) return;
        const { mention, isNew } = prepareDroppedPrMention(payload, opts.prMentions);
        placed = insertMention(opts.value, offset, mention.label);
        if (isNew) opts.setPrMentions([...opts.prMentions, mention]);
      } else if (isFile) {
        const payload = readChatFileDrag(event.dataTransfer);
        if (!payload) return;
        const key = opts.threadKey;
        const { mention, isNew } = prepareDroppedFileMention(payload, opts.fileMentions, opts.cwd, (label, resolvedPath) => {
          const updated = (draftFileMentions.get(key) ?? []).map((row) => (row.label === label ? { ...row, path: resolvedPath } : row));
          if (updated.length) draftFileMentions.set(key, updated);
          if (key === opts.keyRef.current) opts.setFileMentionsState(updated);
        });
        placed = insertMention(opts.value, offset, mention.label);
        if (isNew) opts.setFileMentions([...opts.fileMentions, mention]);
      } else {
        const sessionId = event.dataTransfer.getData(THREAD_DRAG_MIME);
        if (!sessionId) return;
        const session = useThreadChatStore.getState().sessions.find((row) => row.session_id === sessionId);
        const known = opts.mentions.find((row) => row.sessionId === sessionId);
        const mention = known ?? {
          sessionId,
          label: mentionLabel(threadTitle(session), opts.mentions.map((row) => row.label)),
          provider: session?.provider ?? "",
        };
        placed = insertMention(opts.value, offset, mention.label);
        if (!known) opts.setMentions([...opts.mentions, mention]);
      }
      opts.setValue(placed.text);
      opts.onFocusDraft();
      const box = opts.textareaRef.current;
      box?.focus();
      requestAnimationFrame(() => box?.setSelectionRange(placed.caret, placed.caret));
    },
  };

  return { dropCaret, mentionDrag, carriesInline, handlers };
}
