import type { ActivityState, BackgroundTask, TerminalTask } from "./backgroundWork";
import { billedPerToken, isCredentialTool, isQuestionTool, type ToolBlock, type TurnBlock, type TurnItem } from "./reduce";
import { inputTokens, outputTokens } from "./toolView";
import { traceAction } from "./traceActivity";
import { firstString, inputRecord, isPlumbing, readableToolName } from "./traceEntries";

export interface LiveActivity {
  id: string;
  kind: "monitor" | "shell" | "task" | "agent" | "tool";
  text: string;
  status: "running" | "waiting" | "finished" | "failed" | "cancelled" | "unknown" | "paused" | "queued" | "timeout" | "disconnected";
  sinceMs: number;
  endedMs?: number;
  lastMs?: number;
  parent?: string;
  parentId?: string;
  waitingFor?: string;
  stderr?: string;
  truncated?: boolean;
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

export function activityInfo(turn: TurnItem) {
  const usage = turn.usage ?? turn.liveUsage;
  const input = inputTokens(usage);
  const output = outputTokens(usage);
  const total = usage?.total_tokens;
  const tokens = typeof total === "number" && Number.isFinite(total) && total >= 0 ? total
    : input && output !== null ? input.fresh + input.cached + output : undefined;
  return {
    provider: safe(turn.provider), model: safe(turn.context?.model || turn.model), effort: safe(turn.effort),
    tokens, costUsd: billedPerToken(turn) ? turn.costUsd ?? undefined : undefined,
    contextPercent: turn.context?.window ? 100 * turn.context.used / turn.context.window : undefined,
    cwd: safe(turn.cwd), permissionMode: safe(turn.permissionMode),
  };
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
    const meta = { parent, parentId: scope || undefined, provider: safe(turn.provider), model: safe(model), effort: parent ? undefined : safe(turn.effort) };
    const tools = new Map<string, ToolBlock>();
    for (const block of host.blocks) {
      if (block.kind === "tool" && !block.credential && !block.draft && !block.question &&
          !isCredentialTool(block.name) && !isQuestionTool(block.name) && !isPlumbing(block)) tools.set(block.callId, block);
    }
    const launched = new Set<string>();
    const linked = new Map<string, BackgroundTask | TerminalTask>();
    const pending = running ? "running" : offline && turn.status === "running" ? "disconnected" : "unknown";
    const tasks: (BackgroundTask | TerminalTask)[] = [...host.backgroundTasks ?? [], ...host.previousTasks ?? []];
    for (const task of tasks) {
      const callId = task.callId ?? task.agentId;
      const block = callId ? tools.get(callId) : undefined;
      const stopId = !scope && running && task.canStop && !("endedMs" in task) ? task.id : undefined;
      if (block?.subagent) {
        if (!linked.has(block.callId)) linked.set(block.callId, task);
        continue;
      }
      if (callId) launched.add(callId);
      const ended = "endedMs" in task ? task : undefined;
      rows.push({ ...meta, id: scope + "task:" + task.id, kind: task.kind, text: safe(task.text)!,
        sinceMs: task.sinceMs, status: ended?.status ?? (running ? task.status ?? pending : pending),
        waitingFor: safe(task.waitingFor),
        endedMs: ended?.endedMs, agentId: task.agentId, stopId,
        exitCode: ended?.exitCode,
        ...(block && (task.kind === "shell" || task.kind === "monitor") ? terminal(block) : {}),
        pid: task.pid ?? block?.pid,
        progress: ended ? undefined : task.progress ?? block?.progress,
        lastMs: task.lastMs ?? block?.outputMs,
        truncated: task.truncated || block?.truncated,
        get stderr() { return safe(task.stderr ?? block?.stderr); },
        get output() {
          return safe(task.output) ?? safe(ended && (block?.isError || block?.exitCode != null) ? block.output || block.liveOutput : block?.liveOutput);
        } });
    }
    for (const block of tools.values()) {
      if (launched.has(block.callId)) continue;
      const id = scope + "call:" + block.callId;
      const sub = block.subagent;
      if (sub) {
        const text = safe(sub.description || sub.agentType || block.name)!;
        const task = linked.get(block.callId);
        const ended = task && "endedMs" in task ? task : undefined;
        const live = running && sub.status === "running" && !ended;
        const waitingFor = live ? safe(task?.waitingFor || sub.waitingOn?.join(", ")) : undefined;
        const waiting = waitingFor || sub.blocks.some(b => b.kind === "tool" &&
          (b.approval?.decision === null || (b.question && !b.question.closed) || b.credential?.status === null));
        const status = ended && ended.status !== "unknown" ? ended.status
          : sub.status === "done" ? "finished" : sub.status === "stopped" ? "cancelled"
          : sub.status === "failed" ? "failed" : ended ? "unknown"
          : running ? task?.status ?? (waiting ? "waiting" : "running") : pending;
        rows.push({ ...meta, id, kind: "agent", text, status, model: safe(sub.model), effort: undefined,
          sinceMs: sub.startedMs, endedMs: ended?.endedMs ?? sub.finishedMs ?? undefined, tokens: sub.tokens ?? undefined,
          waitingFor, detail: safe(sub.activity || waitingFor), lastMs: task?.lastMs,
          progress: live ? task?.progress : undefined, truncated: task?.truncated,
          get output() { return safe(sub.summary || task?.output); },
          get stderr() { return safe(task?.stderr); },
          agentId: block.callId, stopId: live && !scope && task?.canStop ? task.id : undefined });
        visit(sub, id + "/", live, text, sub.model);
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
        status: ready ? block.activityStatus ?? (block.isError || (block.exitCode ?? 0) !== 0 ? "failed" : "finished")
          : running && block.approval?.decision === null ? "waiting" : running ? block.activityStatus ?? pending : pending,
        truncated: block.truncated || (block.output?.length ?? 0) > 16384,
        get stderr() { return safe(block.stderr); },
        exitCode: block.exitCode, get output() { return safe(block.output ?? block.liveOutput); } });
    }
  }
  visit(turn, "", active, undefined, turn.model);
  const names = new Set(rows.filter(row => ["running", "waiting", "queued", "paused"].includes(row.status)).map(row => row.text));
  if (active) for (const text of new Set(turn.waitingOn)) {
    if (!names.has(safe(text)!)) rows.push({ id: "wait:" + rows.length, kind: "task", status: "waiting", sinceMs: 0, text: safe(text)! });
  }
  return rows;
}
