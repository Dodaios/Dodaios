import type { AgentChatEvent } from "@/lib/agentChatApi";
import { isNodeSlug } from "@/components/nodes/nodeModel";
import type { NoticeItem, Timeline } from "./reduce";

/** Append a timeline notice, or finish an existing call or insight card in its original place. */
export function appendChatNotice(base: Timeline, event: AgentChatEvent): Timeline {
  const p = event.payload ?? {};
  const field = (key: string) => typeof p[key] === "string" ? p[key] as string : "";
  const notice: NoticeItem = {
    type: "notice", id: `n-${event.seq || event.ts_ms}`, tsMs: event.ts_ms,
    kind: field("kind"), text: field("text"), agentName: field("agent_name"), agentId: field("agent_id"),
    status: field("status"), data: p, resolved: "",
  };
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
    ...(notice.kind === "context_handover" ? { context: undefined } : {}),
    items: [...base.items, notice],
  };
}
