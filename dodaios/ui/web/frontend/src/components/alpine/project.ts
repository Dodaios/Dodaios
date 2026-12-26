import { useCallback, useEffect, useRef, useState } from "react";

import { comparablePath, projectIdFor } from "@/components/agentic/threads/threadModel";
import { fetchDiscoveredAgents } from "@/components/agentic/threads/subagents";
import { AgentChatApiError, fetchAgentChatSession, fetchAgentChatSessions, type AgentChatEvent, type AgentChatSession } from "@/lib/agentChatApi";
import { fetchIdeProjects, type IdeProject } from "@/lib/agenticIdeApi";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { foldSession, mainAgent, type AlpineProject } from "./evidence";
import { addDiscovered } from "./discovery";

export * from "./evidence";

const evidenceKinds = new Set(["turn_started", "turn_finished", "subagent_started", "subagent_finished", "tool_call", "tool_result", "assistant_text"]);
type Snapshot = { stamp: string; projectId: string; seq: number; clearedMs: number; events: AgentChatEvent[]; fold: ReturnType<typeof foldSession> };
type Status = "loading" | "live" | "offline";

export function alpineProjectId(session: AgentChatSession, projects: IdeProject[], remembered: Record<string, string>) {
  // A folder string on a different computer is not a local project association.
  if (session.computer_id || session.cloud_repo) {
    return projects.find(project => project.id === remembered[session.session_id])?.id ?? null;
  }
  return projectIdFor(session, projects, remembered);
}

function snapshotStamp(session: AgentChatSession) {
  return JSON.stringify([session.created_ms, session.updated_ms, session.cleared_seq ?? 0, session.running,
    session.outcome, session.needs, session.pending_questions, session.pending_approvals, comparablePath(session.cwd)]);
}

async function readSession(projectId: string, session: AgentChatSession, previous: Snapshot | undefined, signal: AbortSignal): Promise<Snapshot> {
  const stamp = snapshotStamp(session);
  if (previous?.projectId !== projectId) previous = undefined;
  if (previous?.stamp === stamp && !session.running) return previous;
  let detail = await fetchAgentChatSession(session.session_id, { signal, tail: previous ? 100 : undefined });
  // A burst during a disconnect may exceed the tail. Rebuild from the durable log.
  if (previous && detail.events.length && detail.events[0].seq > previous.seq + 1) {
    detail = await fetchAgentChatSession(session.session_id, { signal });
    previous = undefined;
  }
  if (detail.session.session_id !== session.session_id || detail.session.created_ms !== session.created_ms ||
      comparablePath(detail.session.cwd) !== comparablePath(session.cwd) ||
      (detail.session.computer_id || "") !== (session.computer_id || "") || (detail.session.cloud_repo || "") !== (session.cloud_repo || "")) {
    throw new Error("alpine-session-changed");
  }
  const floor = detail.session.cleared_seq ?? 0;
  const merged = new Map((previous?.events ?? []).filter(e => e.seq > floor).map(e => [e.seq, e]));
  for (const event of detail.events) if (event.seq > floor && evidenceKinds.has(event.kind)) merged.set(event.seq, event);
  const events = [...merged.values()];
  const clearedMs = floor ? detail.events.find(event => event.seq === floor)?.ts_ms ?? previous?.clearedMs ?? Infinity : 0;
  const actors = detail.session.vendor_session && !signal.aborted ? await fetchDiscoveredAgents(session.session_id) : [];
  return { stamp, projectId, events, clearedMs, seq: detail.events.at(-1)?.seq ?? floor,
    fold: addDiscovered(projectId, { ...session, ...detail.session }, events, actors, clearedMs) };
}

// Keep references only. The original, permission-scoped transcript is always the authority.
function anchorFor(projectId: string, sessions: readonly AgentChatSession[]) {
  const key = "dodaios.alpine.evidence-session." + projectId;
  try {
    const saved = localStorage.getItem(key);
    if (saved && sessions.some(session => session.session_id === saved)) return saved;
    if (sessions[0]) localStorage.setItem(key, sessions[0].session_id);
  } catch {
    // Storage is optional; the recent window and explicit session picker remain available.
  }
  return sessions[0]?.session_id;
}

