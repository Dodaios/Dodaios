// Catalog and provider capability shapes returned by `/api/agent-chat/catalog`
// (mirrors dodaios/ui/web/agent_chat_routes/catalog.py).
import type { CloudCapability } from "./agentCloudApi";
import type { CuratedModel } from "@/lib/curatedModel";

export interface PermissionModeOption {
  id: string;
  label: string;
  description: string;
}

export interface ContextHandoverCapability {
  supported: boolean;
  mode: "full" | "compact";
  max_tokens: number;
}

export interface ContextWindowCapability {
  supported: boolean;
  breakdown: boolean;
  source: "stream_and_record" | "stream" | "none";
}

export interface ThreadForkCapability {
  supported: boolean;
  mode: "replay" | "transcript";
  native: boolean;
  at_turn: boolean;
}

export interface SubagentCapability {
  runner?: string;
  supported: boolean;
  mode: "stream_and_disk" | "stream" | "call_only" | "none";
  live_steps: boolean;
  disk_discovery: boolean;
  workflows: string[];
  max_depth: number | null;
  limits?: string;
  reason?: string;
}

export interface AgentChatProvider {
  id: string;
  label: string;
  /** Brand family for ProviderLogo. */
  family: string;
  /**
   * Which runner answers on this machine: "api" / "brain", or a vendor CLI —
   * "claude-cli" | "codex-cli" | "agy-cli" | "grok-cli" | "opencode-cli" |
   * "kimi-cli" | "glm-cli" | "dsh-cli" | "cursor-cli" | "devin-cli"
   * (dodaios/agent_chat/runner_cli.py).
   */
  runner: string;
  speed_picker?: boolean;
  models_source: "live" | "curated";
  curated_models: CuratedModel[];
  /** "" = the runner's own default. */
  default_model: string;
  keyless: boolean;
  /** Credential presence for an API seat without an Agents status row. */
  api_key_set?: boolean;
  native_resume: boolean;
  /** Ascending ladder; "" means "provider default". */
  effort_levels: string[];
  default_effort: string;
  /** The ladder this provider's runner offers; a "plan" entry powers the Build | Plan switch. */
  permission_modes: PermissionModeOption[];
  default_permission_mode: string;
  /** null for the API runner; else whether the vendor binary is on PATH. */
  cli_installed: boolean | null;
  /** Whether this CLI has a login. Absent when the app cannot tell. */
  signed_in?: boolean;
  /**
   * The Agentic IDE's registry key for the CLI this row runs ("claude",
   * "opencode", "glm", …) — "" on an API row, absent on an older backend.
   * The mark the row wears is that entry's (`AgentMark`), so the chat's
   * picker and the IDE's pane picker draw one CLI the same way.
   */
  agent?: string;
  harness?: string;
  harness_agent?: string;
  default_harness?: boolean;
  model_source_id?: string;
  /** The provider id of the product this CLI was merged into; "" or absent = still current. */
  successor?: string;
  /**
   * The characters that open the composer's typeahead on this seat — a
   * subset of "/", "@", "$" decided by the runner (dodaios/agent_chat/typeahead.py).
   * Absent on an older backend: then nothing opens.
   */
  typeahead?: string[];
  /**
   * Whether this runner writes sub-agent transcripts on disk that the thread
   * polls via `/sessions/{id}/subagents`.
   */
  subagent_discovery?: boolean;
  /** Shared sub-agent tracking capability contract for this runner. */
  subagent_capability?: SubagentCapability;
  /** Underlying CLI runner id when a dual row currently resolves to the API fallback. */
  cli_runner?: string;
  /** Sub-agent capability of the underlying CLI runner on a dual CLI/API row. */
  cli_subagent_capability?: SubagentCapability;
  /** Subscription-backed cloud execution mode for this runner, or null. */
  cloud?: CloudCapability | null;
  /** Portable context-handover capability for this runner. */
  context_handover?: ContextHandoverCapability;
  /** Context-window telemetry capability for this runner (live/record + optional breakdown). */
  context_window?: ContextWindowCapability;
  /** Thread forking capability for this runner (role messages or a quoted transcript). */
  thread_fork?: ThreadForkCapability | null;
  /**
   * The agents' surface only (`surface=society`): whether the API Keys page
   * has this provider on for the agents. Absent elsewhere and on an older
   * backend: on.
   */
  enabled?: boolean;
  /**
   * The models the API Keys page hid for this provider, on every surface;
   * every model picker leaves them out (`offeredModels`). Absent on an older
   * backend: nothing hidden.
   */
  hidden_models?: string[];
}
