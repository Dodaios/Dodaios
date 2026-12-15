/**
 * Real-event activity model for the live Voice Call card (`CallWindow`).
 *
 * Strictly driven by authoritative backend events (ToolExecutor, Live session,
 * Brain turns, Task cancellation, SystemStateChanged):
 *   - NEVER infers execution from transcript text or assistant narration.
 *   - NEVER stores or exposes hidden reasoning (`ReasoningSummaryUpdated.text`,
 *     `ActionProposed.rationale`, or `AnnouncementRequested` preambles).
 *   - Defensively redacts secrets on the client in addition to server-side WS
 *     redaction (`dodaios/channels/ws_schema.py` + `dodaios/core/redact.py`).
 *
 * Pure module: no React, no zustand, no timers — fully unit-testable.
 */

import { describeToolStep } from "@/lib/toolStepLabel";
import type { VoiceState } from "@/store/events";

export type VoiceActivityPhase =
  | "connecting"
  | "listening"
  | "thinking"
  | "searching"
  | "running_command"
  | "working"
  | "speaking"
  | "paused"
  | "muted"
  | "error"
  | "ended";

export type VoiceActionKind = "command" | "search" | "tool";

export type VoiceActionStatus = "running" | "succeeded" | "failed" | "cancelled";

export type VoiceCommandImpact = "read" | "modify" | "destructive" | "unknown";

export interface VoiceCallAction {
  /** Stable identifier: prefers call_id, falls back to trace_id or sequence. */
  id: string;
  callId?: string;
  traceId?: string;
  /** Canonical or raw tool name (e.g. "run_shell", "search_web"). */
  toolName: string;
  /** Human-readable tool label (from toolStepLabel or humanised name). */
  label: string;
  /** Optional i18n key from toolStepLabel for localized verb labels. */
  labelKey?: string | null;
  /** Categorization for UI icons, live phase pill, and command highlights. */
  kind: VoiceActionKind;
  /** Real execution state — never inferred from speech. */
  status: VoiceActionStatus;
  /** Redacted shell command or script line when `kind === "command"`. */
  command?: string;
  /** Redacted working directory if provided on a command/script call. */
  cwd?: string;
  /** Redacted short target/query/path for searches and general tools. */
  target?: string;
  /** Server-classified shell impact level (read / modify / destructive). */
  impact?: VoiceCommandImpact;
  /** Redacted formatted summary of safe arguments for the detail drawer. */
  argsPreview?: string;
  /** Redacted result preview once completed. */
  resultPreview?: string;
  /** Redacted error or cancellation reason. */
  error?: string;
  startedTs: number;
  endedTs?: number;
  durationMs?: number;
}

export interface VoiceCallActivityState {
  /** True while a real brain/voice processing turn is active. */
  processing: boolean;
  /** Wall-clock ms when the current processing span began. */
  processingStartedTs: number | null;
  /** Real actions observed during the current voice call, oldest first. */
  actions: VoiceCallAction[];
  /** Most recent settled action outcome during this call. */
  lastOutcome: VoiceActionStatus | null;
}

export const MAX_CALL_ACTIONS = 32;

export const EMPTY_VOICE_CALL_ACTIVITY: VoiceCallActivityState = {
  processing: false,
  processingStartedTs: null,
  actions: [],
  lastOutcome: null,
};

const VALID_IMPACTS: ReadonlySet<string> = new Set([
  "read",
  "modify",
  "destructive",
  "unknown",
]);

const SENSITIVE_KEY_RE =
  /(?:^|[_-])(?:api[_-]?key|secret(?:[_-]?key)?|password|passwd|pwd|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|authorization|cookie|credential|private[_-]?key|client[_-]?secret|session[_-]?key)$/i;

