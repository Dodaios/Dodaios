/**
 * Partition map for the top-level locale catalogs (`locales/{en,de,es,pt,zh}.json`).
 *
 * Shared between `vite.config.ts` (build-time virtual module slicing) and
 * `src/i18n/index.ts` (runtime on-demand loading) so the two can never drift.
 *
 * Only `core` rides in the startup entry bundle (~62 KB EN / ~70 KB DE instead
 * of ~490 KB EN / ~536 KB DE). Every other top-level namespace is sliced into
 * a topic-scoped lazy chunk that loads on demand for the active language only.
 */

export type DeferredLocalePartition =
  | "ide"
  | "settings"
  | "extensions"
  | "workspace"
  | "misc";

export type LocalePartition = "core" | DeferredLocalePartition;

export const DEFERRED_LOCALE_PARTITIONS: readonly DeferredLocalePartition[] = [
  "ide",
  "settings",
  "extensions",
  "workspace",
  "misc",
];

/**
 * Top-level namespaces needed by the startup shell, authentication gate,
 * navigation chrome, error boundaries, and front-page assistant chat.
 */
export const CORE_LOCALE_NAMESPACES: ReadonlySet<string> = new Set([
  "agent_chat",
  "assistant_chat",
  "assistant_view",
  "auth_gate",
  "chat_links",
  "chat_media",
  "chat_tools",
  "chats_view",
  "cli_connect_poller",
  "common",
  "connect_card",
  "credential_card",
  "edit_menu",
  "file_toast",
  "home",
  "input_isolation",
  "jarvis_dock",
  "login_card",
  "mission_tool_approvals",
  "nav",
  "notify",
  "permissions",
  "question_card",
  "quick_switch",
  "rail_notice",
  "rituals",
  "self_build_badge",
  "shell_errors",
  "shell_events",
  "shell_labels",
  "shell_sections",
  "sidebar",
  "slash",
  "standing",
  "thinking",
  "thread_turn",
  "tiling",
  "topbar",
  "trust",
  "view_error_boundary",
  "view_loading",
  "voice_state",
  "work_trace",
]);

const IDE_PREFIXES = [
  "ide_",
  "agentic_",
  "workspace_",
  "code_editor",
  "team_threads",
  "pane_",
  "plan_review",
  "trace_report",
  "agent_browser",
];

const SETTINGS_PREFIXES = [
  "settings_",
  "profile_",
  "languages_",
  "taskbar_",
  "shortcuts_",
  "costs_",
  "pets",
  "designs",
  "mobile",
  "onboarding",
  "notifications",
  "phone",
  "socials",
  "feedback",
];

const EXTENSIONS_PREFIXES = [
  "apikeys_",
  "plugins_",
  "skills_",
  "mcps_",
  "clis_",
  "custom_apis",
  "custom_cli",
  "marketplace",
  "subagents_",
  "providers",
  "telephony",
  "local_models",
];

const WORKSPACE_PREFIXES = [
  "society",
  "agent_create",
  "nodes",
  "visualization",
  "appshots",
  "board_",
  "tasks_",
  "run_",
  "docs_",
  "deck",
  "session_",
  "sessions_",
  "outputs_",
  "reports",
  "wiki_",
  "memory",
  "live",
  "action_card",
  "action_links",
  "jarvisx",
];

function matchesAnyPrefix(ns: string, prefixes: readonly string[]): boolean {
  for (const prefix of prefixes) {
    if (ns === prefix || ns.startsWith(prefix)) return true;
  }
  return false;
}

/** Deterministically maps every top-level namespace in `<lang>.json` to one partition. */
export function classifyLocaleNamespace(namespace: string): LocalePartition {
  if (CORE_LOCALE_NAMESPACES.has(namespace)) return "core";
  if (matchesAnyPrefix(namespace, IDE_PREFIXES)) return "ide";
  if (matchesAnyPrefix(namespace, SETTINGS_PREFIXES)) return "settings";
  if (matchesAnyPrefix(namespace, EXTENSIONS_PREFIXES)) return "extensions";
  if (matchesAnyPrefix(namespace, WORKSPACE_PREFIXES)) return "workspace";
  return "misc";
}
