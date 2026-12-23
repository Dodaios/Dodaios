import type { ActivityState, BackgroundTask, TerminalTask } from "./backgroundWork";
import { isCredentialTool, isQuestionTool, type ToolBlock, type TurnBlock, type TurnItem } from "./reduce";
import { traceAction } from "./traceActivity";
import { firstString, inputRecord, isPlumbing, readableToolName } from "./traceEntries";

export interface LiveActivity {
  id: string;
  kind: "monitor" | "shell" | "task" | "agent" | "tool";
  text: string;
  status: "running" | "waiting" | "finished" | "failed" | "cancelled" | "unknown";
  sinceMs: number;
  endedMs?: number;
  lastMs?: number;
  parent?: string;
  agentId?: string;
  stopId?: string;
  pid?: number;
  progress?: number;
  tokens?: number;
  effort?: string;
  provider?: string;
  model?: string;
  command?: string;
  output?: string;
  cwd?: string;
  detail?: string;
  exitCode?: number;
}

/** Older transcripts may predate the server-side output filter. */
function safe(value?: string | null) {
  return value?.slice(-16384)
    .replace(/(?:bearer\s+|(?:password|token|secret|api[_-]?key)["']?\s*[:= ]\s*["']?)[^\s"']+|(?:sk-|ghp_|github_pat_)[\w-]{12,}/gi, "•••")
    .replace(/(https?:\/\/)[^/\s@]+@/gi, "$1•••@");
}

function terminal(block: ToolBlock) {
  const input = inputRecord(block);
  const command = firstString(input, ["command", "cmd", "CommandLine", "commandLine", "script"])
    || (typeof block.input === "string" ? block.input : "");
  return { command: safe(command), cwd: safe(block.cwd || firstString(input, ["cwd", "workdir", "working_directory"])),
    pid: block.pid, progress: block.progress, lastMs: block.outputMs };
}

export function liveActivities(turn: TurnItem, offline = false): LiveActivity[] {
  const rows: LiveActivity[] = [];
  const active = !offline && turn.status === "running";
  function visit(host: ActivityState & { blocks: TurnBlock[] }, scope: string, running: boolean, parent?: string, model?: string) {
    const meta = { parent, provider: safe(turn.provider), model: safe(model), effort: parent ? undefined : safe(turn.effort) };
    const tools = new Map<string, ToolBlock>();
    for (const block of host.blocks) {
      if (block.kind === "tool" && !block.credential && !block.draft && !block.question &&
          !isCredentialTool(block.name) && !isQuestionTool(block.name) && !isPlumbing(block)) tools.set(block.callId, block);
    }
    const launched = new Set<string>();
    const stoppable = new Map<string, string>();
    const pending = running ? "running" : "unknown";
    const tasks: (BackgroundTask | TerminalTask)[] = [...host.backgroundTasks ?? [], ...host.previousTasks ?? []];
    for (const task of tasks) {
      const callId = task.callId ?? task.agentId;
      const block = callId ? tools.get(callId) : undefined;
      const stopId = !scope && running && task.canStop && !("endedMs" in task) ? task.id : undefined;
      if (block?.subagent) {
        if (stopId) stoppable.set(block.callId, stopId);
        continue;
      }
      if (callId) launched.add(callId);
      const ended = "endedMs" in task ? task : undefined;
      rows.push({ ...meta, id: scope + "task:" + task.id, kind: task.kind, text: safe(task.text)!,
        sinceMs: task.sinceMs, status: ended?.status ?? pending,
        endedMs: ended?.endedMs, agentId: task.agentId, stopId,
        exitCode: ended?.exitCode,
        ...(block && (task.kind === "shell" || task.kind === "monitor") ? terminal(block) : {}),
        pid: task.pid ?? block?.pid,
        get output() {
          return safe(ended && (block?.isError || block?.exitCode != null) ? block.output || block.liveOutput : block?.liveOutput);
        } });
    }
    for (const block of tools.values()) {
      if (launched.has(block.callId)) continue;
      const id = scope + "call:" + block.callId;
      const sub = block.subagent;
      if (sub) {
        const text = safe(sub.description || sub.agentType || block.name)!;
        const waiting = Boolean(sub.waitingOn?.length) || sub.blocks.some(b => b.kind === "tool" && b.approval?.decision === null);
        const status = sub.status === "done" ? "finished" : sub.status === "stopped" ? "cancelled"
          : sub.status === "failed" ? "failed" : running && waiting ? "waiting" : pending;
        rows.push({ ...meta, id, kind: "agent", text, status, model: safe(sub.model), effort: undefined,
          sinceMs: sub.startedMs, endedMs: sub.finishedMs ?? undefined, tokens: sub.tokens ?? undefined,
          detail: safe(sub.waitingOn?.join(", ") || sub.activity), get output() { return safe(sub.summary); }, agentId: block.callId, stopId: stoppable.get(block.callId) });
        visit(sub, id + "/", running && sub.status === "running", text, sub.model);
        continue;
      }
      const shell = traceAction(block.name) === "command";
      const ready = block.output !== null;
      // The trace already contains ordinary completed calls. Keep the live panel for
      // active tools and the history of commands with execution details.
      if (!shell && (ready || !running)) continue;
      const info: Partial<LiveActivity> = shell ? terminal(block) : {};
      rows.push({ ...meta, ...info, id, kind: shell ? "shell" : "tool",
        text: safe(block.progressCaption || (shell && firstString(inputRecord(block), ["description"])) ||
          info.command || readableToolName(block.name))!,
        sinceMs: block.startedMs, endedMs: ready && block.durationMs != null ? block.startedMs + block.durationMs : undefined,
        status: ready ? block.isError || (block.exitCode ?? 0) !== 0 ? "failed" : "finished" : running && block.approval?.decision === null ? "waiting" : pending,
        exitCode: block.exitCode, get output() { return safe(block.output ?? block.liveOutput); } });
    }
  }
  visit(turn, "", active, undefined, turn.model);
  const names = new Set(rows.filter(row => row.status === "running" || row.status === "waiting").map(row => row.text));
  if (active) for (const text of new Set(turn.waitingOn)) {
    if (!names.has(safe(text)!)) rows.push({ id: "wait:" + rows.length, kind: "task", status: "waiting", sinceMs: 0, text: safe(text)! });
  }
  return rows;
}