const REDACT_PATTERNS: ReadonlyArray<[RegExp, string]> = [
  [/\bsk-(?:proj-|ant-|or-|live-)?[A-Za-z0-9_-]{20,}\b/g, "<redacted:openai_key>"],
  [
    /\b(?:AIza[0-9A-Za-z_-]{30,}|AQ\.[0-9A-Za-z_-]{30,}|xai-[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{30,})\b/g,
    "<redacted:provider_key>",
  ],
  [/(?<!\d)\d{6,12}:[A-Za-z0-9_-]{30,}\b/g, "<redacted:telegram_bot_token>"],
  [/\b(?:xox[abeoprs]|xapp)-[A-Za-z0-9-]{10,}/g, "<redacted:slack_token>"],
  [
    /([?&](?:api[_-]?key|key|token|access[_-]?token|auth|ticket)=)(?!<redacted:)[^&\s"']{8,}/gi,
    "$1<redacted:query_secret>",
  ],
  [/\b[Bb]earer\s+(?!<redacted:)[A-Za-z0-9._-]{16,}\b/g, "<redacted:bearer_token>"],
  [
    /^\s*authorization\s*[:=]\s*(?!<redacted:)\S{12,}\s*$/gim,
    "<redacted:authorization_header>",
  ],
  [
    /(\b(?:api[_-]?key|secret(?:[_-]?key)?|password|passwd|pwd|access[_-]?token|auth[_-]?token|client[_-]?secret)\b['"]?\s*[:=]\s*)(?!<redacted:)['"]?[^\s'"]{8,}/gi,
    "$1<redacted:labelled_secret>",
  ],
  [
    /(\b[A-Z0-9_]*(?:API[_-]?KEY|SECRET|PASSWORD|PASSWD|TOKEN|COOKIE|AUTH)\s*=\s*|--(?:api[_-]?key|access[_-]?token|auth[_-]?token|token|password|passwd|secret|auth(?:orization)?|cookie)(?:=|\s+))(?!<redacted:)(?:'[^'\r\n]+'|"[^"\r\n]+"|[^\s'"&;|]+)/gi,
    "$1<redacted:env_or_flag_secret>",
  ],
  [/\beyJ[A-Za-z0-9_-]{6,}\.eyJ[A-Za-z0-9_-]{3,}\.[A-Za-z0-9_-]{3,}\b/g, "<redacted:jwt>"],
  [
    /-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]+PRIVATE KEY-----|$)/g,
    "<redacted:pem_private_key>",
  ],
  [/\b[0-9a-fA-F]{64,}\b/g, "<redacted:long_hex_secret>"],
  [/\b[A-Za-z0-9+/]{64,}={0,2}\b/g, "<redacted:long_base64_secret>"],
];

const COMMAND_TOOLS: ReadonlySet<string> = new Set([
  "run_shell",
  "run_shell_command",
  "bash",
  "powershell",
  "pwsh",
  "shell",
  "sh",
  "zsh",
  "cmd",
  "exec_command",
  "exec",
  "run_command",
  "run_terminal_command",
  "terminal",
  "society_shell",
  "society_sandbox",
  "run_script",
  "execute_script",
  "run_skill",
  "app_command",
  "run_app_action",
  "verify_via_curl",
  "verify_localhost",
  "start_preview_server",
]);

const SEARCH_TOOLS: ReadonlySet<string> = new Set([
  "search_web",
  "web_search",
  "websearch",
  "search_backends",
  "google_search",
  "brave_search",
  "web_fetch",
  "fetch_url",
  "read_url",
  "open_url",
  "grep",
  "rg",
  "grep_search",
  "code_search",
  "search",
  "search_files",
  "search_workspace",
  "find_by_name",
  "glob",
  "list_files",
  "list_dir",
  "list_directory",
  "ls",
  "read_file",
  "view_file",
  "wiki_recall",
  "wiki_list",
  "wiki_page_read",
  "memory_search",
  "society_memory_recall",
  "awareness_recall",
  "contact_lookup",
  "discover_tools",
  "find_app_action",
]);

const SEARCH_NAME_RE = /(?:^|_)(?:search|find|lookup|query|recall|grep|fetch)(?:_|$)/;
const COMMAND_NAME_RE = /(?:^|_)(?:shell|script|command|exec|terminal|powershell|bash)(?:_|$)/;

const CANCELLATION_RE =
  /^(?:cancelled|canceled)\b|\b(?:user_cancelled|superseded|voice_session_closed|voice_vetoed|stop-hold|aborted|cancelled|canceled)\b/i;

const CU_PHASE_KEYS: Readonly<Record<string, string>> = {
  observe: "thinking.step_cu_observe",
  uia: "thinking.step_cu_uia",
  plan: "thinking.step_cu_plan",
  think: "thinking.step_cu_think",
  act: "thinking.step_cu_act",
  verify: "thinking.step_cu_verify",
  settle: "thinking.step_cu_settle",
};

let seq = 0;
function nextActionId(): string {
  seq += 1;
  return `va-${seq}`;
}

function str(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function num(v: unknown): number | undefined {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : undefined;
}

function asRecord(v: unknown): Record<string, unknown> | undefined {
  if (!v || typeof v !== "object" || Array.isArray(v)) return undefined;
  return v as Record<string, unknown>;
}

/** Mask credential-shaped substrings and cap length for safe UI rendering. */
export function redactActivityText(text: string, maxChars = 400): string {
  const raw = text.trim();
  if (!raw) return "";
  let out = raw;
  for (const [pattern, replacement] of REDACT_PATTERNS) {
    out = out.replace(pattern, replacement);
  }
  if (maxChars > 0 && out.length > maxChars) {
    return `${out.slice(0, maxChars - 1).trimEnd()}…`;
  }
  return out;
}

/** Recursively redact object/array arguments before formatting for UI details. */
export function redactActivityValue(value: unknown, depth = 0): unknown {
  if (depth > 4) return "…";
  if (value === null || value === undefined) return value;
  if (typeof value === "string") return redactActivityText(value, 320);
  if (typeof value === "number" || typeof value === "boolean") return value;
  if (Array.isArray(value)) {
    return value.slice(0, 12).map((item) => redactActivityValue(item, depth + 1));
  }
  if (typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, val] of Object.entries(value as Record<string, unknown>).slice(0, 16)) {
      if (SENSITIVE_KEY_RE.test(key) && val !== null && val !== undefined && val !== "") {
        out[key] = "<redacted:sensitive_field>";
      } else {
        out[key] = redactActivityValue(val, depth + 1);
      }
    }
    return out;
  }
  return String(value);
}

