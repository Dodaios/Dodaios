import { describe, expect, it } from "vitest";
import type { DiscoveredAgent } from "@/components/agentic/threads/subagents";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";
import { addDiscovered } from "./discovery";
import { foldSession, stageForProject } from "./evidence";
import { commissioningOutput, physicalWorkpieces } from "./workpieceSelection";

const session: AgentChatSession = {
  session_id: "s", title: "Optics", provider: "local", model: "test", effort: "", cwd: "/projects/optics",
  permission_mode: "", vendor_session: "parent", created_ms: 1, updated_ms: 20, message_count: 2, preview: "",
  outcome: "done", running: false,
};
function event(seq: number, kind: string, payload: Record<string,unknown> = {}): AgentChatEvent {
  return { seq, kind, ts_ms: seq * 100, payload: {turn_id:"t", ...payload} };
}
const history = [
  event(1,"turn_started"),
  event(2,"subagent_started",{agent_id:"editor",thread_id:"child",agent_type:"Editor"}),
  event(3,"tool_call",{agent_id:"editor",name:"Write",call_id:"edit",input:{file_path:"lens.py",content:"radius = 3"}}),
  event(4,"tool_result",{agent_id:"editor",call_id:"edit",output:"ok"}),
  event(5,"tool_call",{name:"shell",call_id:"test-a",input:{command:"python -m pytest"}}),
  event(6,"tool_result",{call_id:"test-a",output:"1 failed",is_error:true}),
  event(7,"tool_call",{name:"shell",call_id:"test-b",input:{cmd:"npm run test"}}),
  event(8,"tool_result",{call_id:"test-b",output:"5 passed in 1.3s",is_error:false}),
  event(9,"subagent_finished",{agent_id:"editor",status:"done"}),
  event(10,"assistant_text",{text:"Completed optics review"}),
  event(11,"turn_finished",{status:"done"}),
];
describe("alpine evidence", () => {
  it("archives opaque receipts and materializes the subsequent recorded edit and check", () => {
    const receipt = "QUJDaGVsbG8".repeat(12);
    const messages = [
      event(1, "turn_started"),
      event(2, "tool_call", { name: "send_message", call_id: "send", input: { target: "review", message: receipt } }),
      event(3, "tool_result", { call_id: "send", output: "received" }),
    ];
    const project = (events: AgentChatEvent[]) => ({
      id: "p", name: "Optics", updatedMs: 900, ...foldSession("p", session, events),
    });
    const opaqueOnly = project([...messages, event(4, "turn_finished", { status: "done" })]);
    const original = opaqueOnly.outputs[0];
    expect(original.body).toBe(receipt);
    expect(physicalWorkpieces(opaqueOnly.outputs, original.id)).toEqual([]);
    expect(commissioningOutput(opaqueOnly)).toBeUndefined();
    expect(stageForProject(opaqueOnly)).toBe("planned");

    const checked = project([...messages,
      event(4, "tool_call", { name: "Write", call_id: "edit", input: { file_path: "lens.py", content: "radius = 3" } }),
      event(5, "tool_result", { call_id: "edit", output: "ok" }),
      event(6, "tool_call", { name: "exec", call_id: "check", input: { cmd: "pytest tests/test_lens.py" } }),
      event(7, "tool_result", { call_id: "check", output: "1 passed" }),
      event(8, "turn_finished", { status: "done" }),
    ]);
    expect(checked.outputs.map(o => o.kind)).toEqual(["document", "change", "check"]);
    expect(physicalWorkpieces(checked.outputs, original.id)).toEqual(checked.outputs.slice(1));
    expect(commissioningOutput(checked)?.id).toBe(checked.outputs[1].id);
    expect(stageForProject(checked)).toBe("complete");
  });
  it("reopens the original edit and both recorded checks after a subsequent turn, reordered reconnect and repeated delivery", () => {
    const original = foldSession("p",session,history);
    const replay = foldSession("p",session,[...history,...history].reverse().concat([
      event(12,"turn_started",{turn_id:"next"}),
      event(13,"assistant_text",{turn_id:"next",text:"A later unrelated answer"}),
      event(14,"turn_finished",{turn_id:"next",status:"done"}),
    ]));
    expect(replay.outputs.slice(0, original.outputs.length)).toEqual(original.outputs);
    expect(replay.agents).toHaveLength(2);
    expect(replay.links).toEqual([{id:replay.agents[1].id,from:"s",to:replay.agents[1].id}]);
    expect(replay.outputs[0]).toMatchObject({kind:"change",name:"lens.py",body:"+radius = 3",agentId:replay.agents[1].id,version:"4"});
    expect(replay.outputs.filter(o=>o.kind==="check").map(o=>o.passed)).toEqual([false,true]);
    expect(replay.outputs.filter(o=>o.kind==="document")).toHaveLength(2);
  });
  it("ignores attempted edits, tool results from another actor, pseudo-test prose and cleared history", () => {
    const events = [event(1,"turn_started"),event(2,"tool_call",{name:"Write",call_id:"x",input:{file_path:"a",content:"oops"}}),
      event(3,"tool_result",{call_id:"x",agent_id:"unrelated"}),event(4,"tool_result",{call_id:"x",is_error:true}),
      event(5,"tool_call",{name:"shell",call_id:"y",input:{cmd:"echo pytest"}}),event(6,"tool_result",{call_id:"y",output:"1 passed"})];
    expect(foldSession("p",session,events).outputs).toEqual([]);
    expect(foldSession("p",{...session,cleared_seq:11},history).outputs).toEqual([]);
  });
  it("recognizes only immutable local media receipts and preserves the exact archive version", () => {
    const digest = "f".repeat(24);
    const url = "/api/outputs/chat-media-"+digest+"/files/tasks/chat/artifacts/files/media.webp/download?disposition=inline";
    const view = foldSession("p",session,[event(1,"turn_started"),event(2,"assistant_text",{media_only:true,text:"![Lens]("+url+") ![Remote](https://example.test/x.webp)"})]);
    expect(view.outputs).toHaveLength(1);
    expect(view.outputs[0]).toMatchObject({name:"Lens",kind:"image",version:digest,url});
  });
  it("merges inline and discovered identities, traverses explicit nested parents and isolates unrelated project records", () => {
    const child: DiscoveredAgent = {thread_id:"child",parent_thread_id:"parent",nickname:"Optician",role:"Editor",path:"",started_ms:200,updated_ms:900,status:"done",summary:"Lens assembled",events:[]};
    const grandchild: DiscoveredAgent = {...child,thread_id:"grandchild",parent_thread_id:"child",nickname:"Inspector",summary:"",events:[
      event(0,"tool_call",{name:"send_message",call_id:"receipt",input:{target:"/root",message:"Calibration complete"}}),
      event(0,"tool_result",{call_id:"receipt",is_error:false,output:"delivered"}),
    ]};
    const outsider: DiscoveredAgent = {...child,thread_id:"other",parent_thread_id:"foreign"};
    const view = addDiscovered("p",session,history,[grandchild,child,outsider,child],0);
    expect(view.agents.map(a=>a.name)).toEqual(["Optics","Optician","Inspector"]);
    expect(view.links).toHaveLength(2);
    expect(view.links[1].from).toBe(view.agents[1].id);
    expect(view.outputs.find(o=>o.version==="receipt")).toMatchObject({body:"Calibration complete",agentId:view.agents[2].id});
    expect(addDiscovered("p",session,[],[child],999).agents).toHaveLength(1);
  });
});
