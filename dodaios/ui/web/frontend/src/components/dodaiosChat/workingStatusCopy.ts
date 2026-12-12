import type { ReasoningBlock, TextBlock, ToolBlock, TurnBlock } from "@/components/agentchat/reduce";
import { traceToolName } from "@/components/agentchat/traceActivity";
import { resolveToolBrand } from "@/lib/toolBrand";

export type Translator = (key: string) => string;

export interface ToolCopy {
  active: string;
  post: string;
}

export const THINK_PHASE_KEYS = [
  "work_trace.status_think_1",
  "work_trace.status_think_2",
  "work_trace.status_think_3",
  "work_trace.status_think_4",
] as const;

export const THINK_PHASE_FALLBACKS = [
  "Checking context",
  "Analyzing request",
  "Planning next step",
  "Preparing reply",
] as const;

export const PROGRESS_PHASE_KEYS = [
  "work_trace.status_progress_1",
  "work_trace.status_progress_2",
  "work_trace.status_progress_3",
  "work_trace.status_progress_4",
] as const;

export const PROGRESS_PHASE_FALLBACKS = [
  "Reviewing results",
  "Checking details",
  "Preparing reply",
  "Making progress",
] as const;

const INTERNAL_SERVERS = new Set([
  "dodaios",
  "jarvis",
  "mcp",
  "default_api",
  "default",
  "tools",
  "functions",
  "builtin",
  "system",
  "core",
]);

const MAIL_BRANDS = new Set(["gmail", "outlook", "agentmail", "fastmail", "protonmail", "mail"]);
const CALENDAR_BRANDS = new Set(["google_calendar", "cal_com", "calendly", "calendar"]);
const CHAT_BRANDS = new Set(["slack", "discord", "teams", "telegram", "whatsapp", "google_chat", "imessage"]);

const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const LONG_HEX_RE = /\b[0-9a-f]{10,}\b/i;
const INTERNAL_ID_RE = /\b(?:call|tool|job|turn|run|req|msg|sess|session|thread|side|aside|usr|acc)[-_][a-z0-9]{4,}\b/i;
const SNAKE_IDENT_RE = /\b[a-z][a-z0-9]*_[a-z0-9_]+\b/i;
const TRANSPORT_PREFIX_RE = /\b(?:mcp|plugin|skill|thread|cli|functions|tools)[:.]/i;
const RAW_PATH_OR_URL_RE = /(?:https?:\/\/|[a-z]:\\|\/(?:users|home|var|tmp|etc|api)\/)/i;
const SHELL_OR_JSON_RE = /[\r\n{}\[\]`$|;]|&&|\|\||=>|::/;
const REGEX_META_RE = /[.*+?^$()\\|<>]/;
const IP_HOST_RE = /^(?:\d{1,3}\.){3}\d{1,3}$/;
const IMAGE_EXT_RE = /\.(?:png|jpe?g|gif|webp|bmp|svg|heic|avif)$/i;
const SCREENSHOT_PATH_RE = /(?:screenshot|capture|appshot|electron_|[\\/]\.jarvis[\\/]drops[\\/])/i;
const MCP_SCHEMA_PATH_RE = /[\\/]mcp[\\/][^\\/]+[\\/][^\\/]+\.json$/i;
const GENERATED_OUTPUT_PATH_RE = /[\\/]\.system_generated[\\/]steps[\\/]\d+[\\/]output\.txt$/i;

export function translateOr(t: Translator, key: string, fallback: string): string {
  const value = t(key);
  return !value || value === key ? fallback : value;
}

function formatTemplate(t: Translator, key: string, fallback: string, target: string): string {
  return translateOr(t, key, fallback).replace("{target}", target);
}

function formatServiceName(raw: string): string {
  return raw
    .replace(/^(?:claude_ai_|codex_apps_|plugin[-_]|mcp[-_])/i, "")
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function clipLabel(text: string, maxLen = 48): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen - 1).trimEnd()}…`;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (trimmed.startsWith("{") && trimmed.endsWith("}")) {
      try {
        const parsed: unknown = JSON.parse(trimmed);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          return parsed as Record<string, unknown>;
        }
      } catch {
        /* ignore non-JSON strings */
      }
    }
  }
  return null;
}

function firstString(obj: Record<string, unknown> | null, keys: readonly string[]): string | null {
  if (!obj) return null;
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === "string" && val.trim()) return val.trim();
  }
  const wanted = new Set(keys.map((k) => k.toLowerCase()));
  for (const [key, val] of Object.entries(obj)) {
    if (wanted.has(key.toLowerCase()) && typeof val === "string" && val.trim()) {
      return val.trim();
    }
  }
  return null;
}

