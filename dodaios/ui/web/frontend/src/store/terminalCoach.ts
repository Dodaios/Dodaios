/**
 * What the terminal is asked to run, and the coach that stays beside it during a
 * CLI login. Types only; the state itself lives in the event store.
 */

export interface PendingTerminalCommand {
  command: string;
  shell: string;
  label: string;          // e.g. "Install GitHub CLI" — rendered as a banner in the terminal
}

/**
 * Companion overlay to the terminal session during CLI-connect flows.
 *
 * Independent of pendingTerminalCommand, because the coach stays active for
 * the entire login duration (the command is only injected once, but the coach
 * polls until auth.status == "connected").
 */
export interface CliConnectCoach {
  cliName: string;                    // API name, for polling: /api/clis/{cliName}/check
  displayName: string;                // e.g. "GitHub CLI"
  authMode: "oauth_cli" | "api_key" | "config_file" | "none";
  loginCommand: string;               // shell-ready, e.g. "gh auth login"
  statusCommand: string | null;       // e.g. "gh auth status" — optional, for a manual recheck
}