export function isCancellationReason(text: string | undefined): boolean {
  return Boolean(text && CANCELLATION_RE.test(text.trim()));
}

function normalizeToolName(rawName: string): string {
  let clean = rawName.trim();
  clean = clean
    .replace(/^(?:functions\.|tools\.)/i, "")
    .replace(/^jarvis_/i, "")
    .replace(/^mcp__[^_]+__/i, "")
    .replace(/^mcp__/i, "");
  const slash = clean.lastIndexOf("/");
  if (slash >= 0) clean = clean.slice(slash + 1);
  return clean
    .replace(/_[0-9a-f]{8,}$/i, "")
    .toLowerCase()
    .replace(/[-\s.]+/g, "_");
}

function unwrapCallTool(
  rawName: string,
  args: Record<string, unknown> | undefined,
): { toolName: string; args: Record<string, unknown> | undefined } {
  const norm = normalizeToolName(rawName);
  if (norm === "call_tool" && args) {
    const innerName = str(args.name).trim();
    if (innerName) {
      let innerArgs: Record<string, unknown> | undefined;
      const rawJson = args.arguments_json;
      if (typeof rawJson === "string" && rawJson.trim().startsWith("{")) {
        try {
          const parsed: unknown = JSON.parse(rawJson);
          innerArgs = asRecord(parsed);
        } catch {
          innerArgs = undefined;
        }
      } else {
        innerArgs = asRecord(args.arguments);
      }
      return { toolName: innerName, args: innerArgs ?? args };
    }
  }
  return { toolName: rawName.trim(), args };
}

