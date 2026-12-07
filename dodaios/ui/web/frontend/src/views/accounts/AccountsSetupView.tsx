import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Chrome,
  KeyRound,
  Loader2,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  UserPlus,
  Wand2,
} from "lucide-react";
import { BrandedSelect } from "@/components/ui/select";
import {
  bindAccountCharacter,
  bindAccountChromeProfile,
  bindAgentAccount,
  disconnectAccountService,
  discoverChromeProfiles,
  fetchAccounts,
  fetchAgentAccountContext,
  registerAccountCustomService,
  startAccountServiceConnect,
  verifyAccountService,
  type AccountServiceSpec,
  type ApprovedAccount,
  type ChromeProfileMetadata,
  type WizardSummary,
} from "@/lib/accountsApi";
import { openExternalUrl } from "@/lib/openExternal";
import { AccountStatusBadge } from "./StatusBadge";
import { AccountsSetupWizard } from "./AccountsSetupWizard";

interface SocietyAgentRow {
  agent_id: string;
  name: string;
  title?: string;
}

export function AccountsSetupView() {
  const [accounts, setAccounts] = useState<ApprovedAccount[]>([]);
  const [catalog, setCatalog] = useState<AccountServiceSpec[]>([]);
  const [summary, setSummary] = useState<WizardSummary | null>(null);
  const [chromeProfiles, setChromeProfiles] = useState<ChromeProfileMetadata[]>([]);
  const [agents, setAgents] = useState<SocietyAgentRow[]>([]);
  const [agentBindings, setAgentBindings] = useState<Record<string, string>>({});
  const [wizardOpen, setWizardOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [customTarget, setCustomTarget] = useState<string | null>(null);
  const [customLabel, setCustomLabel] = useState("");
  const [customUrl, setCustomUrl] = useState("");
  const [customMethod, setCustomMethod] = useState<"custom_connector" | "browser_session">("custom_connector");
  const [newCharName, setNewCharName] = useState("");
  const [newCharTitle, setNewCharTitle] = useState("");
  const [connectCodes, setConnectCodes] = useState<Record<string, string>>({});

  const refreshAll = useCallback(async (preserveError = false) => {
    if (!preserveError) setError(null);
    try {
      const [acctData, chromeResult, rosterRes] = await Promise.all([
        fetchAccounts(),
        discoverChromeProfiles(false).catch(() => ({ available: false, metadata_only: true, profiles: [] as ChromeProfileMetadata[] })),
        fetch("/api/society/agents").then((r) => (r.ok ? r.json() : { agents: [] })).catch(() => ({ agents: [] })),
      ]);
      const roster: SocietyAgentRow[] = Array.isArray(rosterRes.agents) ? rosterRes.agents : [];
      setAccounts(acctData.accounts);
      setCatalog(acctData.service_catalog);
      setSummary(acctData.summary);
      setChromeProfiles(chromeResult.profiles);
      setAgents(roster);
      if (roster.length > 0) {
        const ctxEntries = await Promise.all(
          roster.map(async (ag) => {
            try {
              const ctx = await fetchAgentAccountContext(ag.agent_id);
              return [ag.agent_id, ctx.account_id ?? ""] as const;
            } catch {
              const fallback = acctData.accounts.find((a) => a.character_id === ag.agent_id);
              return [ag.agent_id, fallback?.id ?? ""] as const;
            }
          }),
        );
        setAgentBindings(Object.fromEntries(ctxEntries));
      } else {
        setAgentBindings({});
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    if (wizardOpen) return;
    const hasWaiting = accounts.some((acct) =>
      Object.values(acct.services).some(
        (svc) =>
          svc.status === "waiting_for_sign_in" ||
          svc.status === "connected_awaiting_verification",
      ),
    );
    if (!hasWaiting) return;
    const timer = window.setInterval(() => void refreshAll(true), 2500);
    return () => window.clearInterval(timer);
  }, [accounts, wizardOpen, refreshAll]);

  const mismatchList = useMemo(() => {
    const items: Array<{
      accountId: string;
      serviceId: string;
      label: string;
      expected: string;
      verified: string;
      message?: string | null;
    }> = [];
    for (const acct of accounts) {
      for (const svc of Object.values(acct.services)) {
        if (svc.identity_mismatch) {
          items.push({
            accountId: acct.id,
            serviceId: svc.service_id,
            label: svc.label,
            expected: svc.expected_email || acct.email,
            verified: svc.verified_email || "different account",
            message: svc.mismatch_message,
          });
        }
      }
    }
    return items;
  }, [accounts]);

  async function runAction(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await refreshAll(true);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handleConnect(accountId: string, serviceId: string) {
    setError(null);
    const key = `${accountId}:${serviceId}`;
    try {
      const res = await startAccountServiceConnect(accountId, serviceId, true);
      if (res.user_code) {
        const userCode = res.user_code;
        setConnectCodes((prev) => ({ ...prev, [key]: userCode }));
      }
      if (res.open_url && !res.opened_by_server) await openExternalUrl(res.open_url);
      if (!res.ok) {
        setError(res.error || res.state?.last_error || "Connection could not be started.");
        await refreshAll(true);
        return;
      }
      await refreshAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handleCreateCharacter(bindToAccountId?: string) {
    const name = newCharName.trim();
    if (!name) return;
    setError(null);
    try {
      const res = await fetch("/api/society/agents", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          title: newCharTitle.trim() || "Account Specialist",
          description: `Isolated character specialist for ${name}.`,
        }),
      });
      if (!res.ok) throw new Error(`Failed to create character (HTTP ${res.status})`);
      const data = (await res.json()) as { agent?: { agent_id?: string }; agent_id?: string };
      const createdId = data.agent?.agent_id ?? data.agent_id;
      if (createdId && bindToAccountId) {
        await bindAccountCharacter(bindToAccountId, createdId);
      }
      setNewCharName("");
      setNewCharTitle("");
      await refreshAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function handleAddCustom(accountId: string) {
    const label = customLabel.trim();
    if (!label) return;
    const slug = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "custom";
    setError(null);
    try {
      await registerAccountCustomService(accountId, {
        service_id: slug,
        label,
        url: customUrl.trim(),
        method: customMethod,
      });
      setCustomTarget(null);
      setCustomLabel("");
      setCustomUrl("");
      setCustomMethod("custom_connector");
      await refreshAll();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div data-testid="accounts-setup-view" className="flex h-full min-h-0 flex-col overflow-y-auto px-6 py-6">
      <div className="mx-auto w-full max-w-5xl space-y-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-foreground">
              Approved Accounts, Chrome Profiles & Isolation
            </h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Manage the 5 approved accounts, metadata-only Chrome profile bindings, custom characters, and per-service verification.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void refreshAll()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-secondary"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>
            <button
              type="button"
              data-testid="launch-accounts-wizard"
              onClick={() => setWizardOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3.5 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90 active:scale-95"
            >
              <Wand2 className="h-3.5 w-3.5" />
              5-Account Setup Wizard
            </button>
          </div>
        </header>

        {error && (
          <div
            role="alert"
            data-testid="accounts-error-banner"
            className="flex items-center gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
          >
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {mismatchList.length > 0 && (
          <div
            role="alert"
            data-testid="accounts-mismatch-banner"
            className="space-y-1 rounded-xl border border-destructive/50 bg-destructive/10 px-4 py-3 text-xs text-destructive"
          >
            <p className="flex items-center gap-1.5 font-semibold">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              Identity mismatch detected ({mismatchList.length})
            </p>
            {mismatchList.map((m) => (
              <p key={`${m.accountId}:${m.serviceId}`}>
                {m.label}: expected <span className="font-medium">{m.expected}</span>, verified{" "}
                <span className="font-medium">{m.verified}</span>
                {m.message ? ` — ${m.message}` : ""}
              </p>
            ))}
          </div>
        )}

        {summary && (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-border bg-card p-3">
              <p className="text-[11px] uppercase tracking-wider text-muted-foreground">Approved</p>
              <p className="mt-1 text-xl font-semibold text-foreground">{summary.total_approved}</p>
            </div>
            <div className="rounded-xl border border-border bg-card p-3">
              <p className="text-[11px] uppercase tracking-wider text-muted-foreground">Selected</p>
              <p className="mt-1 text-xl font-semibold text-foreground">{summary.selected_count}</p>
            </div>
            <div className="rounded-xl border border-border bg-card p-3">
              <p className="text-[11px] uppercase tracking-wider text-muted-foreground">Verified Services</p>
              <p className="mt-1 text-xl font-semibold text-emerald-400">{summary.status_counts.verified ?? 0}</p>
            </div>
            <div className="rounded-xl border border-border bg-card p-3">
              <p className="text-[11px] uppercase tracking-wider text-muted-foreground">Chrome Profiles</p>
              <p className="mt-1 text-xl font-semibold text-foreground">{chromeProfiles.length}</p>
            </div>
          </div>
        )}

        <section className="space-y-4 rounded-xl border border-border bg-card p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <UserPlus className="h-4 w-4 text-primary" />
              <h2 className="text-sm font-semibold text-foreground">Custom Character (Isolated Agent)</h2>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={newCharName}
                onChange={(e) => setNewCharName(e.target.value)}
                placeholder="Character name (e.g. OpsBot)"
                className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs text-foreground"
              />
              <input
                type="text"
                value={newCharTitle}
                onChange={(e) => setNewCharTitle(e.target.value)}
                placeholder="Role title"
                className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs text-foreground"
              />
              <button
                type="button"
                onClick={() => void handleCreateCharacter()}
                disabled={!newCharName.trim()}
                className="inline-flex h-8 items-center gap-1 rounded-lg bg-foreground px-3 text-xs font-medium text-background disabled:opacity-40"
              >
                <Sparkles className="h-3.5 w-3.5" />
                Create Character
              </button>
            </div>
          </div>

          {agents.length > 0 && accounts.length > 0 && (
            <div className="border-t border-border pt-3">
              <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Bot className="h-3.5 w-3.5" />
                <span>Agent-to-Account Isolation Bindings</span>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {agents.map((ag) => (
                  <div
                    key={ag.agent_id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-border bg-background/60 px-3 py-1.5 text-xs"
                  >
                    <span className="truncate font-medium text-foreground">
                      {ag.name}
                      {ag.title ? ` (${ag.title})` : ""}
                    </span>
                    <BrandedSelect
                      ariaLabel={`Agent binding ${ag.name}`}
                      value={agentBindings[ag.agent_id] ?? ""}
                      options={[
                        { value: "", label: "Unbound (default)" },
                        ...accounts.map((a) => ({ value: a.id, label: a.email })),
                      ]}
                      onValueChange={(value) =>
                        void runAction(() =>
                          bindAgentAccount(ag.agent_id, value || null),
                        )
                      }
                      className="h-auto rounded-md border border-border bg-card px-2 py-1 text-xs text-foreground"
                    />
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {loading ? (
          <p className="text-xs text-muted-foreground">Loading approved accounts…</p>
        ) : (
          <div className="space-y-4">
            {accounts.map((acct) => (
              <section
                key={acct.id}
                data-testid={`account-card-${acct.id}`}
                className="space-y-3 rounded-2xl border border-border bg-card p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-base font-semibold text-foreground">{acct.email}</h3>
                      {acct.selected && (
                        <span className="rounded-full bg-primary/15 px-2 py-0.5 text-[11px] font-medium text-primary">
                          Active in Setup
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-muted-foreground">
                      Isolated keyring scope & character boundary
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Chrome className="h-3.5 w-3.5" />
                      <BrandedSelect
                        ariaLabel={`Chrome profile ${acct.email}`}
                        value={acct.chrome_profile_dir ?? ""}
                        options={[
                          { value: "", label: "No Chrome profile bound" },
                          ...chromeProfiles.map((p) => ({
                            value: p.directory,
                            label: `${p.name} (${p.directory})${p.email ? ` — ${p.email}` : ""}`,
                          })),
                        ]}
                        onValueChange={(value) =>
                          void runAction(() =>
                            bindAccountChromeProfile(acct.id, {
                              profile_dir: value || null,
                              profile_name:
                                chromeProfiles.find((p) => p.directory === value)?.name ?? null,
                            }),
                          )
                        }
                        className="h-auto rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground"
                      />
                    </div>

                    <BrandedSelect
                      ariaLabel={`Character binding ${acct.email}`}
                      value={acct.character_id ?? ""}
                      options={[
                        { value: "", label: "No isolated character" },
                        ...agents.map((ag) => ({
                          value: ag.agent_id,
                          label: `${ag.name}${ag.title ? ` (${ag.title})` : ""}`,
                        })),
                      ]}
                      onValueChange={(value) =>
                        void runAction(() => bindAccountCharacter(acct.id, value || null))
                      }
                      className="h-auto rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground"
                    />

                    <button
                      type="button"
                      onClick={() => setCustomTarget(customTarget === acct.id ? null : acct.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-xs hover:bg-secondary"
                    >
                      <Plus className="h-3 w-3" />
                      Custom Service
                    </button>
                  </div>
                </div>

                {customTarget === acct.id && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      void handleAddCustom(acct.id);
                    }}
                    className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-background p-3"
                  >
                    <input
                      type="text"
                      value={customLabel}
                      onChange={(e) => setCustomLabel(e.target.value)}
                      placeholder="Service name (e.g. Internal Wiki)"
                      aria-label="Custom service name"
                      className="h-8 min-w-[160px] flex-1 rounded-lg border border-border bg-card px-2.5 text-xs"
                    />
                    <input
                      type="url"
                      value={customUrl}
                      onChange={(e) => setCustomUrl(e.target.value)}
                      placeholder="https://..."
                      aria-label="Custom service URL"
                      className="h-8 min-w-[180px] flex-1 rounded-lg border border-border bg-card px-2.5 text-xs"
                    />
                    <BrandedSelect
                      ariaLabel="Custom service method"
                      value={customMethod}
                      options={[
                        { value: "custom_connector", label: "Custom Connector" },
                        { value: "browser_session", label: "Browser Session" },
                      ]}
                      onValueChange={(value) =>
                        setCustomMethod(value as "custom_connector" | "browser_session")
                      }
                      className="h-8 rounded-lg border border-border bg-card px-2 text-xs text-foreground"
                    />
                    <button
                      type="button"
                      onClick={() => {
                        setCustomTarget(null);
                        setCustomLabel("");
                        setCustomUrl("");
                      }}
                      className="h-8 rounded-lg border border-border px-2.5 text-xs text-muted-foreground hover:text-foreground"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={!customLabel.trim()}
                      className="h-8 rounded-lg bg-primary px-3 text-xs font-medium text-primary-foreground disabled:opacity-40"
                    >
                      Add
                    </button>
                  </form>
                )}

                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {Object.values(acct.services).map((svc) => {
                    const spec = catalog.find((c) => c.id === svc.service_id);
                    const svcKey = `${acct.id}:${svc.service_id}`;
                    const userCode = connectCodes[svcKey];
                    const waiting =
                      svc.status === "waiting_for_sign_in" ||
                      svc.status === "connected_awaiting_verification";
                    const reconnectNeeded =
                      svc.status === "failed" ||
                      svc.status === "expired" ||
                      svc.identity_mismatch;
                    return (
                      <div
                        key={svc.service_id}
                        className="flex flex-col justify-between gap-2 rounded-xl border border-border bg-background/70 p-2.5 text-xs"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="truncate font-medium text-foreground">{svc.label}</p>
                            <p className="truncate text-[10px] text-muted-foreground">
                              {spec?.connection_method ?? svc.connection_method}
                              {svc.verified_email ? ` · ${svc.verified_email}` : ""}
                            </p>
                          </div>
                          <AccountStatusBadge
                            status={svc.status}
                            label={svc.status_label}
                            mismatch={svc.identity_mismatch}
                          />
                        </div>
                        {waiting && userCode && (
                          <p className="flex items-center gap-1 rounded-md bg-amber-500/10 px-2 py-1 text-[11px] text-amber-300">
                            <KeyRound className="h-3 w-3 shrink-0" />
                            <span>
                              Code: <code className="font-mono font-semibold">{userCode}</code>
                            </span>
                          </p>
                        )}
                        {waiting && !userCode && (
                          <p className="flex items-center gap-1 text-[11px] text-muted-foreground">
                            <Loader2 className="h-3 w-3 animate-spin" />
                            <span>Polling for sign-in completion…</span>
                          </p>
                        )}
                        {svc.identity_mismatch && (
                          <p className="text-[11px] text-destructive">
                            {svc.mismatch_message ||
                              `Expected ${svc.expected_email}, verified ${svc.verified_email ?? "unknown"}.`}
                          </p>
                        )}
                        {!svc.identity_mismatch && svc.last_error && svc.status !== "verified" && (
                          <p className="text-[11px] text-destructive">Error: {svc.last_error}</p>
                        )}
                        <div className="flex items-center gap-1.5">
                          {svc.supported && svc.status !== "verified" && (
                            <button
                              type="button"
                              onClick={() => void handleConnect(acct.id, svc.service_id)}
                              className="rounded-md bg-foreground px-2 py-1 text-[11px] font-medium text-background hover:bg-foreground/90"
                            >
                              {svc.status === "waiting_for_sign_in"
                                ? "Open Again"
                                : reconnectNeeded
                                  ? "Reconnect"
                                  : "Connect"}
                            </button>
                          )}
                          {waiting && (
                            <button
                              type="button"
                              onClick={() =>
                                void runAction(() =>
                                  verifyAccountService(
                                    acct.id,
                                    svc.service_id,
                                    svc.connection_method === "browser_session" ||
                                      svc.connection_method === "custom_connector",
                                  ),
                                )
                              }
                              className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-[11px] hover:bg-secondary"
                            >
                              <ShieldCheck className="h-3 w-3" />
                              Verify
                            </button>
                          )}
                          {svc.status !== "not_connected" && svc.status !== "unsupported" && (
                            <button
                              type="button"
                              onClick={() =>
                                void runAction(async () => {
                                  await disconnectAccountService(acct.id, svc.service_id);
                                  setConnectCodes((prev) => {
                                    if (!(svcKey in prev)) return prev;
                                    const next = { ...prev };
                                    delete next[svcKey];
                                    return next;
                                  });
                                })
                              }
                              className="rounded-md border border-border px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground"
                            >
                              Disconnect
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        )}
      </div>

      <AccountsSetupWizard
        open={wizardOpen}
        onClose={() => setWizardOpen(false)}
        onUpdated={() => void refreshAll()}
      />
    </div>
  );
}
