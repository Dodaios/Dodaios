import type { DiscoveredAgent } from "@/components/agentic/threads/subagents";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";
import { foldSession, type AlpineAgent } from "./evidence";

/** A discovered CLI transcript belongs only to its declared parent tree. */
export function addDiscovered(projectId: string, session: AgentChatSession, events: AgentChatEvent[], agents: DiscoveredAgent[], clearedMs: number) {
  const view = foldSession(projectId, session, events);
  if (!session.vendor_session) return view;
  const existing = new Map(events.filter(event => event.kind === "subagent_started" && event.payload.thread_id).map(event =>
    [String(event.payload.thread_id), JSON.stringify([session.session_id, event.payload.turn_id, event.payload.agent_id])]));
  const known = new Map<string,string>([[session.vendor_session, session.session_id]]);
  const pending = new Map(agents.filter(a => a.thread_id && a.started_ms >= clearedMs && a.thread_id !== session.vendor_session).map(a => [a.thread_id,a]));
  while (pending.size) {
    const count = pending.size;
    for (const [thread, child] of pending) {
      const parent = known.get(child.parent_thread_id);
      if (!parent) continue;
      const id = existing.get(thread) ?? JSON.stringify([session.session_id, "transcript", thread]);
      known.set(thread, id);
      pending.delete(thread);
      const row: AlpineAgent = { id, sessionId: session.session_id, name: child.nickname || child.path || child.role || thread,
        title: child.role || child.model || "", updatedMs: child.updated_ms,
        state: child.status === "done" ? "delivered" : child.status === "failed" ? "failed" : child.status === "stopped" ? "stopped" :
          child.status === "running" && session.running ? "working" : "idle" };
      const index = view.agents.findIndex(agent => agent.id === id);
      if (index >= 0) view.agents[index] = row;
      else view.agents.push(row);
      view.links = view.links.filter(link => link.to !== id);
      view.links.push({id, from:parent, to:id});
      // Discovery returns the child's ordered tool records without database sequence numbers.
      const turnId = thread;
      const source: AgentChatEvent[] = [{seq: 1, ts_ms:child.started_ms, kind:"turn_started", payload:{turn_id:turnId}}];
      for (const event of child.events) {
        if (event.kind !== "tool_call" && event.kind !== "tool_result" && event.kind !== "assistant_text") continue;
        source.push({...event, seq:source.length+1, payload:{...event.payload, turn_id:turnId}});
      }
      if (child.status === "done") {
        if (child.summary) source.push({seq:source.length+1, ts_ms:child.updated_ms, kind:"assistant_text", payload:{turn_id:turnId,text:child.summary}});
        source.push({seq:source.length+1, ts_ms:child.updated_ms, kind:"turn_finished", payload:{turn_id:turnId,status:"done"}});
      }
      const folded = foldSession(projectId, {...session,session_id:id,cleared_seq:0}, source);
      for (const output of folded.outputs) {
        const at = source.find(event => String(event.seq) === output.version);
        const receipt = at?.payload.call_id || at?.payload.message_id || output.atMs;
        output.id = JSON.stringify([session.session_id, thread, receipt, output.kind, output.path]);
        output.version = String(receipt);
        output.sessionId = session.session_id;
        if (output.kind !== "image" && output.kind !== "page") output.url = "/api/agent-chat/sessions/" + encodeURIComponent(session.session_id) + "/subagents";
        // When an inline spawn already carried the same result, retain one physical object.
        if (!view.outputs.some(other => other.agentId === id && other.kind === output.kind &&
          other.path === output.path && other.atMs === output.atMs && other.body === output.body)) view.outputs.push(output);
      }
    }
    if (pending.size === count) break;
  }
  return view;
}
