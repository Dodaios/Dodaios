/**
 * Generic coding-CLI detection and grouping for first-run setup.
 *
 * Combines `/api/agentic-ide/agents?quick=true` (all built-in and custom coding
 * CLIs plus OS-specific `install_command`) and `/api/agent-chat/catalog?surface=agent`
 * generically without branching on any single CLI name (runner-parity).
 */

export interface RawDetectedAgent {
  name?: string;
  display_name?: string;
  installed?: boolean;
  install_command?: string | null;
  kind?: string;
  custom?: boolean;
  logo_url?: string;
  login?: "" | CliLogin;
  login_command?: string;
  key_slot?: string;
}

export interface RawCatalogProvider {
  id?: string;
  label?: string;
  family?: string;
  runner?: string;
  agent?: string;
  cli_installed?: boolean | null;
  keyless?: boolean;
  api_key_set?: boolean;
  harness_agent?: string;
}

/** What the backend can tell about a CLI's login (`login_state` in `default_selection.py`). */
export type CliLogin = "ready" | "needs_login" | "unverified";

/**
 * The one state a coding CLI has on this screen, whichever CLI it is. Only
 * `ready` is shown as ready: `unverified` keeps its login to itself, so it can
 * be chosen but is never promised to work.
 */
export type CliState = "checking" | "not_installed" | CliLogin;

export interface DiscoveredCli {
  agent: string;
  label: string;
  installed: boolean;
  installCommand: string | null;
  login: CliLogin;
  /** What signs it in when typed into a terminal; "" = nothing to type. */
  loginCommand: string;
  /** The secret slot of the API key it signs in with; "" = its own login. */
  keySlot: string;
  custom: boolean;
  logoUrl?: string;
  family?: string;
}

/**
 * The state of one CLI. `account` is the answer of its own account check, for
 * the CLIs that have one: it asked the CLI itself, so it outranks the registry.
 */
export function cliState(
  cli: Pick<DiscoveredCli, "installed" | "login"> | undefined,
  account?: { checking: boolean; connected: boolean; installed?: boolean },
): CliState {
  if (account?.connected || (cli?.installed && cli.login === "ready")) return "ready";
  if (account?.checking) return "checking";
  if (!(account?.installed ?? cli?.installed)) return "not_installed";
  return account ? "needs_login" : (cli?.login ?? "unverified");
}

export interface OllamaProbeState {
  ready: boolean;
  label: string | null;
}

/**
 * Merge coding CLI records from the workspace agents endpoint and the
 * agent-chat catalog into one ordered, deduplicated list keyed by `agent`.
 * Plain shell rows and Ollama-harness wrapper rows are excluded generically.
 */
export function mergeDiscoveredClis(
  agents: readonly RawDetectedAgent[],
  catalogProviders: readonly RawCatalogProvider[],
): DiscoveredCli[] {
  const byAgent = new Map<string, DiscoveredCli>();

  for (const entry of agents) {
    const name = typeof entry.name === "string" ? entry.name.trim() : "";
    if (!name || entry.kind === "shell") continue;
    byAgent.set(name, {
      agent: name,
      label: entry.display_name?.trim() || name,
      installed: Boolean(entry.installed),
      installCommand: entry.install_command ?? null,
      // An older backend says nothing about logins: nothing is known then.
      login: entry.login || "unverified",
      loginCommand: entry.login_command ?? "",
      keySlot: entry.key_slot ?? "",
      custom: Boolean(entry.custom),
      logoUrl: entry.logo_url || undefined,
    });
  }

  for (const row of catalogProviders) {
    const agent = typeof row.agent === "string" ? row.agent.trim() : "";
    if (!agent || row.harness_agent) continue;
    const existing = byAgent.get(agent);
    if (existing) {
      byAgent.set(agent, {
        ...existing,
        installed: existing.installed || row.cli_installed === true,
        family: row.family || existing.family,
      });
    } else {
      byAgent.set(agent, {
        agent,
        label: row.label?.trim() || agent,
        installed: row.cli_installed === true,
        installCommand: null,
        login: "unverified",
        loginCommand: "",
        keySlot: "",
        custom: row.family === "custom",
        family: row.family || undefined,
      });
    }
  }

  return [...byAgent.values()];
}

export async function fetchDiscoveredEnvironment(): Promise<{
  clis: DiscoveredCli[];
  ollama: OllamaProbeState;
}> {
  const readJson = async <T,>(url: string): Promise<T | null> => {
    try {
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return null;
      return (await res.json()) as T;
    } catch {
      return null;
    }
  };

  const [agentsBody, catalogBody, quickstartBody] = await Promise.all([
    readJson<{ agents?: RawDetectedAgent[] }>("/api/agentic-ide/agents?quick=true"),
    readJson<{ providers?: RawCatalogProvider[] }>("/api/agent-chat/catalog?surface=agent"),
    readJson<{ server_reachable?: boolean; installed?: boolean; label?: string }>(
      "/api/providers/ollama/local-models/quickstart",
    ),
  ]);

  const agents = Array.isArray(agentsBody?.agents) ? agentsBody.agents : [];
  const providers = Array.isArray(catalogBody?.providers) ? catalogBody.providers : [];
  const ollamaReady = Boolean(quickstartBody?.server_reachable === true && quickstartBody?.installed === true);

  return {
    clis: mergeDiscoveredClis(agents, providers),
    ollama: {
      ready: ollamaReady,
      label: ollamaReady && typeof quickstartBody?.label === "string" && quickstartBody.label.trim()
        ? quickstartBody.label.trim()
        : null,
    },
  };
}
