import type { AgentChatEvent } from "@/lib/agentChatApi";
import type { NoticeItem, Timeline } from "./reduce";

/** Append a timeline notice, or finish an existing call card in its original place. */
export function appendChatNotice(base: Timeline, event: AgentChatEvent): Timeline {
  const p = event.payload ?? {};
  const field = (key: string) => typeof p[key] === "string" ? p[key] as string : "";
  const notice: NoticeItem = {
    type: "notice", id: `n-${event.seq || event.ts_ms}`, tsMs: event.ts_ms,
    kind: field("kind"), text: field("text"), agentName: field("agent_name"), agentId: field("agent_id"),
    status: field("status"), data: p, resolved: "",
  };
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
