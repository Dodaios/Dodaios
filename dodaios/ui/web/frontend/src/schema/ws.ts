// Zero-dependency runtime validators for the WebSocket wire protocol.
// Replacing zod here removes ~134 KB minified (254 KB pre-minification, 18 modules)
// from the startup entry chunk and avoids per-frame Zod allocation overhead on
// 30 Hz `audio.level` frames while preserving the exact `.parse()` / `.safeParse()`
// API and strict key-stripping semantics.

export type SafeParseResult<T> =
  | { success: true; data: T }
  | { success: false; error: Error };

export interface SchemaValidator<T> {
  parse(value: unknown): T;
  safeParse(value: unknown): SafeParseResult<T>;
}

function makeValidator<T>(validate: (value: unknown) => T | null): SchemaValidator<T> {
  return {
    parse(value: unknown): T {
      const data = validate(value);
      if (data === null) {
        throw new Error("WebSocket frame failed schema validation");
      }
      return data;
    },
    safeParse(value: unknown): SafeParseResult<T> {
      const data = validate(value);
      if (data === null) {
        return { success: false, error: new Error("WebSocket frame failed schema validation") };
      }
      return { success: true, data };
    },
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** Envelope emitted by server over /ws for every bus-event.
 *
 * Field-names match `dodaios.ui.web.schema.WSEventEnvelope` (pydantic, server-side).
 * Keep the two in sync — otherwise the parser silently drops events.
 */
export interface WSEventEnvelopeT {
  type: "event";
  event_name: string;
  source_layer: string;
  timestamp_ns: number;
  trace_id: string;
  payload: Record<string, unknown>;
}

export const WSEventEnvelope: SchemaValidator<WSEventEnvelopeT> = makeValidator((value) => {
  if (!isRecord(value) || value.type !== "event") return null;
  if (typeof value.event_name !== "string") return null;
  const sourceLayer = value.source_layer === undefined ? "" : value.source_layer;
  if (typeof sourceLayer !== "string") return null;
  if (!isFiniteNumber(value.timestamp_ns)) return null;
  if (typeof value.trace_id !== "string") return null;
  const payload = value.payload === undefined ? {} : value.payload;
  if (!isRecord(payload)) return null;
  return {
    type: "event",
    event_name: value.event_name,
    source_layer: sourceLayer,
    timestamp_ns: value.timestamp_ns,
    trace_id: value.trace_id,
    payload,
  };
});

/** Welcome frame — sent once after WS handshake completes. */
export interface WSWelcomeT {
  type: "welcome";
  session_id: string;
  version?: string;
}

export const WSWelcome: SchemaValidator<WSWelcomeT> = makeValidator((value) => {
  if (!isRecord(value) || value.type !== "welcome") return null;
  if (typeof value.session_id !== "string") return null;
  if (value.version !== undefined && typeof value.version !== "string") return null;
  const out: WSWelcomeT = { type: "welcome", session_id: value.session_id };
  if (value.version !== undefined) out.version = value.version;
  return out;
});

/** Ephemeral normalized native voice levels for canvas animation — the
 *  microphone and the assistant's own output. `output` is optional so a page
 *  talking to an older backend still parses the frame; absent means "this
 *  server cannot tell us", which is NOT the same as a measured zero. */
export interface WSAudioLevelT {
  type: "audio.level";
  input: number;
  output?: number;
}

export const WSAudioLevel: SchemaValidator<WSAudioLevelT> = makeValidator((value) => {
  if (!isRecord(value) || value.type !== "audio.level") return null;
  if (!isFiniteNumber(value.input) || value.input < 0 || value.input > 1) return null;
  if (value.output !== undefined) {
    if (!isFiniteNumber(value.output) || value.output < 0 || value.output > 1) return null;
    return { type: "audio.level", input: value.input, output: value.output };
  }
  return { type: "audio.level", input: value.input };
});

const MESSAGE_KINDS = new Set(["text", "voice", "system", "action"] as const);
export type WSMessageKind = "text" | "voice" | "system" | "action";

/** Free-form user text / voice message heading inward. */
export interface WSMessageInT {
  type: "message";
  kind: WSMessageKind;
  content: string;
  metadata?: Record<string, unknown>;
}

export const WSMessageIn: SchemaValidator<WSMessageInT> = makeValidator((value) => {
  if (!isRecord(value) || value.type !== "message") return null;
  if (typeof value.kind !== "string" || !MESSAGE_KINDS.has(value.kind as WSMessageKind)) return null;
  if (typeof value.content !== "string") return null;
  if (value.metadata !== undefined && !isRecord(value.metadata)) return null;
  const out: WSMessageInT = {
    type: "message",
    kind: value.kind as WSMessageKind,
    content: value.content,
  };
  if (value.metadata !== undefined) out.metadata = value.metadata;
  return out;
});

const COMMAND_ACTIONS = new Set([
  "ping",
  "provider_switch",
  "test_event",
  "set_state",
  "terminal.spawn",
  "terminal.input",
  "terminal.resize",
  "terminal.close",
  // Chat mic-dictation: payload {mode:"start"|"stop"} — transcribe-only.
  "stt_dictate",
  // What this window did with a dictation routed into the app:
  // payload {id, result}.
  "dictation_delivery",
  // Drag-drop a mission card onto the Jarvis dock — pulls the sub-agent
  // task into the live conversation context.
  "mission.inject",
] as const);

export type WSCommandAction =
  | "ping"
  | "provider_switch"
  | "test_event"
  | "set_state"
  | "terminal.spawn"
  | "terminal.input"
  | "terminal.resize"
  | "terminal.close"
  | "stt_dictate"
  | "dictation_delivery"
  | "mission.inject";

/** Structured commands (switch provider, pause, terminal control, etc.). */
export interface WSCommandT {
  type: "command";
  action: WSCommandAction;
  payload: Record<string, unknown>;
}

export const WSCommand: SchemaValidator<WSCommandT> = makeValidator((value) => {
  if (!isRecord(value) || value.type !== "command") return null;
  if (typeof value.action !== "string" || !COMMAND_ACTIONS.has(value.action as WSCommandAction)) {
    return null;
  }
  const payload = value.payload === undefined ? {} : value.payload;
  if (!isRecord(payload)) return null;
  return {
    type: "command",
    action: value.action as WSCommandAction,
    payload,
  };
});

/** Direct response to a terminal.spawn — carries the assigned terminal_id. */
export interface WSTerminalSpawnedT {
  type: "terminal.spawned";
  payload: {
    terminal_id: string;
    shell_id: string;
    pid: number;
  };
}

export const WSTerminalSpawned: SchemaValidator<WSTerminalSpawnedT> = makeValidator((value) => {
  if (!isRecord(value) || value.type !== "terminal.spawned") return null;
  if (!isRecord(value.payload)) return null;
  if (typeof value.payload.terminal_id !== "string") return null;
  if (typeof value.payload.shell_id !== "string") return null;
  if (!isFiniteNumber(value.payload.pid)) return null;
  return {
    type: "terminal.spawned",
    payload: {
      terminal_id: value.payload.terminal_id,
      shell_id: value.payload.shell_id,
      pid: value.payload.pid,
    },
  };
});

export type WSInboundT = WSMessageInT | WSCommandT;
export const WSInbound: SchemaValidator<WSInboundT> = makeValidator((value) => {
  if (!isRecord(value)) return null;
  if (value.type === "message") {
    const r = WSMessageIn.safeParse(value);
    return r.success ? r.data : null;
  }
  if (value.type === "command") {
    const r = WSCommand.safeParse(value);
    return r.success ? r.data : null;
  }
  return null;
});

export type WSOutboundT = WSEventEnvelopeT | WSWelcomeT | WSAudioLevelT | WSTerminalSpawnedT;
export const WSOutbound: SchemaValidator<WSOutboundT> = makeValidator((value) => {
  if (!isRecord(value)) return null;
  if (value.type === "event") {
    const r = WSEventEnvelope.safeParse(value);
    return r.success ? r.data : null;
  }
  if (value.type === "welcome") {
    const r = WSWelcome.safeParse(value);
    return r.success ? r.data : null;
  }
  if (value.type === "audio.level") {
    const r = WSAudioLevel.safeParse(value);
    return r.success ? r.data : null;
  }
  if (value.type === "terminal.spawned") {
    const r = WSTerminalSpawned.safeParse(value);
    return r.success ? r.data : null;
  }
  return null;
});
