import { create } from "zustand";

/**
 * Staged inline code-review comments attached to lines in the side panel's
 * File/Change view, waiting to travel with the next message in a thread's
 * composer. Works uniformly across every coding-agent runner.
 */
export interface FileReviewComment {
  id: string;
  /** Absolute or resolved path to reopen the file when clicking the chip. */
  filePath: string;
  /** Project-relative or clean display path shown to the person and the agent. */
  displayPath: string;
  /** Thread folder for reopening relative paths. */
  folder: string;
  /** 1-indexed start line (inclusive). */
  startLine: number;
  /** 1-indexed end line (inclusive). */
  endLine: number;
  /** Which side of a diff the line belongs to ("old" for deleted lines). */
  side: "new" | "old";
  /** Short snippet of the commented line(s), included in the prompt for context. */
  codeSnippet: string;
  /** The person's review comment text. */
  comment: string;
  createdAt: number;
}

export type NewFileReviewComment = Omit<FileReviewComment, "id" | "createdAt">;

export const NO_FILE_COMMENTS: readonly FileReviewComment[] = [];

let nextCommentSeq = 1;
function newCommentId(): string {
  return `fc-${Date.now().toString(36)}-${(nextCommentSeq++).toString(36)}`;
}

/** Normalize a file path for case-insensitive / slash-agnostic matching. */
export function normalizeCommentFileKey(path: string): string {
  return path.trim().replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

/** `L65` for a single line, `L65–L72` for a multi-line range, or `diff` for unplaced lines. */
export function formatLineRange(startLine: number, endLine: number, side: "new" | "old" = "new"): string {
  const lo = Math.min(startLine, endLine);
  const hi = Math.max(startLine, endLine);
  if (lo <= 0 && hi <= 0) return side === "old" ? "diff (−)" : "diff";
  const range = lo === hi ? `L${lo}` : `L${lo}–L${hi}`;
  return side === "old" ? `${range} (−)` : range;
}

/** Short file name (`openPathBeside.test.ts`) from a display or absolute path. */
export function shortCommentFileName(path: string): string {
  const clean = path.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  const cut = clean.lastIndexOf("/");
  return cut < 0 ? clean : clean.slice(cut + 1);
}

/**
 * Format staged inline file comments into a structured Markdown context block
 * so any coding agent receives exact file paths, line ranges, snippets, and
 * review instructions without manual copy-pasting.
 */
export function formatFileCommentsForPrompt(
  comments: readonly FileReviewComment[],
  userText: string,
): string {
  const body = userText.trim();
  const nonEmpty = comments.filter((item) => item.comment.trim().length > 0);
  if (nonEmpty.length === 0) return body;

  const lines: string[] = ["[Inline File Comments]"];
  nonEmpty.forEach((item, index) => {
    const loc = formatLineRange(item.startLine, item.endLine, item.side);
    const label = item.displayPath || item.filePath;
    lines.push(`${index + 1}. \`${label}\` (${loc}):`);
    const snippet = item.codeSnippet.trimEnd();
    if (snippet) {
      lines.push("```");
      lines.push(snippet);
      lines.push("```");
    }
    lines.push(`Comment: ${item.comment.trim()}`);
  });

  const block = lines.join("\n");
  return body ? `${block}\n\n${body}` : block;
}

interface FileCommentsState {
  byTarget: Record<string, FileReviewComment[]>;
  focusNonce: Record<string, number>;
  addComment: (targetKey: string, input: NewFileReviewComment) => FileReviewComment;
  updateComment: (targetKey: string, commentId: string, comment: string) => void;
  removeComment: (targetKey: string, commentId: string) => void;
  clearTarget: (targetKey: string) => void;
  takeComments: (targetKey: string) => FileReviewComment[];
  restoreComments: (targetKey: string, comments: readonly FileReviewComment[]) => void;
  requestFocus: (targetKey: string) => void;
}

export const useFileCommentsStore = create<FileCommentsState>((set, get) => ({
  byTarget: {},
  focusNonce: {},

  addComment: (targetKey, input) => {
    const startLine = Math.min(input.startLine, input.endLine);
    const endLine = Math.max(input.startLine, input.endLine);
    const created: FileReviewComment = {
      ...input,
      startLine,
      endLine,
      comment: input.comment.trim(),
      id: newCommentId(),
      createdAt: Date.now(),
    };
    set((state) => ({
      byTarget: {
        ...state.byTarget,
        [targetKey]: [...(state.byTarget[targetKey] ?? []), created],
      },
    }));
    return created;
  },

  updateComment: (targetKey, commentId, comment) => {
    const trimmed = comment.trim();
    if (!trimmed) {
      get().removeComment(targetKey, commentId);
      return;
    }
    set((state) => {
      const list = state.byTarget[targetKey];
      if (!list) return state;
      return {
        byTarget: {
          ...state.byTarget,
          [targetKey]: list.map((item) => (item.id === commentId ? { ...item, comment: trimmed } : item)),
        },
      };
    });
  },

  removeComment: (targetKey, commentId) => {
    set((state) => {
      const list = state.byTarget[targetKey];
      if (!list) return state;
      const next = list.filter((item) => item.id !== commentId);
      if (next.length === 0) {
        const { [targetKey]: _removed, ...rest } = state.byTarget;
        return { byTarget: rest };
      }
      return { byTarget: { ...state.byTarget, [targetKey]: next } };
    });
  },

  clearTarget: (targetKey) => {
    set((state) => {
      if (!(targetKey in state.byTarget)) return state;
      const { [targetKey]: _removed, ...rest } = state.byTarget;
      return { byTarget: rest };
    });
  },

  takeComments: (targetKey) => {
    const current = get().byTarget[targetKey];
    if (!current || current.length === 0) return [];
    set((state) => {
      const { [targetKey]: _removed, ...rest } = state.byTarget;
      return { byTarget: rest };
    });
    return current;
  },

  restoreComments: (targetKey, comments) => {
    if (comments.length === 0) return;
    set((state) => ({
      byTarget: {
        ...state.byTarget,
        [targetKey]: [...comments, ...(state.byTarget[targetKey] ?? [])],
      },
    }));
  },

  requestFocus: (targetKey) => {
    set((state) => ({
      focusNonce: {
        ...state.focusNonce,
        [targetKey]: (state.focusNonce[targetKey] ?? 0) + 1,
      },
    }));
  },
}));