function firstStringArg(args: Record<string, unknown> | undefined, keys: readonly string[]): string {
  if (!args) return "";
  for (const key of keys) {
    const value = args[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

export function classifyVoiceActionKind(
  toolName: string,
  args?: Record<string, unknown>,
): VoiceActionKind {
  const norm = normalizeToolName(toolName);
  if (COMMAND_TOOLS.has(norm)) return "command";
  if (norm === "workspace_orchestrate") {
    const action = firstStringArg(args, ["action"]).toLowerCase();
    if (/^(?:find|observe|list|status|inspect)$/.test(action)) return "search";
    return "tool";
  }
  if (norm === "task_status") {
    return firstStringArg(args, ["cancel"]) ? "tool" : "search";
  }
  if (SEARCH_TOOLS.has(norm)) return "search";
  if (COMMAND_NAME_RE.test(norm)) return "command";
  if (SEARCH_NAME_RE.test(norm)) return "search";
  if (firstStringArg(args, ["command", "cmd", "script", "CommandLine", "commandLine"])) {
    return "command";
  }
  return "tool";
}

function extractCommand(
  kind: VoiceActionKind,
  toolName: string,
  args: Record<string, unknown> | undefined,
): string | undefined {
  if (kind !== "command") return undefined;
  const direct = firstStringArg(args, [
    "command",
    "cmd",
    "script",
    "CommandLine",
    "commandLine",
    "skill",
    "skill_name",
    "name",
    "url",
  ]);
  if (direct) return redactActivityText(direct, 320);
  return toolName ? redactActivityText(toolName, 120) : undefined;
}

function extractCwd(args: Record<string, unknown> | undefined): string | undefined {
  const raw = firstStringArg(args, ["cwd", "workdir", "working_dir", "directory", "path"]);
  return raw ? redactActivityText(raw, 160) : undefined;
}

function formatArgsPreview(
  args: Record<string, unknown> | undefined,
  command?: string,
): string | undefined {
  if (!args || Object.keys(args).length === 0) return undefined;
  const redacted = redactActivityValue(args) as Record<string, unknown>;
  // Avoid duplicating the exact single `command` string already shown in the terminal block.
  const entries = Object.entries(redacted).filter(([key, val]) => {
    if (val === undefined || val === null || val === "") return false;
    if (command && (key === "command" || key === "cmd" || key === "script")) return false;
    return true;
  });
  if (entries.length === 0) return undefined;
  const formatted = entries
    .map(([key, val]) => {
      const rendered = typeof val === "string" ? val : JSON.stringify(val);
      return `${key}: ${rendered}`;
    })
    .join(" · ");
  return redactActivityText(formatted, 320) || undefined;
}

function extractImpact(payload: Record<string, unknown>): VoiceCommandImpact | undefined {
  const impact = asRecord(payload.impact);
  const raw = str(impact?.level);
  if (raw && VALID_IMPACTS.has(raw)) return raw as VoiceCommandImpact;
  return undefined;
}

function pushAction(
  actions: VoiceCallAction[],
  action: VoiceCallAction,
): VoiceCallAction[] {
  const next = [...actions, action];
  if (next.length > MAX_CALL_ACTIONS) {
    const settledIdx = next.findIndex((item) => item.status !== "running");
    next.splice(settledIdx === -1 ? 0 : settledIdx, 1);
  }
  return next;
}

function findRunningActionIndex(
  actions: readonly VoiceCallAction[],
  opts: { callId?: string; traceId?: string; toolName?: string; kind?: VoiceActionKind },
): number {
  if (opts.callId) {
    for (let i = actions.length - 1; i >= 0; i--) {
      if (actions[i].status === "running" && actions[i].callId === opts.callId) return i;
    }
  }
  if (opts.traceId) {
    for (let i = actions.length - 1; i >= 0; i--) {
      if (actions[i].status === "running" && actions[i].traceId === opts.traceId) return i;
    }
  }
  if (opts.toolName) {
    for (let i = actions.length - 1; i >= 0; i--) {
      if (actions[i].status === "running" && actions[i].toolName === opts.toolName) return i;
    }
  }
  if (opts.kind) {
    for (let i = actions.length - 1; i >= 0; i--) {
      if (actions[i].status === "running" && actions[i].kind === opts.kind) return i;
    }
  }
  for (let i = actions.length - 1; i >= 0; i--) {
    if (actions[i].status === "running") return i;
  }
  return -1;
}

function settleRunningActions(
  actions: VoiceCallAction[],
  status: Exclude<VoiceActionStatus, "running">,
  tsMs: number,
  reason?: string,
): VoiceCallAction[] {
  let changed = false;
  const next = actions.map((item) => {
    if (item.status !== "running") return item;
    changed = true;
    return {
      ...item,
      status,
      endedTs: tsMs,
      durationMs: Math.max(0, tsMs - item.startedTs),
      ...(reason && !item.error ? { error: redactActivityText(reason, 240) } : {}),
    };
  });
  return changed ? next : actions;
}

/**
 * Pure reducer for real backend WebSocket events during a voice call.
 * Returns the exact same state reference when the event is irrelevant.
 */
export function reduceVoiceCallActivity(
  state: VoiceCallActivityState,
  eventName: string,
  payload: unknown,
  tsMs: number,
  traceId = "",
): VoiceCallActivityState {
  const p = asRecord(payload) ?? {};
  const callId = str(p.call_id).trim() || undefined;
  const normalizedTrace = traceId.trim() || undefined;

  switch (eventName) {
    case "VoiceSessionStarted":
      return EMPTY_VOICE_CALL_ACTIVITY;

    case "VoiceSessionEnded": {
      const reason = str(p.hangup_reason);
      if (reason === "realtime_fallback" || reason === "desktop_fallback") {
        return state;
      }
      const actions = settleRunningActions(state.actions, "cancelled", tsMs);
      return {
        processing: false,
        processingStartedTs: null,
        actions,
        lastOutcome: actions !== state.actions ? "cancelled" : state.lastOutcome,
      };
    }

    case "SystemStateChanged": {
      const next = str(p.new_state).toLowerCase();
      if (next === "thinking") {
        if (state.processing) return state;
        return { ...state, processing: true, processingStartedTs: tsMs };
      }
      if (next === "speaking") {
        if (!state.processing) return state;
        return { ...state, processing: false, processingStartedTs: null };
      }
      if (next === "idle") {
        const settled = settleRunningActions(state.actions, "cancelled", tsMs);
        if (!state.processing && settled === state.actions) return state;
        return {
          ...state,
          processing: false,
          processingStartedTs: null,
          actions: settled,
          lastOutcome: settled !== state.actions ? "cancelled" : state.lastOutcome,
        };
      }
      if (next === "listening") {
        // Keep active running actions alive (continuous voice can listen while
        // tools still execute), only clear passive brain-processing flag if no
        // action is running.
        if (!state.processing) return state;
        return { ...state, processing: false, processingStartedTs: null };
      }
      return state;
    }

    case "VoiceTurnStarted":
    case "BrainTurnStarted":
      if (state.processing) return state;
      return { ...state, processing: true, processingStartedTs: tsMs };

    case "VoiceTurnCompleted":
    case "BrainTurnCompleted":
      if (!state.processing) return state;
      return { ...state, processing: false, processingStartedTs: null };

    case "ReasoningSummaryUpdated":
      // Phase signal only — NEVER store or expose hidden reasoning text.
      if (p.done === true) return state;
      if (state.processing) return state;
      return { ...state, processing: true, processingStartedTs: tsMs };

    case "ToolCallStarted":
    case "ActionProposed": {
      const rawName = str(p.tool_name).trim();
      if (!rawName) return state;
      const rawArgs = asRecord(p.args);
      const unwrapped = unwrapCallTool(rawName, rawArgs);
      const toolName = unwrapped.toolName;
      const args = unwrapped.args;

      // Deduplicate identical in-flight calls (e.g. if both ToolCallStarted and ActionProposed fire).
      const duplicate = state.actions.some(
        (item) =>
          item.status === "running" &&
          ((callId && item.callId === callId) ||
            (!callId && normalizedTrace && item.traceId === normalizedTrace && item.toolName === toolName)),
      );
      if (duplicate) return state;

      const kind = classifyVoiceActionKind(toolName, args);
      const view = describeToolStep(toolName, args);
      const command = extractCommand(kind, toolName, args);
      const cwd = kind === "command" ? extractCwd(args) : undefined;
      const target =
        kind === "command"
          ? undefined
          : redactActivityText(view.detail || firstStringArg(args, ["query", "q", "pattern", "path", "url", "target"]), 180) ||
            undefined;
      const impact = kind === "command" ? extractImpact(p) : undefined;
      const argsPreview =
        formatArgsPreview(args, command) ||
        (str(p.args_preview).trim() ? redactActivityText(str(p.args_preview), 320) : undefined);

      const action: VoiceCallAction = {
        id: callId || normalizedTrace || nextActionId(),
        ...(callId ? { callId } : {}),
        ...(normalizedTrace ? { traceId: normalizedTrace } : {}),
        toolName,
        label: view.label,
        labelKey: view.labelKey,
        kind,
        status: "running",
        ...(command ? { command } : {}),
        ...(cwd ? { cwd } : {}),
        ...(target ? { target } : {}),
        ...(impact ? { impact } : {}),
        ...(argsPreview ? { argsPreview } : {}),
        startedTs: tsMs,
      };
      return {
        ...state,
        actions: pushAction(state.actions, action),
      };
    }

    case "ToolCallCompleted":
    case "ActionExecuted": {
      const rawName = str(p.tool_name).trim();
      const errorRaw = str(p.error).trim();
      const outputRaw = str(p.output_preview).trim();
      const durationMs = num(p.duration_ms);
      const failed = p.success === false;
      const status: Exclude<VoiceActionStatus, "running"> = failed
        ? isCancellationReason(errorRaw)
          ? "cancelled"
          : "failed"
        : "succeeded";
      const error = errorRaw ? redactActivityText(errorRaw, 280) : undefined;
      const resultPreview = outputRaw ? redactActivityText(outputRaw, 280) : undefined;

      const idx = findRunningActionIndex(state.actions, {
        callId,
        traceId: normalizedTrace,
        toolName: rawName || undefined,
      });

      if (idx >= 0) {
        const current = state.actions[idx];
        const nextActions = [...state.actions];
        nextActions[idx] = {
          ...current,
          status,
          endedTs: tsMs,
          durationMs: durationMs ?? Math.max(0, tsMs - current.startedTs),
          ...(resultPreview ? { resultPreview } : {}),
          ...(error ? { error } : {}),
        };
        return {
          ...state,
          actions: nextActions,
          lastOutcome: status,
        };
      }

      if (!rawName) return state;
      const kind = classifyVoiceActionKind(rawName);
      const view = describeToolStep(rawName);
      const settledAction: VoiceCallAction = {
        id: callId || normalizedTrace || nextActionId(),
        ...(callId ? { callId } : {}),
        ...(normalizedTrace ? { traceId: normalizedTrace } : {}),
        toolName: rawName,
        label: view.label,
        labelKey: view.labelKey,
        kind,
        status,
        ...(resultPreview ? { resultPreview } : {}),
        ...(error ? { error } : {}),
        startedTs: tsMs,
        endedTs: tsMs,
        durationMs: durationMs ?? 0,
      };
      return {
        ...state,
        actions: pushAction(state.actions, settledAction),
        lastOutcome: status,
      };
    }

    case "ActionDenied": {
      const rawName = str(p.tool_name).trim();
      const reasonRaw = str(p.reason).trim();
      const status: Exclude<VoiceActionStatus, "running"> = isCancellationReason(reasonRaw)
        ? "cancelled"
        : "failed";
      const error = reasonRaw ? redactActivityText(reasonRaw, 280) : undefined;

      const idx = findRunningActionIndex(state.actions, {
        callId,
        traceId: normalizedTrace,
        toolName: rawName || undefined,
      });

      if (idx >= 0) {
        const current = state.actions[idx];
        const nextActions = [...state.actions];
        nextActions[idx] = {
          ...current,
          status,
          endedTs: tsMs,
          durationMs: Math.max(0, tsMs - current.startedTs),
          ...(error ? { error } : {}),
        };
        return {
          ...state,
          actions: nextActions,
          lastOutcome: status,
        };
      }

      if (!rawName) return state;
      const kind = classifyVoiceActionKind(rawName);
      const view = describeToolStep(rawName);
      const deniedAction: VoiceCallAction = {
        id: callId || normalizedTrace || nextActionId(),
        ...(callId ? { callId } : {}),
        ...(normalizedTrace ? { traceId: normalizedTrace } : {}),
        toolName: rawName,
        label: view.label,
        labelKey: view.labelKey,
        kind,
        status,
        ...(error ? { error } : {}),
        startedTs: tsMs,
        endedTs: tsMs,
        durationMs: 0,
      };
      return {
        ...state,
        actions: pushAction(state.actions, deniedAction),
        lastOutcome: status,
      };
    }

    case "ObservationCaptured":
    case "ActionPlanned":
    case "CUStepProfiled": {
      const detail =
        eventName === "ObservationCaptured"
          ? redactActivityText(str(p.window_title), 120)
          : eventName === "ActionPlanned"
            ? redactActivityText(
                [str(p.action_kind), str(p.target_hint)].filter(Boolean).join(" · "),
                120,
              )
            : str(p.phase);
      const labelKey =
        eventName === "ObservationCaptured"
          ? "thinking.step_cu_observe"
          : eventName === "ActionPlanned"
            ? "thinking.step_cu_plan"
            : CU_PHASE_KEYS[str(p.phase)] ?? "thinking.step_cu_act";
      const idx = findRunningActionIndex(state.actions, { toolName: "computer_use" });
      if (idx >= 0) {
        const nextActions = [...state.actions];
        nextActions[idx] = {
          ...nextActions[idx],
          labelKey,
          ...(detail ? { target: detail } : {}),
        };
        return { ...state, actions: nextActions };
      }
      return {
        ...state,
        actions: pushAction(state.actions, {
          id: normalizedTrace || nextActionId(),
          ...(normalizedTrace ? { traceId: normalizedTrace } : {}),
          toolName: "computer_use",
          label: "Computer use",
          labelKey,
          kind: "tool",
          status: "running",
          ...(detail ? { target: detail } : {}),
          startedTs: tsMs,
        }),
      };
    }

    case "JarvisAgentTaskStarted": {
      const taskId = str(p.task_id).trim() || undefined;
      const target = redactActivityText(str(p.utterance), 160) || undefined;
      return {
        ...state,
        actions: pushAction(state.actions, {
          id: taskId || normalizedTrace || nextActionId(),
          ...(taskId ? { callId: taskId } : {}),
          ...(normalizedTrace ? { traceId: normalizedTrace } : {}),
          toolName: "spawn_worker",
          label: "Background worker",
          labelKey: "thinking.step_worker",
          kind: "tool",
          status: "running",
          ...(target ? { target } : {}),
          startedTs: tsMs,
        }),
      };
    }

    case "JarvisAgentTaskCompleted": {
      const taskId = str(p.task_id).trim() || undefined;
      const errorRaw = str(p.error).trim();
      const failed = p.success === false;
      const status: Exclude<VoiceActionStatus, "running"> = failed
        ? isCancellationReason(errorRaw)
          ? "cancelled"
          : "failed"
        : "succeeded";
      const durationSec = num(p.duration_s);
      const durationMs = durationSec !== undefined ? Math.round(durationSec * 1000) : undefined;
      const idx = findRunningActionIndex(state.actions, {
        callId: taskId,
        traceId: normalizedTrace,
        toolName: "spawn_worker",
      });
      if (idx < 0) return state;
      const current = state.actions[idx];
      const nextActions = [...state.actions];
      nextActions[idx] = {
        ...current,
        status,
        endedTs: tsMs,
        durationMs: durationMs ?? Math.max(0, tsMs - current.startedTs),
        ...(errorRaw ? { error: redactActivityText(errorRaw, 280) } : {}),
      };
      return {
        ...state,
        actions: nextActions,
        lastOutcome: status,
      };
    }

    case "TaskCancelled": {
      const taskId = str(p.task_id).trim() || undefined;
      const reason = redactActivityText(str(p.reason) || "cancelled", 240);
      const idx = findRunningActionIndex(state.actions, {
        callId: taskId,
        traceId: normalizedTrace,
      });
      if (idx >= 0) {
        const current = state.actions[idx];
        const nextActions = [...state.actions];
        nextActions[idx] = {
          ...current,
          status: "cancelled",
          endedTs: tsMs,
          durationMs: Math.max(0, tsMs - current.startedTs),
          error: reason,
        };
        return {
          ...state,
          actions: nextActions,
          lastOutcome: "cancelled",
        };
      }
      if (!taskId) return state;
      return {
        ...state,
        actions: pushAction(state.actions, {
          id: taskId,
          callId: taskId,
          toolName: str(p.tool_name).trim() || "task",
          label: "Task",
          kind: "tool",
          status: "cancelled",
          error: reason,
          startedTs: tsMs,
          endedTs: tsMs,
          durationMs: 0,
        }),
        lastOutcome: "cancelled",
      };
    }

    // Transcript / narration / announcement events NEVER imply execution.
    default:
      return state;
  }
}

export interface DerivedVoiceActivity {
  phase: VoiceActivityPhase;
  /** Currently running actions, newest last. */
  running: VoiceCallAction[];
  /** Primary active action to highlight in the compact status strip. */
  activeAction: VoiceCallAction | null;
  /** Most recent settled action (succeeded, failed, or cancelled). */
  latestSettled: VoiceCallAction | null;
  /** Counts across all actions observed during this call. */
  counts: {
    total: number;
    running: number;
    commands: number;
    searches: number;
    succeeded: number;
    failed: number;
    cancelled: number;
  };
}

/**
 * Derive the honest live activity phase from real voice state + real events.
 * Running commands/searches/tools stay visible even when continuous voice is
 * concurrently listening or speaking.
 */
export function deriveVoiceCallActivity({
  voiceState,
  activity,
  live,
  pending,
  ended,
  muted,
}: {
  voiceState: VoiceState;
  activity: VoiceCallActivityState;
  live: boolean;
  pending: boolean;
  ended: boolean;
  muted: boolean;
}): DerivedVoiceActivity {
  const running: VoiceCallAction[] = [];
  let commands = 0;
  let searches = 0;
  let succeeded = 0;
  let failed = 0;
  let cancelled = 0;
  let latestSettled: VoiceCallAction | null = null;

  for (const action of activity.actions) {
    if (action.kind === "command") commands += 1;
    if (action.kind === "search") searches += 1;
    if (action.status === "running") {
      running.push(action);
    } else {
      latestSettled = action;
      if (action.status === "succeeded") succeeded += 1;
      else if (action.status === "failed") failed += 1;
      else if (action.status === "cancelled") cancelled += 1;
    }
  }

  // Prefer the newest running command, then search, then general tool.
  const activeCommand = [...running].reverse().find((a) => a.kind === "command") ?? null;
  const activeSearch = [...running].reverse().find((a) => a.kind === "search") ?? null;
  const activeAction = activeCommand ?? activeSearch ?? running[running.length - 1] ?? null;

  let phase: VoiceActivityPhase;
  if (ended) {
    phase = "ended";
  } else if (voiceState === "connecting" || (!live && pending)) {
    phase = "connecting";
  } else if (voiceState === "error") {
    phase = "error";
  } else if (activeCommand) {
    phase = "running_command";
  } else if (activeSearch) {
    phase = "searching";
  } else if (activeAction) {
    phase = "working";
  } else if (voiceState === "speaking") {
    phase = "speaking";
  } else if (voiceState === "thinking" || activity.processing) {
    phase = "thinking";
  } else if (muted && live) {
    phase = "muted";
  } else if (voiceState === "paused") {
    phase = "paused";
  } else {
    phase = "listening";
  }

  return {
    phase,
    running,
    activeAction,
    latestSettled,
    counts: {
      total: activity.actions.length,
      running: running.length,
      commands,
      searches,
      succeeded,
      failed,
      cancelled,
    },
  };
}

export function formatActionDuration(ms: number | undefined): string {
  if (ms === undefined || !Number.isFinite(ms)) return "";
  if (ms < 1000) return `${Math.max(0, Math.round(ms))}ms`;
  const secs = ms / 1000;
  if (secs < 10) return `${secs.toFixed(1)}s`;
  const rounded = Math.round(secs);
  if (rounded < 60) return `${rounded}s`;
  const mins = Math.floor(rounded / 60);
  const rem = rounded % 60;
  return `${mins}m ${String(rem).padStart(2, "0")}s`;
}
