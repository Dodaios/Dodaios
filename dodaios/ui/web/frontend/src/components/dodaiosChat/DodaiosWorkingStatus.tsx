import { memo, useContext, useEffect, useMemo, useRef, useState } from "react";
import { QueryClientContext } from "@tanstack/react-query";

import { activityOf, type Activity } from "@/components/agentchat/activity/activityModel";
import { usePacedActivity } from "@/components/agentchat/activity/usePacedActivity";
import type { ReasoningBlock, ToolBlock, TurnBlock, TurnItem, WaitingAgent } from "@/components/agentchat/reduce";
import { traceToolName } from "@/components/agentchat/traceActivity";
import { PetMark } from "@/components/pets/PetMark";
import {
  isWaitingForAgentsText,
  petStateForBlocks,
  petStateForTurn,
} from "@/components/pets/dodaiosPetState";
import { useWorkingAct, workCueForToolName, type WorkActivityCue } from "@/components/pets/petWorking";
import { useActivePet } from "@/hooks/usePets";
import { useT } from "@/i18n";
import type { PetState } from "@/lib/petStates";
import { resolveToolBrand } from "@/lib/toolBrand";
import { cn } from "@/lib/utils";

type Translator = (key: string) => string;

export type ActivityMotionKind = PetState;

export interface ResolveLiveStatusOptions {
  /** Full turn item when available, so waitingOn / background state matches the side panel. */
  turn?: TurnItem;
  /** Optional explicit background wait targets when no TurnItem is provided. */
  waitingOn?: readonly string[];
  /** Paced activity matching `usePacedActivity(activityOf(turn))` in the side panel. */
  pacedActivity?: Activity | null;
  /** True when a trailing text block has stopped growing while the turn keeps running. */
  textSettled?: boolean;
}

export interface LiveStatusPresentation {
  label: string;
  petState: PetState;
  motionKind: ActivityMotionKind;
  /** True when the label is a phase fallback that benefits from gentle cycling. */
  isGenericThinking?: boolean;
}

const THINK_PHASE_KEYS = [
  "work_trace.status_think_1",
  "work_trace.status_think_2",
  "work_trace.status_think_3",
  "work_trace.status_think_4",
] as const;

const THINK_PHASE_FALLBACKS = [
  "Checking context",
  "Making progress",
  "Planning next step",
  "Preparing reply",
] as const;

const PROGRESS_PHASE_KEYS = [
  "work_trace.status_progress_1",
  "work_trace.status_progress_2",
  "work_trace.status_progress_3",
  "work_trace.status_progress_4",
] as const;

const PROGRESS_PHASE_FALLBACKS = [
  "Making progress",
  "Reviewing results",
  "Preparing reply",
  "Checking details",
] as const;

const PHASE_CYCLE_MS = 3200;
const TEXT_SETTLE_MS = 3500;
const LABEL_EXIT_MS = 200;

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

