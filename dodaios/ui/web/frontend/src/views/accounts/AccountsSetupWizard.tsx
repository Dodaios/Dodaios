import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  Chrome,
  KeyRound,
  Loader2,
  Play,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  bindAccountChromeProfile,
  disconnectAccountService,
  discoverChromeProfiles,
  fetchAccounts,
  selectApprovedAccount,
  startAccountServiceConnect,
  verifyAccountService,
  type AccountServiceSpec,
  type AccountServiceState,
  type ApprovedAccount,
  type ChromeProfileMetadata,
} from "@/lib/accountsApi";
import { openExternalUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";
import { BrandedSelect } from "@/components/ui/select";
import { AccountStatusBadge } from "./StatusBadge";

type WizardStep = 0 | 1 | 2 | 3;

const STEP_TITLES = [
  "1. Chrome Profiles",
  "2. Accounts & Services",
  "3. Connection Summary",
  "4. Sequential Sign-In",
] as const;

export function AccountsSetupWizard({
  open,
  onClose,
  onUpdated,
}: {
  open: boolean;
  onClose: () => void;
  onUpdated?: () => void;
}) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState<WizardStep>(0);
  const [accounts, setAccounts] = useState<ApprovedAccount[]>([]);
  const [catalog, setCatalog] = useState<AccountServiceSpec[]>([]);
  const [chromeProfiles, setChromeProfiles] = useState<ChromeProfileMetadata[]>([]);
  const [chromeAvailable, setChromeAvailable] = useState(false);
  const [chromeWarning, setChromeWarning] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sequentialActive, setSequentialActive] = useState<{ accountId: string; serviceId: string } | null>(null);
  const [connectHints, setConnectHints] = useState<
    Record<string, { userCode?: string | null; openUrl?: string | null; kind?: string | null }>
  >({});
  const onUpdatedRef = useRef(onUpdated);
  onUpdatedRef.current = onUpdated;

  const reload = useCallback(async (autoBind = false, preserveError = false) => {
    if (!preserveError) setError(null);
    setChromeWarning(null);
    try {
      const [acctResult, chromeResult] = await Promise.allSettled([
        fetchAccounts(),
        discoverChromeProfiles(autoBind),
      ]);
      if (acctResult.status === "rejected") {
        throw acctResult.reason;
      }
      setAccounts(acctResult.value.accounts);
      setCatalog(acctResult.value.service_catalog);
      if (chromeResult.status === "fulfilled") {
        setChromeProfiles(chromeResult.value.profiles);
        setChromeAvailable(chromeResult.value.available);
      } else {
        setChromeProfiles([]);
        setChromeAvailable(false);
        setChromeWarning((chromeResult.reason as Error)?.message ?? "Chrome discovery unavailable");
      }
      onUpdatedRef.current?.();
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void reload(false);
    }
  }, [open, reload]);

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    dialogRef.current?.focus({ preventScroll: true });
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      previous?.focus?.();
    };
  }, [open, onClose]);

  // Poll while sequential sign-in is waiting on an external browser OAuth callback.
  useEffect(() => {
    if (!open || step !== 3) return;
    const hasWaiting = accounts.some((a) =>
      a.selected &&
      a.selected_services.some((sid) => {
        const st = a.services[sid]?.status;
        return st === "waiting_for_sign_in" || st === "connected_awaiting_verification";
      }),
    );
    if (!hasWaiting) return;
    const timer = window.setInterval(() => void reload(false, true), 2500);
    return () => window.clearInterval(timer);
  }, [open, step, accounts, reload]);

  const selectedAccounts = useMemo(
    () => accounts.filter((a) => a.selected),
    [accounts],
  );

  const queueItems = useMemo(() => {
    const items: Array<{ account: ApprovedAccount; service: AccountServiceState }> = [];
    for (const acct of selectedAccounts) {
      for (const sid of acct.selected_services) {
        const svc = acct.services[sid];
        if (svc) items.push({ account: acct, service: svc });
      }
    }
    return items;
  }, [selectedAccounts]);

  const nextPending = useMemo(
    () =>
      queueItems.find(
        ({ service }) =>
          service.supported &&
          service.status !== "verified" &&
          service.status !== "unsupported",
      ) ?? null,
    [queueItems],
  );

  const mismatches = useMemo(() => {
    const items: Array<{ account: ApprovedAccount; service: AccountServiceState }> = [];
    for (const account of accounts) {
      for (const service of Object.values(account.services)) {
        if (service.identity_mismatch) {
          items.push({ account, service });
        }
      }
    }
    return items;
  }, [accounts]);

  async function handleDiscoverAutoMatch() {
    setBusyKey("discover");
    try {
      await reload(true);
    } finally {
      setBusyKey(null);
    }
  }

  async function handleToggleAccount(acct: ApprovedAccount) {
    setBusyKey(`acct:${acct.id}`);
    try {
      await selectApprovedAccount(acct.id, {
        selected: !acct.selected,
        services: acct.selected_services,
      });
      await reload(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyKey(null);
    }
  }

  async function handleToggleService(acct: ApprovedAccount, serviceId: string) {
    const exists = acct.selected_services.includes(serviceId);
    const nextServices = exists
      ? acct.selected_services.filter((s) => s !== serviceId)
      : [...acct.selected_services, serviceId];
    setBusyKey(`svc:${acct.id}:${serviceId}`);
    try {
      await selectApprovedAccount(acct.id, {
        selected: true,
        services: nextServices,
      });
      await reload(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyKey(null);
    }
  }

  async function handleBindChrome(accountId: string, profileDir: string) {
    const prof = chromeProfiles.find((p) => p.directory === profileDir);
    setBusyKey(`chrome:${accountId}`);
    try {
      await bindAccountChromeProfile(accountId, {
        profile_dir: profileDir || null,
        profile_name: prof?.name ?? null,
      });
      await reload(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyKey(null);
    }
  }

  async function handleConnectItem(accountId: string, serviceId: string) {
    const key = `${accountId}:${serviceId}`;
    setBusyKey(`connect:${key}`);
    setSequentialActive({ accountId, serviceId });
    setError(null);
    try {
      const res = await startAccountServiceConnect(accountId, serviceId, true);
      setConnectHints((prev) => ({
        ...prev,
        [key]: { userCode: res.user_code, openUrl: res.open_url, kind: res.kind },
      }));
      if (res.open_url && !res.opened_by_server) {
        await openExternalUrl(res.open_url);
      }
      if (!res.ok) {
        setError(res.error || res.state?.last_error || "Sign-in could not be started.");
        await reload(false, true);
        return;
      }
      await reload(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyKey(null);
    }
  }

  async function handleVerifyItem(accountId: string, serviceId: string, confirmBrowser = false) {
    setBusyKey(`verify:${accountId}:${serviceId}`);
    setError(null);
    try {
      await verifyAccountService(accountId, serviceId, confirmBrowser);
      await reload(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyKey(null);
    }
  }

  async function handleDisconnectItem(accountId: string, serviceId: string) {
    const key = `${accountId}:${serviceId}`;
    setBusyKey(`disc:${key}`);
    setError(null);
    try {
      await disconnectAccountService(accountId, serviceId);
      setConnectHints((prev) => {
        if (!(key in prev)) return prev;
        const next = { ...prev };
        delete next[key];
        return next;
      });
      await reload(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusyKey(null);
    }
  }

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[105] flex items-center justify-center bg-scrim/60 p-4 backdrop-blur-[2px]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        data-testid="accounts-setup-wizard"
        className="flex max-h-[88vh] w-[min(920px,95vw)] flex-col overflow-hidden rounded-2xl border border-border bg-popover text-popover-foreground shadow-float outline-none"
      >
        <header className="flex items-center justify-between border-b border-border px-6 py-4">
          <div>
            <h2 id={titleId} className="text-lg font-semibold text-foreground">
              5-Account Setup Wizard
            </h2>
            <p className="text-xs text-muted-foreground">
              Chrome metadata discovery, approved accounts, connection summary, and sequential verification.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="grid h-8 w-8 place-items-center rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

          <div className="grid grid-cols-4 gap-1 border-b border-border bg-secondary/40 p-2">
            {STEP_TITLES.map((title, idx) => (
              <button
                key={title}
                type="button"
                onClick={() => setStep(idx as WizardStep)}
                className={cn(
                  "rounded-lg px-2.5 py-2 text-left text-xs font-medium transition-all",
                  step === idx
                    ? "bg-popover text-foreground shadow-sm ring-1 ring-border"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {title}
              </button>
            ))}
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-6 py-5">
            {error && (
              <div
                role="alert"
                data-testid="wizard-error-banner"
                className="mb-4 flex items-center gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
              >
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {step === 0 && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-foreground">
                      Discovered Chrome Profiles (Metadata Only)
                    </h3>
                    <p className="text-xs text-muted-foreground">
                      Reads Chrome Local State display names and emails only — never cookies, passwords, or tokens.
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={busyKey === "discover"}
                      onClick={() => void handleDiscoverAutoMatch()}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium hover:bg-secondary active:scale-95 disabled:opacity-50"
                    >
                      <RefreshCw className={cn("h-3.5 w-3.5", busyKey === "discover" && "animate-spin")} />
                      Discover & Auto-Match
                    </button>
                  </div>
                </div>

                {chromeWarning && (
                  <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-400">
                    Chrome discovery warning: {chromeWarning}
                  </div>
                )}

                <div className="rounded-xl border border-border bg-background/60 p-3 text-xs">
                  {!chromeAvailable || chromeProfiles.length === 0 ? (
                    <p className="text-muted-foreground">
                      No local Chrome profiles detected in Local State. You can still bind a profile name manually or proceed with default browser launch.
                    </p>
                  ) : (
                    <div className="grid gap-2 sm:grid-cols-2">
                      {chromeProfiles.map((p) => (
                        <div
                          key={p.directory}
                          className="flex items-center justify-between gap-2 rounded-lg border border-border bg-card px-3 py-2"
                        >
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 font-medium text-foreground">
                              <Chrome className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                              <span className="truncate">{p.name}</span>
                              <span className="text-[11px] text-muted-foreground">({p.directory})</span>
                            </div>
                            <p className="truncate text-[11px] text-muted-foreground">
                              {p.email || p.gaia_name || "No signed-in email metadata"}
                            </p>
                          </div>
                          {p.matched_account_email && (
                            <span className="shrink-0 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-400">
                              Approved Match
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="space-y-2">
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                    Bind Chrome Profiles to Approved Accounts
                  </h4>
                  {accounts.map((acct) => {
                    const suggested = !acct.chrome_profile_dir
                      ? chromeProfiles.find(
                          (p) =>
                            p.matched_account_email?.toLowerCase() === acct.email.toLowerCase(),
                        )
                      : undefined;
                    return (
                      <div
                        key={acct.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3.5 py-2.5"
                      >
                        <div>
                          <div className="flex items-center gap-2">
                            <p className="text-sm font-medium text-foreground">{acct.email}</p>
                            {suggested && (
                              <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[10px] text-emerald-400">
                                Match: {suggested.name} ({suggested.directory})
                              </span>
                            )}
                          </div>
                          <p className="text-xs text-muted-foreground">{acct.display_name}</p>
                        </div>
                        <BrandedSelect
                          ariaLabel={`Chrome profile for ${acct.email}`}
                          value={acct.chrome_profile_dir ?? ""}
                          disabled={busyKey === `chrome:${acct.id}`}
                          options={[
                            { value: "", label: "System default browser" },
                            ...chromeProfiles.map((p) => ({
                              value: p.directory,
                              label: `${p.name} (${p.directory})${p.email ? ` — ${p.email}` : ""}`,
                            })),
                          ]}
                          onValueChange={(value) => void handleBindChrome(acct.id, value)}
                          className="h-auto rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground"
                        />
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {step === 1 && (
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Choose which of the 5 approved accounts to configure and toggle the services each account needs.
                </p>
                {accounts.map((acct) => (
                  <div
                    key={acct.id}
                    className={cn(
                      "rounded-xl border p-3.5 transition-colors",
                      acct.selected ? "border-primary/40 bg-primary/5" : "border-border bg-card",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <label className="flex cursor-pointer items-center gap-2.5">
                        <input
                          type="checkbox"
                          checked={acct.selected}
                          disabled={busyKey === `acct:${acct.id}`}
                          onChange={() => void handleToggleAccount(acct)}
                          className="h-4 w-4 accent-primary"
                        />
                        <span className="text-sm font-semibold text-foreground">{acct.email}</span>
                      </label>
                      {acct.chrome_profile_dir && (
                        <span className="text-[11px] text-muted-foreground">
                          Chrome: {acct.chrome_profile_name || acct.chrome_profile_dir}
                        </span>
                      )}
                    </div>
                    <div className="mt-2.5 flex flex-wrap gap-1.5">
                      {catalog.map((svc) => {
                        const active = acct.selected_services.includes(svc.id);
                        return (
                          <button
                            key={svc.id}
                            type="button"
                            disabled={busyKey === `svc:${acct.id}:${svc.id}`}
                            onClick={() => void handleToggleService(acct, svc.id)}
                            className={cn(
                              "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs transition-all active:scale-95",
                              active
                                ? "border-primary bg-primary text-primary-foreground"
                                : "border-border bg-background text-muted-foreground hover:text-foreground",
                            )}
                          >
                            {active && <Check className="h-3 w-3" />}
                            <span>{svc.label}</span>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {step === 2 && (
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Review each selected account, its official connection method, bound Chrome profile, and current verification status.
                </p>
                {queueItems.length === 0 ? (
                  <div className="rounded-xl border border-border bg-card p-6 text-center text-xs text-muted-foreground">
                    Select at least one approved account and service in Step 2 to continue.
                  </div>
                ) : (
                  <div className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
                    {queueItems.map(({ account, service }) => {
                      const spec = catalog.find((c) => c.id === service.service_id);
                      return (
                        <div
                          key={`${account.id}:${service.service_id}`}
                          className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs"
                        >
                          <div className="min-w-0">
                            <p className="font-medium text-foreground">
                              {account.email} · {service.label}
                            </p>
                            <p className="text-[11px] text-muted-foreground">
                              Method: {spec?.connection_summary ?? service.connection_method}
                              {account.chrome_profile_dir ? ` · Chrome: ${account.chrome_profile_dir}` : ""}
                            </p>
                          </div>
                          <AccountStatusBadge
                            status={service.status}
                            label={service.status_label}
                            mismatch={service.identity_mismatch}
                          />
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {step === 3 && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-secondary/40 px-4 py-3">
                  <div>
                    <h3 className="text-sm font-semibold text-foreground">
                      Guided Sequential Sign-In & Identity Verification
                    </h3>
                    <p className="text-xs text-muted-foreground">
                      {nextPending
                        ? `Next pending: ${nextPending.account.email} — ${nextPending.service.label}`
                        : "All selected supported services are verified."}
                    </p>
                  </div>
                  {nextPending && (
                    <button
                      type="button"
                      data-testid="wizard-connect-next"
                      disabled={busyKey !== null}
                      onClick={() => void handleConnectItem(nextPending.account.id, nextPending.service.service_id)}
                      className="inline-flex items-center gap-1.5 rounded-full bg-primary px-4 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90 active:scale-95 disabled:opacity-50"
                    >
                      <Play className="h-3.5 w-3.5" />
                      Connect Next Pending
                    </button>
                  )}
                </div>

                {mismatches.length > 0 && (
                  <div
                    role="alert"
                    data-testid="wizard-mismatch-banner"
                    className="space-y-1 rounded-xl border border-destructive/50 bg-destructive/10 px-4 py-3 text-xs text-destructive"
                  >
                    <p className="flex items-center gap-1.5 font-semibold">
                      <AlertTriangle className="h-4 w-4 shrink-0" />
                      Identity mismatch detected ({mismatches.length})
                    </p>
                    {mismatches.map(({ account, service }) => (
                      <p key={`mismatch:${account.id}:${service.service_id}`}>
                        {service.label}: expected <span className="font-medium">{service.expected_email}</span>, verified{" "}
                        <span className="font-medium">{service.verified_email ?? "different account"}</span>
                        {service.mismatch_message ? ` — ${service.mismatch_message}` : ""}
                      </p>
                    ))}
                  </div>
                )}

                <div className="space-y-2">
                  {queueItems.map(({ account, service }) => {
                    const key = `${account.id}:${service.service_id}`;
                    const hint = connectHints[key];
                    const isCurrent =
                      sequentialActive?.accountId === account.id &&
                      sequentialActive?.serviceId === service.service_id;
                    const busy = busyKey === `connect:${key}`;
                    const waiting =
                      service.status === "waiting_for_sign_in" ||
                      service.status === "connected_awaiting_verification";
                    const reconnectNeeded =
                      service.status === "failed" ||
                      service.status === "expired" ||
                      service.identity_mismatch;
                    return (
                      <div
                        key={key}
                        className={cn(
                          "rounded-xl border bg-card p-3 transition-colors",
                          service.identity_mismatch
                            ? "border-destructive/60 bg-destructive/5"
                            : isCurrent
                              ? "border-primary/50"
                              : "border-border",
                        )}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0">
                            <p className="text-sm font-medium text-foreground">
                              {account.email} · {service.label}
                            </p>
                            <p className="text-[11px] text-muted-foreground">
                              Method: {service.connection_method}
                              {service.verified_email ? ` · Verified as ${service.verified_email}` : ""}
                            </p>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <AccountStatusBadge
                              status={service.status}
                              label={service.status_label}
                              mismatch={service.identity_mismatch}
                            />
                            {service.status !== "verified" && service.supported && (
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void handleConnectItem(account.id, service.service_id)}
                                className="inline-flex items-center gap-1 rounded-lg bg-foreground px-2.5 py-1 text-xs font-medium text-background hover:bg-foreground/90 active:scale-95 disabled:opacity-50"
                              >
                                {busy && <Loader2 className="h-3 w-3 animate-spin" />}
                                {service.status === "waiting_for_sign_in"
                                  ? "Open Again"
                                  : reconnectNeeded
                                    ? "Reconnect"
                                    : "Sign In"}
                              </button>
                            )}
                            {waiting && (
                              <button
                                type="button"
                                disabled={busyKey === `verify:${key}`}
                                onClick={() =>
                                  void handleVerifyItem(
                                    account.id,
                                    service.service_id,
                                    service.connection_method === "browser_session" ||
                                      service.connection_method === "custom_connector",
                                  )
                                }
                                className="inline-flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-xs font-medium text-foreground hover:bg-secondary disabled:opacity-50"
                              >
                                <ShieldCheck className="h-3.5 w-3.5" />
                                Verify
                              </button>
                            )}
                            {service.status !== "not_connected" && service.status !== "unsupported" && (
                              <button
                                type="button"
                                disabled={busyKey === `disc:${key}`}
                                onClick={() => void handleDisconnectItem(account.id, service.service_id)}
                                className="rounded-lg border border-border px-2 py-1 text-xs text-muted-foreground hover:text-foreground disabled:opacity-50"
                              >
                                Reset
                              </button>
                            )}
                          </div>
                        </div>
                        {waiting && hint?.userCode && (
                          <div
                            data-testid={`wizard-device-code-${key}`}
                            className="mt-2 flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-xs text-amber-300"
                          >
                            <KeyRound className="h-3.5 w-3.5 shrink-0" />
                            <span>
                              Enter device code <code className="font-mono font-semibold">{hint.userCode}</code> on the sign-in page. Polling automatically…
                            </span>
                          </div>
                        )}
                        {waiting && !hint?.userCode && (
                          <p className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
                            <Loader2 className="h-3 w-3 animate-spin" />
                            {service.status === "connected_awaiting_verification"
                              ? "Sign-in received; verifying account identity automatically…"
                              : "Waiting for browser/CLI sign-in; status refreshes automatically…"}
                          </p>
                        )}
                        {service.identity_mismatch && (
                          <p className="mt-2 rounded-lg bg-destructive/10 px-2.5 py-1.5 text-xs text-destructive">
                            Identity mismatch: expected {service.expected_email}, got {service.verified_email ?? "unknown"}. {service.mismatch_message ?? ""} Sign out or choose the matching Chrome profile, then click Reconnect.
                          </p>
                        )}
                        {!service.identity_mismatch && service.last_error && service.status !== "verified" && (
                          <p className="mt-2 rounded-lg bg-destructive/10 px-2.5 py-1.5 text-xs text-destructive">
                            Error: {service.last_error}
                          </p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>

          <footer className="flex items-center justify-between border-t border-border px-6 py-3.5">
            <button
              type="button"
              disabled={step === 0}
              onClick={() => setStep((s) => Math.max(0, s - 1) as WizardStep)}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-foreground hover:bg-secondary disabled:opacity-40"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back
            </button>
            <div className="flex items-center gap-2">
              {step < 3 ? (
                <button
                  type="button"
                  onClick={() => setStep((s) => Math.min(3, s + 1) as WizardStep)}
                  className="inline-flex items-center gap-1 rounded-lg bg-primary px-4 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90 active:scale-95"
                >
                  Continue
                  <ArrowRight className="h-3.5 w-3.5" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg bg-primary px-4 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90"
                >
                  Done
                </button>
              )}
            </div>
          </footer>
      </div>
    </div>
  );
}
