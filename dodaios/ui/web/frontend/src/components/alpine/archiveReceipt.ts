import { fetchDiscoveredAgents } from "@/components/agentic/threads/subagents";
import { AgentChatApiError, fetchAgentChatSession, type AgentChatSession } from "@/lib/agentChatApi";
import { fetchIdeProjects } from "@/lib/agenticIdeApi";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { addDiscovered } from "./discovery";
import { foldSession, type AlpineOutput } from "./evidence";
import { isOpaqueDocument } from "./outputTitle";
import type { ReceiptRef } from "./plots";
import { alpineProjectId } from "./project";

export interface ReceiptRequest extends ReceiptRef {
  projectId: string;
  commissioned?: boolean;
}

export type ReceiptResult =
  | { status: "available"; output: AlpineOutput }
  | { status: "unavailable" | "offline" };

/** Re-open by identity using current access and source data. The recent session list is not an archive. */
export async function resolveReceipt(ref: ReceiptRequest, signal: AbortSignal): Promise<ReceiptResult> {
  try {
    const catalog = await fetchIdeProjects();
    const projects = catalog.projects.filter(project => !project.archived);
    if (!projects.some(project => project.id === ref.projectId) || signal.aborted) return { status: "unavailable" };
    const membership = () => useIdeThreadsStore.getState().projectOf;
    const belongs = (source: AgentChatSession) => source.session_id === ref.sessionId && (source.surface ?? "agent") === "agent" &&
      alpineProjectId(source, projects, membership()) === ref.projectId;
    const preview = (await fetchAgentChatSession(ref.sessionId, { tail: 1, signal })).session;
    if (!belongs(preview) || signal.aborted) return { status: "unavailable" };
    const { session, events } = await fetchAgentChatSession(ref.sessionId, { signal });
    if (!belongs(session) || session.created_ms !== preview.created_ms || session.vendor_session !== preview.vendor_session ||
      (session.cleared_seq ?? 0) !== (preview.cleared_seq ?? 0)) {
      return { status: "unavailable" };
    }
    const floor = session.cleared_seq ?? 0;
    const current = events.filter(event => event.seq > floor);
    const exact = (output: AlpineOutput) => output.id === ref.outputId && output.sessionId === ref.sessionId &&
      output.projectId === ref.projectId && (!ref.kind || output.kind === ref.kind) &&
      (!ref.commissioned || (output.kind !== "check" && !isOpaqueDocument(output)));
    let output = foldSession(ref.projectId, session, current).outputs.find(exact);
    if (!output && session.vendor_session && !signal.aborted) {
      // Discovered child IDs are rooted in this session's vendor tree. An unknown
      // clear timestamp cannot authorize records from before the clear.
      const clearedAt = floor ? events.find(event => event.seq === floor)?.ts_ms ?? Infinity : 0;
      const actors = await fetchDiscoveredAgents(ref.sessionId);
      output = addDiscovered(ref.projectId, session, current, actors, clearedAt).outputs.find(exact);
    }
    if (!output || signal.aborted) return { status: "unavailable" };
    // A clear, reassignment, deletion, or loss of access during a slow read wins.
    const [fresh, head] = await Promise.all([fetchIdeProjects(), fetchAgentChatSession(ref.sessionId, { tail: 1, signal })]);
    const latest = head.session;
    if (signal.aborted || latest.session_id !== session.session_id || latest.created_ms !== session.created_ms ||
      latest.vendor_session !== session.vendor_session || (latest.cleared_seq ?? 0) !== floor || (latest.surface ?? "agent") !== "agent" ||
      alpineProjectId(latest, fresh.projects.filter(project => !project.archived), membership()) !== ref.projectId) {
      return { status: "unavailable" };
    }
    return { status: "available", output };
  } catch (error) {
    const offline = error instanceof TypeError || (error instanceof AgentChatApiError && error.status >= 500);
    return { status: offline ? "offline" : "unavailable" };
  }
}