function translateOr(t: Translator, key: string, fallback: string): string {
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

function clipLabel(text: string, maxLen = 48): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen - 1).trimEnd()}…`;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function firstString(obj: Record<string, unknown> | null, keys: readonly string[]): string | null {
  if (!obj) return null;
  for (const key of keys) {
    const val = obj[key];
    if (typeof val === "string" && val.trim()) return val.trim();
  }
  return null;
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

function isToolRunning(tool: ToolBlock): boolean {
  return (
    tool.output === null &&
    !tool.isError &&
    (!tool.subagent || tool.subagent.status === "running")
  );
}

function lastToolIndex(blocks: readonly TurnBlock[]): number {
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

  // Prefer the latest markdown bold heading (**...**), which models emit as concise step summaries.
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

  // Fallback: if the reasoning block itself is a single short clean line.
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

function isSearchAction(action: string): boolean {
  return /(?:^|[_-])(?:search|find|query|grep|lookup|scan|discover|browse|list|triage)(?:$|[_-])/.test(action);
}

function isWriteAction(action: string): boolean {
  return /(?:^|[_-])(?:send|draft|reply|forward|compose|create|write|insert|update|edit|patch|post|upload|delete|remove|book|schedule|save|append|put)(?:$|[_-])/.test(
    action,
  );
}

function labelForShellCommand(cmd: string, t: Translator): string {
  const lower = cmd.toLowerCase();

  if (/\bgws\s+gmail\b|\bagentmail\b/.test(lower)) {
    if (/\b(?:send|reply|forward|draft)\b/.test(lower)) {
      return translateOr(t, "work_trace.status_drafting_mail", "Drafting email");
    }
    if (/\b(?:search|query)\b/.test(lower)) {
      return translateOr(t, "work_trace.status_searching_mail", "Searching mail");
    }
    return translateOr(t, "work_trace.status_checking_mail", "Checking mail");
  }

  if (/\bgws\s+calendar\b/.test(lower)) {
    if (/\b(?:insert|create|add)\b/.test(lower)) {
      return translateOr(t, "work_trace.status_scheduling_event", "Scheduling event");
    }
    return translateOr(t, "work_trace.status_checking_calendar", "Checking calendar");
  }

  if (/\bgws\s+(?:drive|docs|sheets|slides)\b/.test(lower)) {
    return formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", "Google Drive");
  }

  if (/\bgws\s+chat\b/.test(lower)) {
    return formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", "Google Chat");
  }

  if (/\bgws\s+people\b/.test(lower)) {
    return translateOr(t, "work_trace.status_checking_contacts", "Checking contacts");
  }

  if (/\b(?:pytest|vitest|jest|mocha|phpunit|rspec)\b|\b(?:npm|pnpm|yarn|bun|cargo|go|dotnet)\s+test\b/.test(lower)) {
    return translateOr(t, "work_trace.status_running_tests", "Running tests");
  }

  if (/\b(?:tsc|vite\s+build)\b|\b(?:npm|pnpm|yarn|bun)\s+run\s+build\b|\b(?:cargo|go|dotnet)\s+build\b/.test(lower)) {
    return translateOr(t, "work_trace.status_building_project", "Building project");
  }

  if (/\bgit\s+(?:status|diff|log|branch|show|worktree|rev-parse|merge|rebase)\b/.test(lower)) {
    return translateOr(t, "work_trace.status_checking_repo", "Checking repository");
  }

  return translateOr(t, "work_trace.status_running_command", "Running command");
}

function labelForEndpoint(endpoint: string, t: Translator): string | null {
  const lower = endpoint.toLowerCase();
  if (/account|konten/.test(lower)) {
    return translateOr(t, "work_trace.status_searching_accounts", "Searching all accounts");
  }
  if (/connector|plugin|marketplace|mcp|integration|capabilit/.test(lower)) {
    return translateOr(t, "work_trace.status_searching_connectors", "Searching connectors");
  }
  if (/agent|thread|job|mission|worker|quest|session/.test(lower)) {
    return translateOr(t, "work_trace.status_checking_agents", "Checking agent status");
  }
  if (/mail|gmail|outlook|inbox/.test(lower)) {
    return translateOr(t, "work_trace.status_checking_mail", "Checking mail");
  }
  if (/calendar|event|agenda/.test(lower)) {
    return translateOr(t, "work_trace.status_checking_calendar", "Checking calendar");
  }
  if (/setting|config|provider|model|cost|usage/.test(lower)) {
    return translateOr(t, "work_trace.status_checking_settings", "Checking settings");
  }
  if (/routine|schedule|standing/.test(lower)) {
    return translateOr(t, "work_trace.status_checking_routines", "Checking routines");
  }
  return null;
}

function labelForService(
  serviceName: string,
  brandId: string | undefined,
  actionLower: string,
  t: Translator,
): string {
  if (brandId && MAIL_BRANDS.has(brandId)) {
    if (isSearchAction(actionLower)) {
      return translateOr(t, "work_trace.status_searching_mail", "Searching mail");
    }
    if (isWriteAction(actionLower)) {
      return translateOr(t, "work_trace.status_drafting_mail", "Drafting email");
    }
    return translateOr(t, "work_trace.status_checking_mail", "Checking mail");
  }

  if (brandId && CALENDAR_BRANDS.has(brandId)) {
    if (isWriteAction(actionLower)) {
      return translateOr(t, "work_trace.status_scheduling_event", "Scheduling event");
    }
    return translateOr(t, "work_trace.status_checking_calendar", "Checking calendar");
  }

  if (brandId && CHAT_BRANDS.has(brandId)) {
    if (isSearchAction(actionLower)) {
      return formatTemplate(t, "work_trace.status_searching_service", "Searching {target}", serviceName);
    }
    if (isWriteAction(actionLower)) {
      return formatTemplate(t, "work_trace.status_drafting_in_target", "Drafting in {target}", serviceName);
    }
    return formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", serviceName);
  }

  if (isSearchAction(actionLower)) {
    return formatTemplate(t, "work_trace.status_searching_service", "Searching {target}", serviceName);
  }
  if (isWriteAction(actionLower)) {
    return formatTemplate(t, "work_trace.status_updating_target", "Updating {target}", serviceName);
  }
  return formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", serviceName);
}

function labelForRunningTool(tool: ToolBlock, t: Translator): string {
  if (tool.subagent?.activity?.trim() && isSafeHumanSummary(tool.subagent.activity)) {
    return clipLabel(tool.subagent.activity);
  }
  if (tool.subagent?.description?.trim() && isSafeHumanSummary(tool.subagent.description)) {
    return clipLabel(tool.subagent.description);
  }

  const input = asRecord(tool.input);

  // Explicit model-authored UI caption wins when clean (never raw tool names, JSON, or IDs).
  const explicitToolSummary = firstString(input, ["toolSummary"]);
  if (explicitToolSummary && isSafeHumanSummary(explicitToolSummary)) {
    return clipLabel(explicitToolSummary);
  }

  const rawName = (tool.name || "").trim();
  const normalized = traceToolName(rawName);
  const slashIdx = normalized.indexOf("/");
  const serverRaw = slashIdx > 0 ? normalized.slice(0, slashIdx) : null;
  const actionRaw = slashIdx > 0 ? normalized.slice(slashIdx + 1) : normalized;
  const serverLower = (serverRaw ?? "").toLowerCase();
  const actionLower = actionRaw.toLowerCase().replace(/-/g, "_");
  const fullLower = normalized.toLowerCase().replace(/[-\/]+/g, "_");
  const hasExternalServer = Boolean(serverRaw && !INTERNAL_SERVERS.has(serverLower));

  // 1. Dodaios API calls — classify by endpoint domain before generic fallbacks.
  if (/dodaios_api/.test(fullLower)) {
    const endpoint = firstString(input, ["endpoint", "path", "action", "operation", "route"]);
    if (endpoint) {
      const fromEndpoint = labelForEndpoint(endpoint, t);
      if (fromEndpoint) return fromEndpoint;
    }
    return translateOr(t, "work_trace.status_progress_1", "Making progress");
  }

  // 2. Accounts & Connectors / Plugins / MCP / Capabilities discovery.
  if (/(?:^|_)accounts?(?:$|_)|connected_accounts|all_accounts/.test(fullLower)) {
    const searching = isSearchAction(actionLower) || /all_accounts|search|list/.test(fullLower);
    return searching
      ? translateOr(t, "work_trace.status_searching_accounts", "Searching all accounts")
      : translateOr(t, "work_trace.status_checking_accounts", "Checking accounts");
  }

  if (
    /connector|connected_operations|plugin|marketplace|manage_mcp|mcp_server|capabilities_list|tool_search|integration/.test(
      fullLower,
    )
  ) {
    const scopeHint = firstString(input, ["scope", "target", "category", "query", "operation"]);
    if (scopeHint && /\b(?:account|accounts|konten)\b/i.test(scopeHint)) {
      return translateOr(t, "work_trace.status_searching_accounts", "Searching all accounts");
    }
    const searching =
      isSearchAction(actionLower) || /connected_operations|tool_search|capabilities_list|marketplace/.test(fullLower);
    return searching
      ? translateOr(t, "work_trace.status_searching_connectors", "Searching connectors")
      : translateOr(t, "work_trace.status_checking_connectors", "Checking connectors");
  }

  // 3. Recognized external brand / integration (Gmail, Google Calendar, Notion, Slack, GitHub, ...).
  const brand = resolveToolBrand(normalized);
  if (brand.logoUrl && brand.brandId) {
    const brandName = brand.label.split("·")[0]?.trim() || formatServiceName(brand.brandId);
    return labelForService(brandName, brand.brandId, actionLower, t);
  }

  // 4. Mail & Calendar even without a bundled brand icon.
  if (/(?:^|_)(?:mail|email|gmail|outlook|agentmail|inbox|imap|smtp)(?:$|_)/.test(fullLower)) {
    return labelForService("Mail", "gmail", actionLower, t);
  }
  if (/(?:^|_)(?:calendar|gcal|agenda|calendar_event)(?:$|_)/.test(fullLower)) {
    return labelForService("Calendar", "google_calendar", actionLower, t);
  }

  // 5. Coding agents, subagents, orchestration, threads, jobs.
  if (/await_jobs|wait_for_agent/.test(fullLower)) {
    return translateOr(t, "work_trace.status_waiting_agents", "Waiting for agents");
  }
  if (/job_stop|quest_cancel|stop_agent/.test(fullLower)) {
    return translateOr(t, "work_trace.status_stopping_agent", "Stopping agent");
  }
  if (
    /spawn_worker|spawn_subagents|spawn_agent|multi_spawn|delegate|dispatch_to|dispatch_with_review|agent_assign|agent_create|quest_post|start_agent/.test(
      fullLower,
    )
  ) {
    return translateOr(t, "work_trace.status_starting_agent", "Starting agent");
  }
  if (/agent_message|message_agent|ask_agent|agent_chat|team_thread/.test(fullLower)) {
    return translateOr(t, "work_trace.status_messaging_agent", "Messaging agent");
  }
  if (
    /job_status|agents_list|agent_get|agent_inbox|ecosystem_status|follow_thread|work_board|quests_list|quest_get|verify_delegate|coding_thread|trace_explain|board_events/.test(
      fullLower,
    )
  ) {
    return translateOr(t, "work_trace.status_checking_agents", "Checking agent status");
  }

  // 6. Web search & web browsing.
  if (/search_web|web_search|websearch|search_backends|google_search/.test(fullLower)) {
    return translateOr(t, "work_trace.status_searching_web", "Searching the web");
  }
  if (/(?:^|_)(?:fetch|download|browse|navigate|open_url|browser|takeover|web_fetch|read_url)(?:$|_)/.test(fullLower)) {
    const url = firstString(input, ["url", "href", "uri"]);
    const host = url ? safeHostTarget(url) : null;
    if (host) {
      return formatTemplate(t, "work_trace.status_checking_target", "Checking {target}", host);
    }
    return translateOr(t, "work_trace.status_checking_webpage", "Checking webpage");
  }

  // 7. External MCP server without bundled logo (e.g. "custom_crm/search_leads").
  if (hasExternalServer && serverRaw) {
    const serviceLabel = formatServiceName(serverRaw);
    if (serviceLabel && !hasRawTokenLeak(serviceLabel)) {
      return labelForService(serviceLabel, undefined, actionLower, t);
    }
  }

  // 8. Wiki / Memory / Knowledge.
  if (/wiki|memory|remember|recall|dodaios_doc|soul|society_conversation_recall/.test(fullLower)) {
    const reading = /recall|list|read|search|get/.test(actionLower);
    return reading
      ? translateOr(t, "work_trace.status_searching_memory", "Searching memory")
      : translateOr(t, "work_trace.status_updating_memory", "Updating memory");
  }

  // 9. Contacts & Calls.
  if (/call_contact|phone_call|telephony/.test(fullLower)) {
    return translateOr(t, "work_trace.status_preparing_call", "Preparing call");
  }
  if (/contact_lookup|contact_upsert|contacts/.test(fullLower)) {
    return translateOr(t, "work_trace.status_checking_contacts", "Checking contacts");
  }

  // 10. Screen, Computer Use, Verification, Skills, Artifacts, Settings, Routines.
  if (/screenshot|screen_snapshot|awareness|appshot|read_visible_ui|inspect_pointer/.test(fullLower)) {
    return translateOr(t, "work_trace.status_checking_screen", "Checking screen");
  }
  if (/computer_use|click_element|type_text|move_mouse|hotkey|switch_window/.test(fullLower)) {
    return translateOr(t, "work_trace.status_controlling_screen", "Controlling screen");
  }
  if (/verify_localhost|verify_via_curl|start_preview_server/.test(fullLower)) {
    return translateOr(t, "work_trace.status_verifying_result", "Verifying result");
  }
  if (/(?:^|_)(?:run_skill|create_skill|skill)(?:$|_)/.test(fullLower)) {
    return translateOr(t, "work_trace.status_running_skill", "Running skill");
  }
  if (/(?:^|_)(?:create_artifact|artifacts)(?:$|_)/.test(fullLower)) {
    return translateOr(t, "work_trace.status_creating_draft", "Creating draft");
  }
  if (/describe_app_settings|switch_provider|whoami|costs_summary|update_profile/.test(fullLower)) {
    return translateOr(t, "work_trace.status_checking_settings", "Checking settings");
  }
  if (/routine|standing_task/.test(fullLower)) {
    return translateOr(t, "work_trace.status_checking_routines", "Checking routines");
  }

  // 11. Local file & codebase tools.
  if (/search|grep|find|glob|lookup/.test(actionLower)) {
    const query = firstString(input, ["query", "pattern", "q", "term", "regex"]);
    if (query && isSafeSearchTarget(query)) {
      return formatTemplate(t, "work_trace.status_searching_target", "Searching {target}", clipLabel(query, 26));
    }
    return translateOr(t, "work_trace.status_searching_files", "Searching files");
  }

  if (/(?:^|_)(?:list|ls|dir|tree|list_dir|list_files|list_directory)(?:$|_)/.test(actionLower)) {
    const dir = firstString(input, ["path", "directory", "dir", "folder"]);
    const target = dir ? safeFileTarget(dir) : null;
    if (target) {
      return formatTemplate(t, "work_trace.status_browsing_target", "Scanning {target}", target);
    }
    return translateOr(t, "work_trace.status_browsing_folders", "Browsing folders");
  }

  if (/(?:^|_)(?:read|read_file|view|view_file|open|open_file|cat|get_file)(?:$|_)/.test(actionLower)) {
    const file = firstString(input, ["file_path", "path", "filename", "file"]);
    const target = file ? safeFileTarget(file) : null;
    if (target) {
      return formatTemplate(t, "work_trace.status_reading_target", "Reading {target}", target);
    }
    return translateOr(t, "work_trace.status_reading_files", "Reading files");
  }

  if (/(?:^|_)(?:edit|edit_file|patch|apply_patch|update_file|replace|str_replace|multi_edit)(?:$|_)/.test(actionLower)) {
    const file = firstString(input, ["file_path", "path", "filename", "file"]);
    const target = file ? safeFileTarget(file) : null;
    if (target) {
      return formatTemplate(t, "work_trace.status_editing_target", "Editing {target}", target);
    }
    return translateOr(t, "work_trace.status_editing_files", "Editing files");
  }

  if (/(?:^|_)(?:write|write_file|create_file|save)(?:$|_)/.test(actionLower)) {
    const file = firstString(input, ["file_path", "path", "filename", "file"]);
    const target = file ? safeFileTarget(file) : null;
    if (target) {
      return formatTemplate(t, "work_trace.status_creating_target", "Creating {target}", target);
    }
    return translateOr(t, "work_trace.status_creating_files", "Creating files");
  }

  // 12. Shell / command execution — derive intent without leaking raw shell text.
  if (/bash|shell|exec|run_command|runcommand|terminal|powershell|cmd/.test(actionLower)) {
    const cmd = firstString(input, ["command", "CommandLine", "cmd", "script"]);
    if (cmd) {
      return labelForShellCommand(cmd, t);
    }
    return translateOr(t, "work_trace.status_running_command", "Running command");
  }

  // 13. Clean short fallback summary if provided (strictly sanitized).
  const fallbackSummary = firstString(input, ["summary", "description"]);
  if (fallbackSummary && isSafeHumanSummary(fallbackSummary)) {
    return clipLabel(fallbackSummary);
  }

  // 14. Calm localized default — never leaks raw tool names or IDs.
  return translateOr(t, "work_trace.status_progress_1", "Making progress");
}

function thinkingPhase(t: Translator, phaseIndex: number, petState: PetState): LiveStatusPresentation {
  const idx = ((phaseIndex % THINK_PHASE_KEYS.length) + THINK_PHASE_KEYS.length) % THINK_PHASE_KEYS.length;
  return {
    label: translateOr(t, THINK_PHASE_KEYS[idx], THINK_PHASE_FALLBACKS[idx]),
    petState,
    motionKind: petState,
    isGenericThinking: true,
  };
}

function progressPhase(t: Translator, phaseIndex: number, petState: PetState): LiveStatusPresentation {
  const idx =
    ((phaseIndex % PROGRESS_PHASE_KEYS.length) + PROGRESS_PHASE_KEYS.length) %
    PROGRESS_PHASE_KEYS.length;
  return {
    label: translateOr(t, PROGRESS_PHASE_KEYS[idx], PROGRESS_PHASE_FALLBACKS[idx]),
    petState,
    motionKind: petState,
    isGenericThinking: true,
  };
}

/**
 * Derive both the calm localized status line and the unified Dodaios Pet
 * animation state from the currently running turn's blocks.
 */
export function resolveLiveStatus(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
  phaseIndex = 0,
  options?: ResolveLiveStatusOptions,
): LiveStatusPresentation {
  const effectiveBlocks = blocks ?? options?.turn?.blocks;
  const petState = options?.turn
    ? petStateForTurn(options.turn, options.pacedActivity)
    : petStateForBlocks(effectiveBlocks, options?.waitingOn);

  if (!effectiveBlocks || effectiveBlocks.length === 0) {
    return thinkingPhase(t, phaseIndex, petState);
  }

  // 1. Active running tool with concrete topic/domain wins.
  for (let i = effectiveBlocks.length - 1; i >= 0; i -= 1) {
    const block = effectiveBlocks[i];
    if (block.kind === "tool" && isToolRunning(block)) {
      return {
        label: labelForRunningTool(block, t),
        petState,
        motionKind: petState,
      };
    }
  }

  const last = effectiveBlocks[effectiveBlocks.length - 1];

  // 2. Actively streaming text into a bubble -> drafting status.
  //    Interim commentary bubbles (or text that stopped growing between steps) shift
  //    smoothly into progress phrases so the status never freezes on "Writing...".
  if (last.kind === "text" && last.text.trim().length > 0) {
    if (last.phase === "commentary" || options?.textSettled) {
      return progressPhase(t, phaseIndex, petState);
    }
    return {
      label: translateOr(t, "work_trace.status_drafting", "Drafting reply"),
      petState,
      motionKind: petState,
    };
  }

  const latestToolIdx = lastToolIndex(effectiveBlocks);

  // 3. Concise streamed reasoning headline emitted after the latest tool call.
  const headline = extractReasoningHeadline(effectiveBlocks, latestToolIdx);
  if (headline) {
    return {
      label: headline,
      petState,
      motionKind: petState,
    };
  }

  // 4. Recovering right after a failed tool call.
  if (last.kind === "tool" && last.isError) {
    return {
      label: translateOr(t, "work_trace.status_recovering", "Trying another way"),
      petState,
      motionKind: petState,
    };
  }

  // 5. After at least one tool has already completed, show calm progress phrases ("Kommt voran").
  if (latestToolIdx >= 0) {
    return progressPhase(t, phaseIndex, petState);
  }

  // 6. Initial thinking phase: rotate calmly through natural localized phrases.
  return thinkingPhase(t, phaseIndex, petState);
}

/** Convenience wrapper returning just the localized status string. */
export function resolveLiveStatusLabel(
  blocks: readonly TurnBlock[] | undefined,
  t: Translator,
  phaseIndex = 0,
  options?: ResolveLiveStatusOptions,
): string {
  return resolveLiveStatus(blocks, t, phaseIndex, options).label;
}

/** Resolve the working-act choreography cue for the currently active turn blocks. */
export function resolveWorkCue(
  blocks: readonly TurnBlock[] | undefined,
  motionKind: ActivityMotionKind,
): WorkActivityCue {
  if (motionKind === "talking") return "talking";
  if (motionKind === "error") return "error";
  if (blocks) {
    for (let i = blocks.length - 1; i >= 0; i -= 1) {
      const block = blocks[i];
      if (block.kind === "tool" && isToolRunning(block)) {
        return workCueForToolName(block.name || "");
      }
    }
  }
  if (motionKind === "searching") return "searching";
  if (motionKind === "thinking") return "thinking";
  return "coding";
}

function WorkingStatusPet({
  petState,
  workCue,
}: {
  petState: PetState;
  workCue: WorkActivityCue;
}) {
  const client = useContext(QueryClientContext);
  if (!client) {
    return <PetMark size={48} state={petState} />;
  }
  return <WorkingStatusPetWithActs petState={petState} workCue={workCue} />;
}

function WorkingStatusPetWithActs({
  petState,
  workCue,
}: {
  petState: PetState;
  workCue: WorkActivityCue;
}) {
  const pet = useActivePet();
  const active = petState === "working" || petState === "thinking" || petState === "searching";
  const { act, onActComplete } = useWorkingAct(pet, active, workCue);
  return <PetMark size={48} state={petState} act={act} onActComplete={onActComplete} />;
}

const MAX_WAITING_NAMES_CHARS = 96;
const MAX_SINGLE_AGENT_NAME_CHARS = 48;

/**
 * Format the aggregated "Waiting for agents (N): ..." status line across all
 * active waited-on agents (main turns, parked waits, and parallel side threads).
 */
export function formatWaitingForAgents(agents: readonly WaitingAgent[]): string {
  const count = agents.length;
  const names = agents.map((a) => a.name.trim()).filter(Boolean);
  if (names.length === 0) {
    return `Waiting for agents (${count})`;
  }
  if (names.length === 1) {
    return `Waiting for agents (1): ${clipLabel(names[0], MAX_SINGLE_AGENT_NAME_CHARS)}`;
  }
  const shown: string[] = [];
  let used = 0;
  for (let i = 0; i < names.length; i += 1) {
    const clipped = clipLabel(names[i], MAX_SINGLE_AGENT_NAME_CHARS);
    const sep = shown.length > 0 ? 2 : 0;
    if (shown.length > 0 && used + sep + clipped.length > MAX_WAITING_NAMES_CHARS) {
      const remaining = names.length - shown.length;
      return `Waiting for agents (${count}): ${shown.join(", ")} +${remaining} more`;
    }
    shown.push(clipped);
    used += sep + clipped.length;
  }
  return `Waiting for agents (${count}): ${shown.join(", ")}`;
}

export interface DodaiosWorkingStatusProps {
  /** Ordered blocks of the currently running turn. */
  blocks?: readonly TurnBlock[];
  /** Aggregated delegated agents currently being waited on across the chat. */
  waitingAgents?: readonly WaitingAgent[];
  /** Full turn item when available, for exact parity with the side-panel header pet. */
  turn?: TurnItem;
  /** Explicit override label (e.g. while awaiting turn start). */
  label?: string;
  className?: string;
  testId?: string;
}

/**
 * Single-line live working indicator for Dodaios Chat:
 * bare, pixel-crisp 48px animated Dodaios Pet on the left (no circular frame) +
 * smooth shimmering, context-aware activity label with gentle crossfade transitions.
 */
export const DodaiosWorkingStatus = memo(function DodaiosWorkingStatus({
  blocks,
  waitingAgents,
  turn,
  label,
  className,
  testId = "dodaios-working-status",
}: DodaiosWorkingStatusProps) {
  const t = useT();
  const [phaseIndex, setPhaseIndex] = useState(0);
  const [textSettled, setTextSettled] = useState(false);

  const rawActivity = useMemo(
    () => (turn && turn.status === "running" ? activityOf(turn) : null),
    [turn],
  );
  const pacedActivity = usePacedActivity(rawActivity);

  const effectiveBlocks = blocks ?? turn?.blocks;
  const trailingTextSig = useMemo(() => {
    if (!effectiveBlocks || effectiveBlocks.length === 0) return "";
    const last = effectiveBlocks[effectiveBlocks.length - 1];
    if (last.kind === "text" && last.text.trim().length > 0 && last.phase !== "commentary") {
      return `${last.id}:${last.text.length}`;
    }
    return "";
  }, [effectiveBlocks]);

  useEffect(() => {
    setTextSettled(false);
    if (!trailingTextSig) return;
    const timer = window.setTimeout(() => {
      setTextSettled(true);
    }, TEXT_SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [trailingTextSig]);

  const status = useMemo(() => {
    const resolved = resolveLiveStatus(blocks, t, phaseIndex, {
      turn,
      pacedActivity: turn ? pacedActivity : undefined,
      textSettled,
    });
    if (label && label.trim()) {
      const trimmed = label.trim();
      const petState =
        resolved.petState === "thinking" && isWaitingForAgentsText(trimmed)
          ? "working"
          : resolved.petState;
      return { ...resolved, label: trimmed, petState, motionKind: petState, isGenericThinking: false };
    }
    if (waitingAgents && waitingAgents.length > 0) {
      const waitingPet = petStateForBlocks(
        blocks,
        waitingAgents.map((a) => a.name || a.id),
      );
      return {
        label: formatWaitingForAgents(waitingAgents),
        petState: waitingPet,
        motionKind: waitingPet,
        isGenericThinking: false,
      };
    }
    return resolved;
  }, [blocks, label, waitingAgents, pacedActivity, phaseIndex, textSettled, t, turn]);

  const workCue = useMemo(
    () => resolveWorkCue(effectiveBlocks, status.motionKind),
    [effectiveBlocks, status.motionKind],
  );

  useEffect(() => {
    if (!status.isGenericThinking) return;
    const timer = window.setInterval(() => {
      setPhaseIndex((prev) => (prev + 1) % THINK_PHASE_KEYS.length);
    }, PHASE_CYCLE_MS);
    return () => window.clearInterval(timer);
  }, [status.isGenericThinking]);

  // Smooth crossfade: briefly fade out the previous label while the new label enters.
  const prevLabelRef = useRef(status.label);
  const exitSeqRef = useRef(0);
  const [exiting, setExiting] = useState<{ text: string; seq: number } | null>(null);

  useEffect(() => {
    const prev = prevLabelRef.current;
    if (prev === status.label) return;
    prevLabelRef.current = status.label;
    exitSeqRef.current += 1;
    setExiting({ text: prev, seq: exitSeqRef.current });
    const timer = window.setTimeout(() => {
      setExiting(null);
    }, LABEL_EXIT_MS);
    return () => window.clearTimeout(timer);
  }, [status.label]);

  return (
    <div
      role="status"
      aria-live="polite"
      data-testid={testId}
      data-activity-kind={status.motionKind}
      className={cn("dodaios-working-status", className)}
    >
      <span
        className="dodaios-working-pet"
        data-activity-kind={status.motionKind}
        aria-hidden
      >
        <WorkingStatusPet petState={status.petState} workCue={workCue} />
      </span>
      <span className="dodaios-status-label-slot">
        {exiting && (
          <span
            key={`exit-${exiting.seq}`}
            aria-hidden="true"
            className="dodaios-status-shimmer dodaios-status-exit"
          >
            {exiting.text}
          </span>
        )}
        <span
          key={status.label}
          className="dodaios-status-shimmer dodaios-status-enter"
          data-testid="dodaios-working-label"
        >
          {status.label}
        </span>
      </span>
    </div>
  );
});
