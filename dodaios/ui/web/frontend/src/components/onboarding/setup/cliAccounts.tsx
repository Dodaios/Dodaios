/** Version, plan and every signed-in account of a coding CLI, for its row in the setup window. */
import { Loader2, Plus } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import {
  addFoundLogin,
  fetchAgentAccounts,
  fetchFoundLogins,
  type AccountPlatformGroup,
  type AgentAccount,
} from "@/lib/agentAccountsApi";

export interface CliFacts {
  version?: string;
  /** The accounts Dodaios can use, the CLI's own login first. */
  accounts: AgentAccount[];
  /** Signed in on this computer in a folder of their own, not added yet. */
  found: AgentAccount[];
}

const NO_FACTS: CliFacts = { accounts: [], found: [] };

function quiet<T>(read: Promise<T>, fallback: T): Promise<T> {
  return read.catch((e: unknown) => {
    // The rows stand without these facts; they never hold up setup.
    console.info("setup: could not read", e);
    return fallback;
  });
}

async function fetchVersions(): Promise<Record<string, string>> {
  const res = await fetch("/api/agentic-ide/agents/versions", { cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as Record<string, string>;
}

/**
 * What the rows add to the login state. Read after the rows are on screen, and
 * again whenever `signedIn` (the CLIs that are ready) changes.
 */
export function useCliFacts(signedIn: string, onAdded: (agent: string) => void) {
  const [versions, setVersions] = useState<Record<string, string>>({});
  const [groups, setGroups] = useState<AccountPlatformGroup[]>([]);
  const [found, setFound] = useState<AgentAccount[]>([]);

  useEffect(() => {
    let active = true;
    void quiet(fetchVersions(), {}).then((v) => active && setVersions(v));
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    void Promise.all([
      quiet(fetchAgentAccounts(), { platforms: [] }),
      quiet(fetchFoundLogins(), []),
    ]).then(([accounts, logins]) => {
      if (!active) return;
      setGroups(accounts.platforms ?? []);
      setFound(logins);
    });
    return () => { active = false; };
  }, [signedIn]);

  const add = useCallback(async (login: AgentAccount) => {
    const { platforms } = await addFoundLogin(login);
    setGroups(platforms);
    setFound((all) => all.filter((l) => l.config_dir !== login.config_dir));
    onAdded(login.platform);
  }, [onAdded]);

  const of = useCallback((agent: string): CliFacts => {
    const accounts = (groups.find((g) => g.platform === agent)?.accounts ?? []).filter((a) => a.connected);
    const mine = found.filter((l) => l.platform === agent);
    const version = versions[agent];
    return version || accounts.length || mine.length ? { version, accounts, found: mine } : NO_FACTS;
  }, [versions, groups, found]);

  return { of, add };
}

/** The version beside a CLI's name; nothing while it is unknown. */
export function CliVersion({ version }: { version?: string }) {
  if (!version) return null;
  return (
    <span className="ml-2 text-xs font-normal tabular-nums text-muted-foreground" data-testid="setup-cli-version">
      {/^\d/.test(version) ? `v${version}` : version}
    </span>
  );
}

/** The account the row itself names: the CLI's own login, or the one with that address. */
export function mainAccount(accounts: readonly AgentAccount[], email?: string | null): AgentAccount | undefined {
  return accounts.find((a) => a.builtin) ?? accounts.find((a) => email && a.email === email);
}

function accountName(account: AgentAccount): string {
  return [account.email || account.label, account.plan].filter(Boolean).join(" · ");
}

/** The accounts beyond the one the row names, and the ones that wait to be added. */
export function AccountLines({
  accounts,
  found,
  onAdd,
}: {
  accounts: readonly AgentAccount[];
  found: readonly AgentAccount[];
  onAdd: (login: AgentAccount) => Promise<void>;
}) {
  const t = useT();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  if (accounts.length === 0 && found.length === 0) return null;

  async function add(login: AgentAccount) {
    setBusy(login.config_dir);
    setError("");
    try {
      await onAdd(login);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  return (
    <ul className="space-y-1.5 border-t border-border/70 py-2.5 pl-12 pr-4 text-xs" data-testid="setup-accounts">
      {accounts.map((account) => (
        <li key={account.id} className="truncate text-foreground" data-testid="setup-account">
          {accountName(account)}
        </li>
      ))}
      {found.map((login) => (
        <li key={login.config_dir} className="flex items-center gap-3" data-testid="setup-found-login">
          <div className="min-w-0 flex-1">
            <p className="truncate text-foreground">{accountName(login)}</p>
            <p className="text-muted-foreground">{t("first_run.connect.found_login")}</p>
          </div>
          <Button
            size="sm"
            variant="outline"
            disabled={busy !== ""}
            title={login.config_dir}
            onClick={() => void add(login)}
            data-testid="setup-found-login-add"
          >
            {busy === login.config_dir ? <Loader2 aria-hidden className="animate-spin" /> : <Plus aria-hidden />}
            {t("first_run.connect.add_login")}
          </Button>
        </li>
      ))}
      {error && <li role="alert" className="text-destructive">{error}</li>}
    </ul>
  );
}