/** The catalog is light. Only placed or inspected projects subscribe to detailed evidence. */
export function useAlpineProjects(projectIds: readonly string[] = [], selectedSession = "") {
  const [projects, setProjects] = useState<AlpineProject[]>([]);
  const [status, setStatus] = useState<Status>("loading");
  const [generation, setGeneration] = useState(0);
  const refresh = useCallback(() => setGeneration(value => value + 1), []);
  const cache = useRef(new Map<string, Snapshot>());
  const selectedKey = projectIds ? JSON.stringify([...new Set(projectIds)].sort()) : null;
  useEffect(() => {
    const controller = new AbortController();
    const selected = new Set<string>(JSON.parse(selectedKey ?? "[]"));
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const [catalog, sessions] = await Promise.all([fetchIdeProjects(), fetchAgentChatSessions(1000, "agent")]);
        if (controller.signal.aborted) return;
        const membership = useIdeThreadsStore.getState().projectOf;
        const known = catalog.projects.filter(project => !project.archived);
        const rows = new Map(known.map(project => [project.id, {
          id: project.id, name: project.name, updatedMs: 0, agents: [], outputs: [], links: [],
        } as AlpineProject]));
        const current = new Map<string, {session: AgentChatSession; project: AlpineProject}>();
        for (const session of sessions) {
          const id = alpineProjectId(session, known, membership);
          const project = id ? rows.get(id) : undefined;
          if (!project) continue;
          current.set(session.session_id, { session, project });
          project.updatedMs = Math.max(project.updatedMs, session.updated_ms);
          project.agents.push(mainAgent(session));
        }
        // Replace the catalog immediately, so removed or reassigned projects leave the map.
        for (const [sid, previous] of cache.current) {
          const row = current.get(sid);
          if (!row || row.project.id !== previous.projectId || (selected && !selected.has(row.project.id))) cache.current.delete(sid);
        }
        const work = [...selected].flatMap(id => {
          const candidates = [...current.values()].filter(row => row.project.id === id)
            .sort((a,b) => b.session.updated_ms - a.session.updated_ms);
          const anchor = anchorFor(id, candidates.map(row => row.session));
          return candidates.filter(({ session }, index) => index < 4 || session.session_id === selectedSession || session.session_id === anchor);
        });
        const activeIds = new Set(work.map(row => row.session.session_id));
        for (const sid of cache.current.keys()) if (!activeIds.has(sid)) cache.current.delete(sid);
        let next = 0;
        let unavailable = false;
        function publish() {
          const view = new Map([...rows].map(([id, project]) => [id, {
            ...project, agents: [...project.agents], outputs: [...project.outputs], links: [...project.links],
          }]));
          for (const [sid, history] of cache.current) {
            const project = view.get(history.projectId);
            if (!project || current.get(sid)?.project.id !== project.id) continue;
            project.agents = project.agents.map(agent => agent.id === sid ? history.fold.agents[0] : agent);
            project.agents.push(...history.fold.agents.slice(1));
            project.outputs.push(...history.fold.outputs);
            project.links.push(...history.fold.links);
          }
          for (const project of view.values()) project.outputs.sort((a,b) => b.atMs - a.atMs || b.id.localeCompare(a.id));
          setProjects([...view.values()]);
        }
        async function readNext() {
          while (!controller.signal.aborted && next < work.length) {
            const { session, project } = work[next++];
            const sid = session.session_id;
            try {
              const snapshot = await readSession(project.id, session, cache.current.get(sid), controller.signal);
              if (!controller.signal.aborted && cache.current.get(sid) !== snapshot) {
                cache.current.set(sid, snapshot);
                publish();
              }
            } catch (error) {
              if (controller.signal.aborted) return;
              // A missing history must never turn into apparent activity.
              unavailable = true;
              if ((error instanceof AgentChatApiError && [401,403,404].includes(error.status)) ||
                  (error instanceof Error && error.message === "alpine-session-changed") || session.cleared_seq) cache.current.delete(sid);
            }
          }
        }
        publish();
        await Promise.all([readNext(), readNext(), readNext()]);
        if (controller.signal.aborted) return;
        publish();
        setStatus(unavailable ? "offline" : "live");
      } catch {
        // Keep the last complete view and explicitly mark its live connection unavailable.
        if (!controller.signal.aborted) setStatus("offline");
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, document.hidden ? 30000 : 6000);
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [selectedKey, selectedSession, generation]);
  return { projects, status, refresh };
}
