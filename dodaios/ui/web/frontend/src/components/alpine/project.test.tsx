import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";
import type { IdeProject } from "@/lib/agenticIdeApi";

const api = vi.hoisted(() => ({list:vi.fn(),detail:vi.fn(),projects:vi.fn(),discovery:vi.fn()}));
vi.mock("@/lib/agentChatApi", async original => ({...await original<typeof import("@/lib/agentChatApi")>(),fetchAgentChatSession:api.detail,fetchAgentChatSessions:api.list}));
vi.mock("@/lib/agenticIdeApi",()=>({fetchIdeProjects:api.projects}));
vi.mock("@/components/agentic/threads/subagents",()=>({fetchDiscoveredAgents:api.discovery}));
vi.mock("@/store/ideThreads",()=>({useIdeThreadsStore:{getState:()=>({projectOf:{}})}}));
import { alpineProjectId, useAlpineProjects } from "./project";

const projects = [
  {id:"local",name:"Optics",path:"/one/Optics",archived:false},
  {id:"second",name:"Optics",path:"/two/Optics",archived:false},
] as IdeProject[];
const sessions = Array.from({length:7},(_,i) => ({
  session_id:"s-"+i,title:"Lens "+i,cwd:"/one/Optics",created_ms:1,updated_ms:10-i,model:"test",provider:"local",
  running:false,outcome:"done",message_count:1,preview:"",vendor_session:null,permission_mode:"",effort:"",
} as AgentChatSession));
function history(s: AgentChatSession) {
  const events: AgentChatEvent[] = [
    {seq:1,ts_ms:1,kind:"turn_started",payload:{turn_id:"one"}},
    {seq:2,ts_ms:2,kind:"assistant_text",payload:{turn_id:"one",text:"Original "+s.title}},
    {seq:3,ts_ms:3,kind:"turn_finished",payload:{turn_id:"one",status:"done"}},
  ];
  return {session:s,events};
}
beforeEach(()=>{
  localStorage.clear();
  vi.clearAllMocks();
  api.projects.mockResolvedValue({projects});
  api.list.mockResolvedValue(sessions);
  api.detail.mockImplementation(async (id:string)=>history(sessions.find(s=>s.session_id===id)!));
});
describe("alpine project subscriptions",()=>{
  it("uses registered full-path identity and refuses to associate a remote folder with a matching local path",()=>{
    expect(alpineProjectId(sessions[0],projects,{})).toBe("local");
    expect(alpineProjectId({...sessions[0],cwd:"/two/Optics"},projects,{})).toBe("second");
    expect(alpineProjectId({...sessions[0],computer_id:"another"},projects,{})).toBeNull();
    expect(alpineProjectId({...sessions[0],cwd:"/one/optics"},projects,{})).toBeNull();
  });
  it("loads no transcripts for the catalog, bounds placed-project reads, and can open an older session intentionally",async()=>{
    const hook = renderHook(({active,session}:{active:string[];session:string})=>useAlpineProjects(active,session),{initialProps:{active:[] as string[],session:""}});
    await waitFor(()=>expect(hook.result.current.status).toBe("live"));
    expect(api.detail).not.toHaveBeenCalled();
    hook.rerender({active:["local"],session:""});
    await waitFor(()=>expect(hook.result.current.projects[0].outputs).toHaveLength(4));
    expect(api.detail).toHaveBeenCalledTimes(4);
    hook.rerender({active:["local"],session:"s-6"});
    await waitFor(()=>expect(hook.result.current.projects[0].outputs).toHaveLength(5));
    expect(hook.result.current.projects[1].outputs).toEqual([]);
  });
  it("keeps last verified evidence on network loss and removes it when a session disappears",async()=>{
    const hook = renderHook(()=>useAlpineProjects(["local"]));
    await waitFor(()=>expect(hook.result.current.projects[0].outputs).toHaveLength(4));
    api.list.mockResolvedValue(sessions.map(session=>({...session,updated_ms:session.updated_ms+1})));
    api.detail.mockRejectedValue(new TypeError("disconnected"));
    act(()=>hook.result.current.refresh());
    await waitFor(()=>expect(hook.result.current.status).toBe("offline"));
    expect(hook.result.current.projects[0].outputs).toHaveLength(4);
    api.list.mockResolvedValue([]);
    act(()=>hook.result.current.refresh());
    await waitFor(()=>expect(hook.result.current.projects[0].outputs).toHaveLength(0));
    expect(hook.result.current.status).toBe("live");
  });
});