function isInternalServer(serverLower: string): boolean {
  return (
    INTERNAL_SERVERS.has(serverLower) ||
    serverLower.startsWith("jarvis-hands") ||
    serverLower.startsWith("jarvis_hands")
  );
}

function stripToolHashSuffix(name: string): string {
  return name.replace(/_[0-9a-f]{8,}$/i, "");
}

/**
 * Unwrap Antigravity / generic MCP tool wrappers (`call_mcp_tool` with
 * `{ ServerName, ToolName, Arguments }`) into the underlying tool name and
 * merged argument object so downstream domain rules see the real operation.
 */
export function unwrapToolCall(tool: ToolBlock): {
  rawName: string;
  input: Record<string, unknown> | null;
} {
  const topInput = asRecord(tool.input);
  const rawName = (tool.name || "").trim();
  const norm = rawName.toLowerCase().replace(/[-\s]+/g, "_");
  if (
    topInput &&
    (norm === "call_mcp_tool" || norm === "mcp_call" || norm === "use_mcp_tool")
  ) {
    const innerTool = firstString(topInput, ["ToolName", "tool_name", "tool"]);
    const innerServer = firstString(topInput, ["ServerName", "server_name", "server"]);
    const nestedArgs = asRecord(topInput.Arguments ?? topInput.arguments ?? topInput.args);
    const merged: Record<string, unknown> = nestedArgs ? { ...topInput, ...nestedArgs } : topInput;
    if (innerTool) {
      return {
        rawName: innerServer ? `${innerServer}/${innerTool}` : innerTool,
        input: merged,
      };
    }
    return { rawName, input: merged };
  }
  const nestedArgs = topInput ? asRecord(topInput.arguments ?? topInput.Arguments) : null;
  return {
    rawName,
    input: topInput && nestedArgs ? { ...nestedArgs, ...topInput } : topInput,
  };
}

function hasRawTokenLeak(text: string): boolean {
  return (
    text.includes("__") ||
    SHELL_OR_JSON_RE.test(text) ||
    UUID_RE.test(text) ||
    LONG_HEX_RE.test(text) ||
    INTERNAL_ID_RE.test(text) ||
    SNAKE_IDENT_RE.test(text) ||
    TRANSPORT_PREFIX_RE.test(text) ||
    RAW_PATH_OR_URL_RE.test(text)
  );
}

function isSafeHumanSummary(text: string): boolean {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length < 3 || clean.length > 54) return false;
  if (hasRawTokenLeak(clean)) return false;
  const words = clean.split(" ").filter(Boolean);
  return words.length >= 1 && words.length <= 7;
}

function isSafeSearchTarget(text: string): boolean {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length < 2 || clean.length > 26) return false;
  if (hasRawTokenLeak(clean) || REGEX_META_RE.test(clean)) return false;
  const words = clean.split(" ").filter(Boolean);
  return words.length >= 1 && words.length <= 3;
}

function basenameOf(rawPath: string): string {
  const clean = rawPath.replace(/[\\/]+$/, "");
  const parts = clean.split(/[\\/]/);
  return parts[parts.length - 1] || clean;
}

function safeFileTarget(rawPath: string): string | null {
  const base = basenameOf(rawPath).trim();
  if (!base || base === "." || base === ".." || base.length > 32) return null;
  if (
    base.includes("__") ||
    SHELL_OR_JSON_RE.test(base) ||
    UUID_RE.test(base) ||
    LONG_HEX_RE.test(base) ||
    INTERNAL_ID_RE.test(base) ||
    TRANSPORT_PREFIX_RE.test(base)
  ) {
    return null;
  }
  return clipLabel(base, 28);
}

function safeHostTarget(rawUrl: string): string | null {
  try {
    const host = new URL(rawUrl).hostname.replace(/^www\./, "").trim();
    if (!host || host === "localhost" || IP_HOST_RE.test(host) || host.length > 32) {
      return null;
    }
    return host;
  } catch {
    return null;
  }
}

export function isToolRunning(tool: ToolBlock): boolean {
  return (
    tool.output === null &&
    !tool.isError &&
    (!tool.subagent || tool.subagent.status === "running")
  );
}

export function isFastAckBlock(block: TextBlock): boolean {
  return block.id.startsWith("fast-ack-");
}

export function lastToolIndex(blocks: readonly TurnBlock[]): number {
  for (let i = blocks.length - 1; i >= 0; i -= 1) {
    if (blocks[i].kind === "tool") return i;
  }
  return -1;
}

/**
 * Extract the latest concise topic headline from reasoning blocks (e.g. bold
 * step headings like "**Checking installed coding agents**"). Never returns
 * raw multi-paragraph chain-of-thought dumps, raw tool names, JSON, or IDs.
 */
