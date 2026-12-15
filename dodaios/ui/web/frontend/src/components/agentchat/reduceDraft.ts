import {
  parseOutboundChecks,
  parsePreview,
  type ApprovalEdits,
  type ApprovalPreview,
  type HardLimit,
  type OutboundCheck,
} from "./actionCard/approvalInfo";
import type { TimelineItem, ToolBlock, TurnBlock, TurnItem } from "./reduce";

/**
 * A standalone inline outbound draft card (`draft_required` / `draft_resolved`,
 * `dodaios/agent_chat/draft_cards.py`).
 */
export interface DraftState {
  draftId: string;
  copyOnly?: boolean;
  kind: string;
  channel: string;
  toolName: string;
  summary: string;
  preview: ApprovalPreview;
  hardLimit?: HardLimit;
  checks?: OutboundCheck[];
  /** `null` while open; `"send" | "save_draft" | "discard" | "superseded"` once settled. */
  decision: string | null;
  edited?: ApprovalEdits;
  url?: string;
  note?: string;
}

const text = (v: unknown): string => (typeof v === "string" ? v : "");

export function parseEdited(raw: unknown): ApprovalEdits | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const out: ApprovalEdits = {};
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    const row = value && typeof value === "object" ? (value as Record<string, unknown>) : null;
    if (row) out[key] = { before: text(row.before), after: text(row.after) };
  }
  return Object.keys(out).length ? out : null;
}

export function draftBlockFrom(p: Record<string, unknown>, tsMs: number): ToolBlock | null {
  const draftId = text(p.draft_id);
  const preview = parsePreview(p.preview);
  if (!draftId || !preview) return null;
  const rawLimit = text(p.hard_limit) as HardLimit;
  const hardLimit = rawLimit === "money" || rawLimit === "credentials" || rawLimit === "permanent_delete" || rawLimit === "new_recipient"
    ? rawLimit : undefined;
  const checks = parseOutboundChecks(p.checks);
  const draft: DraftState = {
    draftId,
    copyOnly: p.copy_only === true,
    kind: text(p.kind) || preview.cls,
    channel: text(p.channel) || preview.draft?.channel || "",
    toolName: text(p.tool_name),
    summary: text(p.summary),
    preview,
    ...(hardLimit ? { hardLimit } : {}),
    ...(checks?.length ? { checks } : {}),
    decision: null,
  };
  return {
    kind: "tool",
    callId: `draft:${draftId}`,
    name: draft.toolName || draft.kind,
    input: p.input ?? null,
    output: null,
    isError: false,
    durationMs: null,
    approval: null,
    draft,
    startedMs: tsMs,
  };
}

export function settleTimelineDraft(tl: { items: TimelineItem[] }, p: Record<string, unknown>): TimelineItem[] | null {
  const draftId = text(p.draft_id);
  if (!draftId) return null;
  const items = tl.items.map((item) =>
    item.type === "turn"
      ? settleTurnDraft(item, draftId, text(p.decision) || "discard", parseEdited(p.edited) ?? undefined, text(p.url) || undefined, text(p.note) || undefined)
      : item,
  );
  return items.some((item, i) => item !== tl.items[i]) ? items : null;
}

export function settleTurnDraft(
  turn: TurnItem,
  draftId: string,
  decision: string,
  edited?: ApprovalEdits,
  url?: string,
  note?: string,
): TurnItem {
  let changed = false;
  const patch = (blocks: TurnBlock[]): TurnBlock[] =>
    blocks.map((b) => {
      if (b.kind !== "tool") return b;
      if (b.draft?.draftId === draftId && b.draft.decision === null) {
        changed = true;
        return {
          ...b,
          draft: {
            ...b.draft,
            decision,
            ...(edited ? { edited } : {}),
            ...(url ? { url } : {}),
            ...(note ? { note } : {}),
          },
        };
      }
      return b;
    });
  const blocks = patch(turn.blocks);
  return changed ? { ...turn, blocks } : turn;
}
