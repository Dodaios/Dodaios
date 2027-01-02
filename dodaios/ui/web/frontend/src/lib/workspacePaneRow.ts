import type { PaneActivity } from "./agenticIdeApi";
import type { CliVoice, VoiceCall } from "./cliVoiceApi";

/**
 * One coding session running in a workspace — a line, not a workspace state.
 *
 * The rows behind the chat sidebar's session list. Every open workspace is in
 * here, not only the tab at the front: a workspace in a background tab keeps
 * running its agents, and a list that skipped it would tell someone with three
 * tabs open that two of them are empty.
 */
export interface WorkspacePaneRow {
  /** The workspace tab this pane belongs to. */
  workspace_id: string;
  workspace_name: string;
  /** Its project folder — what the sidebar groups by. */
  folder: string;
  /** Is that workspace the one at the front right now? */
  workspace_active: boolean;
  /** The call-sign (T1, or a name the user gave it) — reusable after a close. */
  key: string;
  /** The pane's own lifetime id: stable where the call-sign is not. */
  history_id: string;
  name: string;
  agent: string;
  display_name: string;
  accepts_prompts: boolean;
  status: "pending" | "live" | "exited" | "error";
  exit_code: number | null;
  /** Working, waiting, asking… — the same reading the grid's badge shows. */
  activity: PaneActivity;
  activity_since: number;
  /** Has anything ever been asked of this pane? Separates "done" from "idle". */
  worked: boolean;
  /** What its agent waits for while it neither works nor is done. Absent on an older backend. */
  waiting_on?: string[];
  started_at: number | null;
  last_output_at: number | null;
  /** The opening of the last prompt — a terminal's closest thing to a title. */
  last_prompt: string;
  last_prompt_at: number | null;
  /**
   * The pane's title — pinned, model-written, read off the screen by its grid
   * header, the last prompt sent, or the message that opened the CLI's own
   * conversation, in that order. Empty only for a pane asked nothing anywhere;
   * see `sessionTitle` for what a list shows then.
   */
  recap: string;
  has_resume: boolean;
  /** The CLI's own voice mode, or null when it has none. Absent on an older backend. */
  cli_voice?: CliVoice | null;
  /** The thread whose conversation this pane carries on; "" for an ordinary pane. */
  thread_id?: string;
  /** What the call in this pane does now, for a pane that carries on a thread. */
  voice_call?: VoiceCall | null;
  /** Can this pane's conversation be opened as a page? */
  readable: boolean;
  account: string | null;
  account_label: string | null;
  /**
   * Hidden from the chat-mode session list. The pane itself keeps running —
   * archive is a list filter, not a close. The grid still draws it.
   */
  archived: boolean;
}