export function extractReasoningHeadline(
  blocks: readonly TurnBlock[],
  afterIndex = -1,
): string | null {
  for (let i = blocks.length - 1; i > afterIndex; i -= 1) {
    const block = blocks[i];
    if (block.kind !== "reasoning") continue;
    const headline = headlineFromReasoningBlock(block);
    if (headline) return headline;
  }
  return null;
}

function headlineFromReasoningBlock(block: ReasoningBlock): string | null {
  const raw = (block.text || "").trim();
  if (!raw) return null;

  const boldMatches = Array.from(raw.matchAll(/\*\*([^*\r\n]{3,72})\*\*/g));
  if (boldMatches.length > 0) {
    const latest = boldMatches[boldMatches.length - 1][1]
      .replace(/[:.…]+$/, "")
      .replace(/\s+/g, " ")
      .trim();
    if (isSafeHumanSummary(latest)) {
      return clipLabel(latest, 48);
    }
  }

  const lines = raw
    .split(/\r?\n/)
    .map((l) => l.replace(/^[-*•#>\s]+/, "").replace(/\*\*/g, "").trim())
    .filter(Boolean);
  if (lines.length === 1) {
    const candidate = lines[0].replace(/[:.]+$/, "").trim();
    if (isSafeHumanSummary(candidate)) {
      return clipLabel(candidate, 48);
    }
  }

  return null;
}

/**
 * Classify unstructured reasoning prose or a user/fast-ack request into a safe,
 * localized 2-4 word status phrase. Never echoes raw text back into the UI.
 */
export function classifyDomainFromText(rawText: string, t: Translator): string | null {
  const text = rawText.trim();
  if (!text) return null;
  if (/\b(?:accounts?|konten)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_searching_accounts", "Searching all accounts");
  }
  if (/\b(?:connectors?|konnektor\w*|plugins?|integrations?|mcp\b)/i.test(text)) {
    return translateOr(t, "work_trace.status_searching_connectors", "Searching connectors");
  }
  if (/\b(?:agents?|agenten|threads?|subagents?|workers?|spawn\w*|delegat\w*)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_checking_agents", "Checking agent status");
  }
  if (/\b(?:e-?mails?|mails?|gmail|outlook|inbox|postfach|nachricht\w*)\b/i.test(text)) { // i18n-allow
    return translateOr(t, "work_trace.status_checking_mail", "Checking mail");
  }
  if (/\b(?:calendar|kalender|termin\w*|meetings?|agenda|schedule)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_checking_calendar", "Checking calendar");
  }
  if (/\b(?:screenshots?|bildschirm|visual\s+inspection|visual\s+verification|rendered\s+components|captures?)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_inspecting_screenshot", "Inspecting screenshot");
  }
  if (/\b(?:pytest|vitest|unit\s+tests?|test\s+suite|testergebniss\w*)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_running_tests", "Running tests");
  }
  if (/\b(?:bundle|vite\s+build|tsc|compile|dist\b)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_building_project", "Building project");
  }
  if (/\b(?:dom\s+selection|css\b|selector|layout|shimmer|ui\s+components?|oberfläche)\b/i.test(text)) { // i18n-allow
    return translateOr(t, "work_trace.status_analyzing_ui", "Analyzing UI");
  }
  if (/\b(?:web\s*search|recherch\w*|online\s+suchen|google)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_searching_web", "Searching the web");
  }
  if (/\b(?:mainbranch|main\s+branch|git\b|commit|worktree|repository|codebase|refactor|bug|fix)\b/i.test(text)) {
    return translateOr(t, "work_trace.status_checking_workspace", "Checking workspace");
  }
  return null;
}

export function reasoningTopicAfter(
  blocks: readonly TurnBlock[],
  afterIndex: number,
  t: Translator,
): string | null {
  for (let i = blocks.length - 1; i > afterIndex; i -= 1) {
    const block = blocks[i];
    if (block.kind !== "reasoning") continue;
    const topic = classifyDomainFromText(block.text || "", t);
    if (topic) return topic;
  }
  return null;
}

function isSearchAction(action: string): boolean {
  return /(?:^|[_-])(?:search|find|query|grep|lookup|scan|discover|browse|list|triage|observe|status|read|tail)(?:$|[_-])/.test(
    action,
  );
}

function isWriteAction(action: string): boolean {
  return /(?:^|[_-])(?:send|draft|reply|forward|compose|create|write|insert|update|edit|patch|post|upload|delete|remove|book|schedule|save|append|put)(?:$|[_-])/.test(
    action,
  );
}

function copyForShellCommand(cmd: string, t: Translator): ToolCopy {
  const lower = cmd.toLowerCase();

  if (/\bgws\s+gmail\b|\bagentmail\b/.test(lower)) {
    if (/\b(?:send|reply|forward|draft)\b/.test(lower)) {
      return {
        active: translateOr(t, "work_trace.status_drafting_mail", "Drafting email"),
        post: translateOr(t, "work_trace.status_reviewing_mail", "Reviewing mail"),
      };
    }
    if (/\b(?:search|query)\b/.test(lower)) {
      return {
        active: translateOr(t, "work_trace.status_searching_mail", "Searching mail"),
        post: translateOr(t, "work_trace.status_reviewing_mail", "Reviewing mail"),
      };
    }
    return {
      active: translateOr(t, "work_trace.status_checking_mail", "Checking mail"),
      post: translateOr(t, "work_trace.status_reviewing_mail", "Reviewing mail"),
    };
  }

  if (/\bgws\s+calendar\b/.test(lower)) {
    const cal = translateOr(t, "work_trace.status_checking_calendar", "Checking calendar");
    if (/\b(?:insert|create|add)\b/.test(lower)) {
      return { active: translateOr(t, "work_trace.status_scheduling_event", "Scheduling event"), post: cal };
    }
    return { active: cal, post: cal };
  }

  if (/\bgws\s+(?:drive|docs|sheets|slides)\b/.test(lower)) {
    return {
      active: formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", "Google Drive"),
      post: translateOr(t, "work_trace.status_reviewing_files", "Reviewing files"),
    };
  }

  if (/\bgws\s+chat\b/.test(lower)) {
    return {
      active: formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", "Google Chat"),
      post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
    };
  }

  if (/\bgws\s+people\b/.test(lower)) {
    const label = translateOr(t, "work_trace.status_checking_contacts", "Checking contacts");
    return { active: label, post: label };
  }

  if (/\b(?:pytest|vitest|jest|mocha|phpunit|rspec)\b|\b(?:npm|pnpm|yarn|bun|cargo|go|dotnet)\s+test\b/.test(lower)) {
    return {
      active: translateOr(t, "work_trace.status_running_tests", "Running tests"),
      post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
    };
  }

  if (/\b(?:tsc|vite\s+build)\b|\b(?:npm|pnpm|yarn|bun)\s+run\s+build\b|\b(?:cargo|go|dotnet)\s+build\b/.test(lower)) {
    return {
      active: translateOr(t, "work_trace.status_building_project", "Building project"),
      post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
    };
  }

  if (/\bgit\s+(?:status|diff|log|branch|show|worktree|rev-parse|merge|rebase)\b/.test(lower)) {
    return {
      active: translateOr(t, "work_trace.status_checking_repo", "Checking repository"),
      post: translateOr(t, "work_trace.status_checking_workspace", "Checking workspace"),
    };
  }

  return {
    active: translateOr(t, "work_trace.status_running_command", "Running command"),
    post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
  };
}

function copyForEndpoint(endpoint: string, t: Translator): ToolCopy | null {
  const lower = endpoint.toLowerCase();
  if (/account|konten/.test(lower)) {
    return {
      active: translateOr(t, "work_trace.status_searching_accounts", "Searching all accounts"),
      post: translateOr(t, "work_trace.status_reviewing_connectors", "Reviewing connectors"),
    };
  }
  if (/connector|plugin|marketplace|mcp|integration|capabilit/.test(lower)) {
    return {
      active: translateOr(t, "work_trace.status_searching_connectors", "Searching connectors"),
      post: translateOr(t, "work_trace.status_reviewing_connectors", "Reviewing connectors"),
    };
  }
  if (/agent|thread|job|mission|worker|quest|session/.test(lower)) {
    return {
      active: translateOr(t, "work_trace.status_checking_agents", "Checking agent status"),
      post: translateOr(t, "work_trace.status_reviewing_agents", "Reviewing agent status"),
    };
  }
  if (/mail|gmail|outlook|inbox/.test(lower)) {
    return {
      active: translateOr(t, "work_trace.status_checking_mail", "Checking mail"),
      post: translateOr(t, "work_trace.status_reviewing_mail", "Reviewing mail"),
    };
  }
  if (/calendar|event|agenda/.test(lower)) {
    const cal = translateOr(t, "work_trace.status_checking_calendar", "Checking calendar");
    return { active: cal, post: cal };
  }
  if (/setting|config|provider|model|cost|usage/.test(lower)) {
    const label = translateOr(t, "work_trace.status_checking_settings", "Checking settings");
    return { active: label, post: label };
  }
  if (/routine|schedule|standing/.test(lower)) {
    const label = translateOr(t, "work_trace.status_checking_routines", "Checking routines");
    return { active: label, post: label };
  }
  return null;
}

function copyForService(
  serviceName: string,
  brandId: string | undefined,
  actionLower: string,
  t: Translator,
): ToolCopy {
  if (brandId && MAIL_BRANDS.has(brandId)) {
    const post = translateOr(t, "work_trace.status_reviewing_mail", "Reviewing mail");
    if (isSearchAction(actionLower)) {
      return { active: translateOr(t, "work_trace.status_searching_mail", "Searching mail"), post };
    }
    if (isWriteAction(actionLower)) {
      return { active: translateOr(t, "work_trace.status_drafting_mail", "Drafting email"), post };
    }
    return { active: translateOr(t, "work_trace.status_checking_mail", "Checking mail"), post };
  }

  if (brandId && CALENDAR_BRANDS.has(brandId)) {
    const post = translateOr(t, "work_trace.status_checking_calendar", "Checking calendar");
    if (isWriteAction(actionLower)) {
      return { active: translateOr(t, "work_trace.status_scheduling_event", "Scheduling event"), post };
    }
    return { active: post, post };
  }

  if (brandId && CHAT_BRANDS.has(brandId)) {
    const post = formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", serviceName);
    if (isSearchAction(actionLower)) {
      return {
        active: formatTemplate(t, "work_trace.status_searching_service", "Searching {target}", serviceName),
        post,
      };
    }
    if (isWriteAction(actionLower)) {
      return {
        active: formatTemplate(t, "work_trace.status_drafting_in_target", "Drafting in {target}", serviceName),
        post,
      };
    }
    return { active: post, post };
  }

  const post = translateOr(t, "work_trace.status_progress_1", "Reviewing results");
  if (isSearchAction(actionLower)) {
    return {
      active: formatTemplate(t, "work_trace.status_searching_service", "Searching {target}", serviceName),
      post,
    };
  }
  if (isWriteAction(actionLower)) {
    return {
      active: formatTemplate(t, "work_trace.status_updating_target", "Updating {target}", serviceName),
      post,
    };
  }
  return {
    active: formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", serviceName),
    post,
  };
}

export function describeTool(tool: ToolBlock, t: Translator): ToolCopy {
  if (tool.subagent?.activity?.trim() && isSafeHumanSummary(tool.subagent.activity)) {
    return {
      active: clipLabel(tool.subagent.activity),
      post: translateOr(t, "work_trace.status_reviewing_agents", "Reviewing agent status"),
    };
  }
  if (tool.subagent?.description?.trim() && isSafeHumanSummary(tool.subagent.description)) {
    return {
      active: clipLabel(tool.subagent.description),
      post: translateOr(t, "work_trace.status_reviewing_agents", "Reviewing agent status"),
    };
  }

  const { rawName, input } = unwrapToolCall(tool);

  const explicitToolSummary = firstString(input, ["toolSummary"]);
  if (explicitToolSummary && isSafeHumanSummary(explicitToolSummary)) {
    return {
      active: clipLabel(explicitToolSummary),
      post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
    };
  }

  const normalized = traceToolName(rawName);
  const slashIdx = normalized.indexOf("/");
  const serverRaw = slashIdx > 0 ? normalized.slice(0, slashIdx) : null;
  const actionRaw = slashIdx > 0 ? normalized.slice(slashIdx + 1) : normalized;
  const serverLower = (serverRaw ?? "").toLowerCase();
  const actionLower = stripToolHashSuffix(actionRaw.toLowerCase().replace(/-/g, "_"));
  const fullLower = stripToolHashSuffix(normalized.toLowerCase().replace(/[-\/]+/g, "_"));
  const hasExternalServer = Boolean(serverRaw && !isInternalServer(serverLower));

  if (/dodaios_api/.test(fullLower)) {
    const endpoint = firstString(input, ["endpoint", "path", "action", "operation", "route"]);
    if (endpoint) {
      const fromEndpoint = copyForEndpoint(endpoint, t);
      if (fromEndpoint) return fromEndpoint;
    }
    return {
      active: translateOr(t, "work_trace.status_progress_2", "Checking details"),
      post: translateOr(t, "work_trace.status_progress_1", "Reviewing results"),
    };
  }

  if (/(?:^|_)accounts?(?:$|_)|connected_accounts|all_accounts/.test(fullLower)) {
    const searching = isSearchAction(actionLower) || /all_accounts|search|list/.test(fullLower);
    return {
      active: searching
        ? translateOr(t, "work_trace.status_searching_accounts", "Searching all accounts")
        : translateOr(t, "work_trace.status_checking_accounts", "Checking accounts"),
      post: translateOr(t, "work_trace.status_reviewing_connectors", "Reviewing connectors"),
    };
  }

  if (
    /connector|connected_operations|plugin|marketplace|manage_mcp|mcp_server|capabilities_list|tool_search|integration/.test(
      fullLower,
    )
  ) {
    const scopeHint = firstString(input, ["scope", "target", "category", "query", "operation"]);
    if (scopeHint && /\b(?:account|accounts|konten)\b/i.test(scopeHint)) {
      return {
        active: translateOr(t, "work_trace.status_searching_accounts", "Searching all accounts"),
        post: translateOr(t, "work_trace.status_reviewing_connectors", "Reviewing connectors"),
      };
    }
    const searching =
      isSearchAction(actionLower) || /connected_operations|tool_search|capabilities_list|marketplace/.test(fullLower);
    return {
      active: searching
        ? translateOr(t, "work_trace.status_searching_connectors", "Searching connectors")
        : translateOr(t, "work_trace.status_checking_connectors", "Checking connectors"),
      post: translateOr(t, "work_trace.status_reviewing_connectors", "Reviewing connectors"),
    };
  }

  const brand = resolveToolBrand(normalized);
  if (brand.logoUrl && brand.brandId) {
    const brandName = brand.label.split("·")[0]?.trim() || formatServiceName(brand.brandId);
    return copyForService(brandName, brand.brandId, actionLower, t);
  }

  if (/(?:^|_)(?:mail|email|gmail|outlook|agentmail|inbox|imap|smtp)(?:$|_)/.test(fullLower)) {
    return copyForService("Mail", "gmail", actionLower, t);
  }
  if (/(?:^|_)(?:calendar|gcal|agenda|calendar_event)(?:$|_)/.test(fullLower)) {
    return copyForService("Calendar", "google_calendar", actionLower, t);
  }

  const reviewAgents = translateOr(t, "work_trace.status_reviewing_agents", "Reviewing agent status");
  if (/workspace_orchestrate/.test(actionLower) || /workspace_orchestrate/.test(fullLower)) {
    const act = (firstString(input, ["action", "Action"]) ?? "").toLowerCase();
    if (/^(?:stop|kill|cancel)$/.test(act)) {
      return { active: translateOr(t, "work_trace.status_stopping_agent", "Stopping agent"), post: reviewAgents };
    }
    if (/^(?:spawn|start|create)$/.test(act)) {
      return { active: translateOr(t, "work_trace.status_starting_agent", "Starting agent"), post: reviewAgents };
    }
    if (/^(?:send|reply|message)$/.test(act)) {
      return { active: translateOr(t, "work_trace.status_messaging_agent", "Messaging agent"), post: reviewAgents };
    }
    return { active: translateOr(t, "work_trace.status_checking_agents", "Checking agent status"), post: reviewAgents };
  }
  if (/await_jobs|wait_for_agent/.test(fullLower)) {
    return { active: translateOr(t, "work_trace.status_waiting_agents", "Waiting for agents"), post: reviewAgents };
  }
  if (/job_stop|quest_cancel|stop_agent/.test(fullLower)) {
    return { active: translateOr(t, "work_trace.status_stopping_agent", "Stopping agent"), post: reviewAgents };
  }
  if (
    /spawn_worker|spawn_subagents|spawn_agent|invoke_subagent|multi_spawn|delegate|dispatch_to|dispatch_with_review|agent_assign|agent_create|quest_post|start_agent/.test(
      fullLower,
    )
  ) {
    return { active: translateOr(t, "work_trace.status_starting_agent", "Starting agent"), post: reviewAgents };
  }
  if (/agent_message|message_agent|ask_agent|agent_chat|team_thread/.test(fullLower)) {
    return { active: translateOr(t, "work_trace.status_messaging_agent", "Messaging agent"), post: reviewAgents };
  }
  if (
    /job_status|agents_list|agent_get|agent_inbox|ecosystem_status|follow_thread|work_board|quests_list|quest_get|verify_delegate|coding_thread|trace_explain|board_events|society_agent_catalog/.test(
      fullLower,
    )
  ) {
    return { active: translateOr(t, "work_trace.status_checking_agents", "Checking agent status"), post: reviewAgents };
  }

  if (/search_web|web_search|websearch|search_backends|google_search/.test(fullLower)) {
    return {
      active: translateOr(t, "work_trace.status_searching_web", "Searching the web"),
      post: translateOr(t, "work_trace.status_reviewing_web", "Reviewing web results"),
    };
  }
  if (/(?:^|_)(?:fetch|download|browse|navigate|open_url|browser|takeover|web_fetch|read_url)(?:$|_)/.test(fullLower)) {
    const url = firstString(input, ["url", "href", "uri"]);
    const host = url ? safeHostTarget(url) : null;
    return {
      active: host
        ? formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", host)
        : translateOr(t, "work_trace.status_checking_webpage", "Checking webpage"),
      post: translateOr(t, "work_trace.status_reviewing_web", "Reviewing web results"),
    };
  }

  if (hasExternalServer && serverRaw) {
    const serviceLabel = formatServiceName(serverRaw);
    if (serviceLabel && !hasRawTokenLeak(serviceLabel)) {
      return copyForService(serviceLabel, undefined, actionLower, t);
    }
  }

  if (/wiki|memory|remember|recall|dodaios_doc|soul|society_conversation_recall/.test(fullLower)) {
    const reading = /recall|list|read|search|get/.test(actionLower);
    return {
      active: reading
        ? translateOr(t, "work_trace.status_searching_memory", "Searching memory")
        : translateOr(t, "work_trace.status_updating_memory", "Updating memory"),
      post: translateOr(t, "work_trace.status_progress_1", "Reviewing results"),
    };
  }

  if (/call_contact|phone_call|telephony/.test(fullLower)) {
    const label = translateOr(t, "work_trace.status_preparing_call", "Preparing call");
    return { active: label, post: label };
  }
  if (/contact_lookup|contact_upsert|contacts/.test(fullLower)) {
    const label = translateOr(t, "work_trace.status_checking_contacts", "Checking contacts");
    return { active: label, post: label };
  }

  if (/screenshot|screen_snapshot|awareness|appshot|read_visible_ui|inspect_pointer/.test(fullLower)) {
    return {
      active: translateOr(t, "work_trace.status_checking_screen", "Checking screen"),
      post: translateOr(t, "work_trace.status_inspecting_screenshot", "Inspecting screenshot"),
    };
  }
  if (/computer_use|click_element|type_text|move_mouse|hotkey|switch_window/.test(fullLower)) {
    return {
      active: translateOr(t, "work_trace.status_controlling_screen", "Controlling screen"),
      post: translateOr(t, "work_trace.status_checking_screen", "Checking screen"),
    };
  }
  if (/verify_localhost|verify_via_curl|start_preview_server/.test(fullLower)) {
    return {
      active: translateOr(t, "work_trace.status_verifying_result", "Verifying result"),
      post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
    };
  }
  if (/(?:^|_)(?:run_skill|create_skill|skill)(?:$|_)/.test(fullLower)) {
    return {
      active: translateOr(t, "work_trace.status_running_skill", "Running skill"),
      post: translateOr(t, "work_trace.status_progress_1", "Reviewing results"),
    };
  }
  if (/write_report|report/.test(actionLower)) {
    return {
      active: translateOr(t, "work_trace.status_writing_report", "Writing report"),
      post: translateOr(t, "work_trace.status_progress_3", "Preparing reply"),
    };
  }
  if (/(?:^|_)(?:create_artifact|artifacts)(?:$|_)/.test(fullLower)) {
    return {
      active: translateOr(t, "work_trace.status_creating_draft", "Creating draft"),
      post: translateOr(t, "work_trace.status_progress_3", "Preparing reply"),
    };
  }
  if (/update_steps|update_plan/.test(actionLower)) {
    return {
      active: translateOr(t, "work_trace.status_updating_plan", "Updating plan"),
      post: translateOr(t, "work_trace.status_think_3", "Planning next step"),
    };
  }
  if (/manage_task/.test(actionLower)) {
    return {
      active: translateOr(t, "work_trace.status_checking_tasks", "Checking tasks"),
      post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
    };
  }
  if (/image_gen|generate_image/.test(actionLower)) {
    return {
      active: translateOr(t, "work_trace.status_generating_image", "Generating image"),
      post: translateOr(t, "work_trace.status_inspecting_image", "Inspecting image"),
    };
  }
  if (/^schedule$/.test(actionLower)) {
    return {
      active: translateOr(t, "work_trace.status_checking_schedule", "Checking schedule"),
      post: translateOr(t, "work_trace.status_progress_2", "Checking details"),
    };
  }
  if (/describe_app_settings|switch_provider|whoami|costs_summary|update_profile/.test(fullLower)) {
    const label = translateOr(t, "work_trace.status_checking_settings", "Checking settings");
    return { active: label, post: label };
  }
  if (/routine|standing_task/.test(fullLower)) {
    const label = translateOr(t, "work_trace.status_checking_routines", "Checking routines");
    return { active: label, post: label };
  }

  const reviewFiles = translateOr(t, "work_trace.status_reviewing_files", "Reviewing files");
  if (/search_replace/.test(actionLower)) {
    const file = firstString(input, ["file_path", "path", "absolute_path", "filename", "file"]);
    const target = file ? safeFileTarget(file) : null;
    return {
      active: target
        ? formatTemplate(t, "work_trace.status_editing_target", "Editing {target}", target)
        : translateOr(t, "work_trace.status_editing_files", "Editing files"),
      post: translateOr(t, "work_trace.status_analyzing_code", "Analyzing code"),
    };
  }

  if (/search|grep|find|glob|lookup/.test(actionLower)) {
    const query = firstString(input, ["query", "pattern", "q", "term", "regex"]);
    return {
      active:
        query && isSafeSearchTarget(query)
          ? formatTemplate(t, "work_trace.status_searching_target", "Searching {target}", clipLabel(query, 26))
          : translateOr(t, "work_trace.status_searching_files", "Searching files"),
      post: reviewFiles,
    };
  }

  if (/(?:^|_)(?:list|ls|dir|tree|list_dir|list_files|list_directory)(?:$|_)/.test(actionLower)) {
    const dir = firstString(input, ["path", "directory", "directory_path", "search_directory", "dir", "folder"]);
    const target = dir ? safeFileTarget(dir) : null;
    return {
      active: target
        ? formatTemplate(t, "work_trace.status_browsing_target", "Scanning {target}", target)
        : translateOr(t, "work_trace.status_browsing_folders", "Browsing folders"),
      post: reviewFiles,
    };
  }

  if (/(?:^|_)(?:read|read_file|view|view_file|open|open_file|cat|get_file)(?:$|_)/.test(actionLower)) {
    const file = firstString(input, ["file_path", "path", "absolute_path", "target_file", "filename", "file"]);
    if (file) {
      if (IMAGE_EXT_RE.test(file)) {
        const imgLabel = SCREENSHOT_PATH_RE.test(file)
          ? translateOr(t, "work_trace.status_inspecting_screenshot", "Inspecting screenshot")
          : translateOr(t, "work_trace.status_inspecting_image", "Inspecting image");
        return { active: imgLabel, post: imgLabel };
      }
      if (GENERATED_OUTPUT_PATH_RE.test(file)) {
        return {
          active: translateOr(t, "work_trace.status_reading_output", "Reading output"),
          post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
        };
      }
      if (MCP_SCHEMA_PATH_RE.test(file)) {
        return {
          active: translateOr(t, "work_trace.status_checking_connectors", "Checking connectors"),
          post: translateOr(t, "work_trace.status_reviewing_connectors", "Reviewing connectors"),
        };
      }
      const target = safeFileTarget(file);
      if (target) {
        return {
          active: formatTemplate(t, "work_trace.status_reading_target", "Reading {target}", target),
          post: reviewFiles,
        };
      }
    }
    return { active: translateOr(t, "work_trace.status_reading_files", "Reading files"), post: reviewFiles };
  }

  if (/(?:^|_)(?:edit|edit_file|patch|apply_patch|update_file|replace|str_replace|multi_edit)(?:$|_)/.test(actionLower)) {
    const file = firstString(input, ["file_path", "path", "absolute_path", "target_file", "filename", "file"]);
    const target = file ? safeFileTarget(file) : null;
    return {
      active: target
        ? formatTemplate(t, "work_trace.status_editing_target", "Editing {target}", target)
        : translateOr(t, "work_trace.status_editing_files", "Editing files"),
      post: translateOr(t, "work_trace.status_analyzing_code", "Analyzing code"),
    };
  }

  if (/(?:^|_)(?:write|write_file|create_file|save)(?:$|_)/.test(actionLower)) {
    const file = firstString(input, ["file_path", "path", "absolute_path", "target_file", "filename", "file"]);
    const target = file ? safeFileTarget(file) : null;
    return {
      active: target
        ? formatTemplate(t, "work_trace.status_creating_target", "Creating {target}", target)
        : translateOr(t, "work_trace.status_creating_files", "Creating files"),
      post: reviewFiles,
    };
  }

  if (/bash|shell|exec|run_command|runcommand|run_terminal_command|terminal|powershell|cmd/.test(actionLower)) {
    const cmd = firstString(input, ["command", "CommandLine", "cmd", "script"]);
    if (cmd) return copyForShellCommand(cmd, t);
    return {
      active: translateOr(t, "work_trace.status_running_command", "Running command"),
      post: translateOr(t, "work_trace.status_reviewing_output", "Reviewing output"),
    };
  }

  const fallbackSummary = firstString(input, ["summary", "description"]);
  if (fallbackSummary && isSafeHumanSummary(fallbackSummary)) {
    return {
      active: clipLabel(fallbackSummary),
      post: translateOr(t, "work_trace.status_progress_1", "Reviewing results"),
    };
  }

  return {
    active: translateOr(t, "work_trace.status_progress_2", "Checking details"),
    post: translateOr(t, "work_trace.status_progress_1", "Reviewing results"),
  };
}
