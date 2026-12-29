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
  version?: string | null;
  install_command?: string | null;
  kind?: string;
  custom?: boolean;
  logo_url?: string;
}

export interface RawCatalogProvider {
  id?: string;
  label?: string;
  family?: string;
  runner?: string;
  agent?: string;
  cli_installed?: boolean | null;
  signed_in?: boolean;
  keyless?: boolean;
  api_key_set?: boolean;
  harness_agent?: string;
}

export interface DiscoveredCli {
  agent: string;
  label: string;
  installed: boolean;
  version?: string | null;
  installCommand: string | null;
  signedIn?: boolean;
  custom: boolean;
  logoUrl?: string;
  family?: string;
}

/** Single-source readiness state shared across all discovered coding CLIs. */
export type CliConnectionState =
  | "checking"
  | "ready"
  | "needs_login"
  | "unverified"
  | "not_installed";

/**
 * Derive one honest readiness state for any discovered coding CLI:
 *   - `ready`: installed AND login/key confirmed (`signedIn === true`)
 *   - `needs_login`: installed AND confirmed signed out / missing key (`signedIn === false`)
 *   - `unverified`: installed AND login cannot be verified without invoking the CLI (`signedIn === undefined`)
 *   - `not_installed`: binary not found
 */
export function cliConnectionState(
  cli: Pick<DiscoveredCli, "installed" | "signedIn">,
): Exclude<CliConnectionState, "checking"> {
  if (!cli.installed) return "not_installed";
  if (cli.signedIn === true) return "ready";
  if (cli.signedIn === false) return "needs_login";
  return "unverified";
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
      version: typeof entry.version === "string" && entry.version.trim() ? entry.version.trim() : null,
      installCommand: entry.install_command ?? null,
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
        signedIn: row.signed_in ?? existing.signedIn,
        family: row.family || existing.family,
      });
    } else {
      byAgent.set(agent, {
        agent,
        label: row.label?.trim() || agent,
        installed: row.cli_installed === true,
        version: null,
        installCommand: null,
        signedIn: row.signed_in,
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
