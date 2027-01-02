import type { AgentChatEvent } from "@/lib/agentChatApi";
import { isNodeSlug } from "@/components/nodes/nodeModel";
import type { Timeline } from "./reduce";

/**
 * A system line that is not a turn: the agent society posts a delegated
 * task's result here ("Gmail agent is done: …"), a learned skill, a login
 * request. Stored server-side as a `notice` event, so a reopened chat still
 * shows it.
 */
export interface NoticeItem {
  inWorkLog?: boolean;
  /** A wait for the network its turn ended in. */
  pausedEarlier?: boolean;
  type: "notice";
  id: string;
  /** Latest page notice behind a node card that kept its original row. */
  pageRevision?: string;
  /** The server's notice kind — "society_result", "learned_skill", … */
  kind: string;
  text: string;
  agentName: string;
  agentId: string;
  /** "done" | "blocked" | "" for notices that carry no outcome. */
  status: string;
  tsMs: number;
  /** The raw notice payload — a proposal card reads its kind, summary, reason, payload. */
  data: Record<string, unknown>;
  /** A proposal's outcome once the person decided: "applied" | "rejected" | "failed" | "". */
  resolved: string;
}

/** End a running turn's open wait for the network in place: with `resumed`, or as the pause the turn stopped in. */
export function endNetworkWait(base: Timeline, turnId: unknown, resumed?: NoticeItem): Timeline {
  const index = base.items.findIndex((item) => item.type === "turn" && item.id === turnId);
  const turn = base.items[index];
  if (turn?.type !== "turn" || turn.status !== "running") return base;
  const log = turn.networkNotices;
  const last = log?.at(-1);
  if (!log || !last || last.kind !== "network_waiting" || last.pausedEarlier) return base;
  const notice: NoticeItem = resumed ?? { ...last, pausedEarlier: true };
  const items = base.items.map((item) => item === last ? notice : item);
  items[index] = { ...turn, networkNotices: [...log.slice(0, -1), notice] };
  return { ...base, items };
}

export const seniorNotices = new Set(["pushback_warning", "drift_detected", "follow_up_sent", "senior_handoff"]);

/** Only the last retry receives the final verdict. A later retry is itself the earlier retry's outcome. */
function appendRunUpdate(base: Timeline, notice: NoticeItem): Timeline {
  const { run_id, session_id, turn_id, verdict } = notice.data;
  if (!run_id) return base;
  const closing = notice.kind === "drift_resolved";
  const retry = notice.kind === "follow_up_sent";
  const final = notice.kind === "senior_handoff";
  const items = base.items.map((row) => {
    if (row.type !== "notice" || row.resolved || row.data.run_id !== run_id) return row;
    // Plan workers can share a run id. Only the plan verdict closes every worker.
    if (!final && session_id && row.data.session_id && row.data.session_id !== session_id) return row;
    if (row.kind === "drift_detected" && (!closing || row.data.turn_id === turn_id)) {
      return { ...row, resolved: "closed" };
    }
    if (row.kind === "follow_up_sent" && (retry || final)) {
      return { ...row, resolved: retry ? "retried" : String(verdict || "unverified") };
    }
    return row;
  });
  if (!closing) items.push(notice);
  return { ...base, items };
}

/** Append a timeline notice, or finish an existing call or insight card in its original place. */
export function appendChatNotice(base: Timeline, event: AgentChatEvent): Timeline {
  const p = event.payload ?? {};
  const field = (key: string) => typeof p[key] === "string" ? p[key] as string : "";
  const notice: NoticeItem = {
    type: "notice", id: `n-${event.seq || event.ts_ms}`, tsMs: event.ts_ms,
    kind: field("kind"), text: field("text"), agentName: field("agent_name"), agentId: field("agent_id"),
    status: field("status"), data: p, resolved: "",
  };
  if (notice.kind === "drift_resolved" || (seniorNotices.has(notice.kind) && p.run_id)) {
    return appendRunUpdate(base, notice);
  }
  if (typeof p.turn_id === "string" && (notice.kind === "network_waiting" || notice.kind === "network_resumed")) {
    const index = base.items.findIndex((item) => item.type === "turn" && item.id === p.turn_id);
    const turn = base.items[index];
    if (turn?.type === "turn") {
      // Messenger views still consume the standalone notice.
      notice.inWorkLog = true;
      const ended = notice.kind === "network_resumed" ? endNetworkWait(base, p.turn_id, notice) : base;
      if (ended !== base) return ended;
      const items = base.items.slice();
      items[index] = { ...turn, networkNotices: [...(turn.networkNotices ?? []), notice] };
      return { ...base, items: [...items, notice] };
    }
  }
  // Node edits post the page again. Keep one stable row while the node is
  // built, including on replay, so edits never remount the card or move it
  // below intervening messages. A later request gets its own card.
  if (notice.kind === "report" && notice.text.trim() && field("artifact")) {
    const [slug, path] = field("artifact").split("::", 2);
    if (path && isNodeSlug(slug)) {
      for (let i = base.items.length - 1; i >= 0; i--) {
        const item = base.items[i];
        if (item.type === "user") break;
        if (item.type !== "notice" || item.kind !== notice.kind || item.data.artifact !== p.artifact) continue;
        const items = base.items.slice();
        items[i] = { ...notice, id: item.id, tsMs: item.tsMs, pageRevision: notice.id };
        return { ...base, items };
      }
    }
  }
  if (notice.kind === "proactive_insight_resolved") {
    if (!p.insight_id) return base;
    const index = base.items.findIndex((item) =>
      item.type === "notice" && item.kind === "proactive_insight" && item.data.insight_id === p.insight_id);
    if (index < 0) return base;
    const items = base.items.slice();
    const previous = items[index] as NoticeItem;
    if (notice.status === "reopened") {
      const nextData = { ...previous.data };
      delete nextData.chosen_option_id;
      delete nextData.chosen_option_label;
      delete nextData.feedback;
      items[index] = { ...previous, resolved: "", status: "", data: nextData };
    } else {
      const settled = notice.status || "dismissed";
      items[index] = {
        ...previous,
        resolved: settled,
        status: settled,
        data: {
          ...previous.data,
          chosen_option_id: field("option_id"),
          chosen_option_label: field("option_label"),
          feedback: notice.status,
        },
      };
    }
    return { ...base, items };
  }
  if (notice.kind === "call_recap" && p.call_id) {
    const index = base.items.findIndex((item) =>
      item.type === "notice" && item.kind === notice.kind && item.data.call_id === p.call_id);
    if (index >= 0) {
      if (notice.status === "pending") return base;
      const items = base.items.slice();
      const previous = items[index] as NoticeItem;
      items[index] = { ...notice, id: previous.id, tsMs: previous.tsMs };
      return { ...base, items };
    }
  }
  return {
    ...base,
    ...(notice.kind === "context_handover" || notice.kind === "provider_failover" ? { context: undefined } : {}),
    items: [...base.items, notice],
  };
}
