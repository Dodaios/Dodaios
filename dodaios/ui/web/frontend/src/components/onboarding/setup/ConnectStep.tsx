/**
 * Setup window, first screen: detect installed coding CLIs and connect an AI.
 *
 * Queries the 5 subscription status endpoints alongside `/api/agentic-ide/agents?quick=true`
 * and `/api/agent-chat/catalog?surface=agent` once on open so all 10 built-in
 * coding CLIs, custom CLIs, API keys, and local Ollama are recognized generically
 * without branching on single CLI names (runner-parity).
 *
 * Rows group and sort immediately on open:
 *   1. Top green summary banner + detected & ready CLIs, keys, or Ollama.
 *   2. "Installed — 1-click sign-in" for installed but unauthenticated CLIs.
 *   3. Collapsible "More providers & local model (Ollama)" (or visible right
 *      away on a fresh machine with nothing detected yet), with upfront
 *      collapsible install commands for not-installed CLIs.
 */
import { Check, ChevronRight, Copy, Loader2, Lock, Terminal } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AgentMark } from "@/components/agentic/AgentMark";
import { ApiKeyForm } from "@/components/ApiKeyForm";
import { providerFamily, ProviderLogo } from "@/components/providers/ProviderLogo";
import { Button } from "@/components/ui/button";
import { switchBrainProvider, useProviders, type ProviderDescriptor } from "@/hooks/useProviders";
import { applyStarterPlan, getStarterPlans, selectStarterPlan, type StarterPlan } from "@/hooks/useStarterPlans";
import { fill, useT } from "@/i18n";
import { subscriptionConnected } from "@/lib/providerFamilies";
import { SUBSCRIPTION_CLI } from "@/lib/subscriptionLogin";
import { cn } from "@/lib/utils";
import { planKeysComplete, primarySlot, slotConfigured, slotEffective, startableProviders } from "../brainPlans";
import { LocalModelQuickstart } from "../localModel/LocalModelQuickstart";
import type { QuickstartPlan } from "../localModel/localQuickstart";
import {
  cliConnectionState,
  fetchDiscoveredEnvironment,
  type DiscoveredCli,
  type OllamaProbeState,
} from "./connectDetection";
import type { FirstSeatPick } from "./firstSeat";

/** How a subscription reads its CLI login, and when it counts as signed in. */
export interface SubscriptionSpec {
  statusUrl: string;
  loginUrl: string;
  /** The plans that sign in here — product names, the same in every language. */
  plans: string;
}

export interface CliStatus {
  installed?: boolean;
  connected?: boolean;
  mode?: string;
  user_email?: string | null;
}

/** A provider row with a managed subscription login and an optional key family. */
export interface ProviderRowSpec {
  id: string;
  /** Matching workspace agent registry key (`dodaios/workspace/agents.py`). */
  agent: string;
  label: string;
  /** A provider id ProviderLogo knows, for the brand mark. */
  logoId: string;
  /** The `providerFamily` of the brain key card this row edits. */
  keyFamily: string;
  subscription: SubscriptionSpec;
}

export const PROVIDER_ROWS: readonly ProviderRowSpec[] = [
  {
    id: "claude",
    agent: "claude",
    label: "Claude Code",
    logoId: "claude-cli",
    keyFamily: "claude",
    subscription: {
      statusUrl: "/api/claude/status",
      loginUrl: "/api/claude/login",
      plans: "Claude Pro · Max",
    },
  },
  {
    id: "openai",
    agent: "codex",
    label: "Codex",
    logoId: "openai-codex",
    keyFamily: "openai",
    subscription: {
      statusUrl: "/api/codex/status",
      loginUrl: "/api/codex/login",
      plans: "ChatGPT Plus · Pro",
    },
  },
  {
    id: "google",
    agent: "antigravity",
    label: "Antigravity",
    logoId: "gemini",
    keyFamily: "gemini",
    subscription: {
      statusUrl: "/api/antigravity/status",
      loginUrl: "/api/antigravity/login",
      plans: "Google AI Pro · Ultra",
    },
  },
  {
    id: "grok",
    agent: "grok-build",
    label: "Grok Build",
    logoId: "grok",
    keyFamily: "xai",
    subscription: {
      statusUrl: "/api/grok-build/status",
      loginUrl: "/api/grok-build/login",
      plans: "Grok · Cursor",
    },
  },
  {
    id: "devin",
    agent: "devin",
    label: SUBSCRIPTION_CLI.devin.name,
    logoId: "devin-cli",
    keyFamily: "devin",
    subscription: {
      statusUrl: "/api/devin/status",
      loginUrl: "/api/devin/login",
      plans: SUBSCRIPTION_CLI.devin.name,
    },
  },
];

/** How often a row re-reads its login while the browser sign-in runs. */
const LOGIN_POLL_MS = 2500;
/** Give up waiting after this long; the row offers Sign in again. */
const LOGIN_POLL_MAX_MS = 180_000;

async function readStatus(url: string): Promise<CliStatus | null> {
  try {
    const res = await fetch(url, { cache: "no-store" });
    if (!res.ok) return null;
    return (await res.json()) as CliStatus;
  } catch {
    // A warming backend reads as "not known yet"; the row offers Sign in.
    return null;
  }
}

type LoginPhase = "checking" | "ready" | "idle" | "starting" | "waiting";

interface SubRowState {
  phase: LoginPhase;
  status: CliStatus | null;
  error: string | null;
  installCommand: string | null;
}

const INITIAL_SUB: SubRowState = { phase: "checking", status: null, error: null, installCommand: null };

function initialSubMap(specs: readonly ProviderRowSpec[]): Record<string, SubRowState> {
  return Object.fromEntries(specs.map((spec) => [spec.id, INITIAL_SUB]));
}

/**
 * Lifted subscription state across all managed CLI rows so rows can move
 * between "Ready", "Installed — 1-click sign-in", and "More providers"
 * without losing login progress or re-polling on group transitions.
 */
function useAllSubscriptions(
  specs: readonly ProviderRowSpec[],
  onRefreshEnv: () => Promise<void>,
) {
  const [states, setStates] = useState<Record<string, SubRowState>>(() => initialSubMap(specs));
  const [initialChecking, setInitialChecking] = useState(true);
  const alive = useRef(true);

  const patch = useCallback((id: string, update: Partial<SubRowState>) => {
    if (!alive.current) return;
    setStates((prev) => ({
      ...prev,
      [id]: { ...(prev[id] ?? INITIAL_SUB), ...update },
    }));
  }, []);

  useEffect(() => {
    alive.current = true;
    void Promise.all(
      specs.map(async (spec) => {
        const status = await readStatus(spec.subscription.statusUrl);
        return [spec.id, status] as const;
      }),
    ).then((entries) => {
      if (!alive.current) return;
      setStates((prev) => {
        const next = { ...prev };
        for (const [id, status] of entries) {
          const ready = subscriptionConnected(status);
          next[id] = { ...(prev[id] ?? INITIAL_SUB), status, phase: ready ? "ready" : "idle" };
        }
        return next;
      });
      setInitialChecking(false);
    });
    return () => {
      alive.current = false;
    };
  }, [specs]);

  /** Signs in; true once the login is there. */
  const connect = useCallback(
    async (spec: ProviderRowSpec): Promise<boolean> => {
      patch(spec.id, { error: null, phase: "checking" });
      const current = await readStatus(spec.subscription.statusUrl);
      if (!alive.current) return false;
      if (subscriptionConnected(current)) {
        patch(spec.id, { status: current, phase: "ready", installCommand: null });
        return true;
      }
      patch(spec.id, { status: current, phase: "starting" });
      try {
        const res = await fetch(spec.subscription.loginUrl, { method: "POST" });
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        if (!res.ok) {
          const detail = body.detail;
          if (detail && typeof detail === "object" && "install_command" in detail) {
            patch(spec.id, {
              installCommand: String((detail as { install_command: unknown }).install_command),
              phase: "idle",
            });
          } else {
            patch(spec.id, {
              error: typeof detail === "string" ? detail : `HTTP ${res.status}`,
              phase: "idle",
            });
          }
          return false;
        }
      } catch (e) {
        patch(spec.id, { error: (e as Error).message, phase: "idle" });
        return false;
      }
      patch(spec.id, { installCommand: null, phase: "waiting" });
      const deadline = Date.now() + LOGIN_POLL_MAX_MS;
      while (alive.current && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, LOGIN_POLL_MS));
        const fresh = await readStatus(spec.subscription.statusUrl);
        if (!alive.current) return false;
        if (subscriptionConnected(fresh)) {
          patch(spec.id, { status: fresh, phase: "ready" });
          return true;
        }
        patch(spec.id, { status: fresh });
      }
      patch(spec.id, { phase: "idle" });
      return false;
    },
    [patch],
  );

  const checkAgain = useCallback(
    async (spec: ProviderRowSpec) => {
      patch(spec.id, { phase: "checking", error: null });
      const [fresh] = await Promise.all([readStatus(spec.subscription.statusUrl), onRefreshEnv()]);
      if (!alive.current) return;
      const ready = subscriptionConnected(fresh);
      patch(spec.id, {
        status: fresh,
        ...(ready || fresh?.installed ? { installCommand: null } : {}),
        phase: ready ? "ready" : "idle",
      });
    },
    [patch, onRefreshEnv],
  );

  return { states, initialChecking, connect, checkAgain };
}

/** The brand mark without a tile, beside the row's name. */
function Mark({ providerId, label }: { providerId: string; label: string }) {
  return <ProviderLogo providerId={providerId} label={label} className="h-5 w-5 rounded-none bg-transparent" />;
}

function ReadyMark() {
  const t = useT();
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-success">
      <Check aria-hidden className="h-3.5 w-3.5" />
      {t("first_run.connect.ready")}
    </span>
  );
}

/** The key field for one brain key card, opened inside its row. */
function KeyPanel({ provider, onChanged }: { provider: ProviderDescriptor; onChanged: () => void }) {
  const slot = primarySlot(provider);
  if (!slot) return null;
  return (
    <div className="border-t border-border px-4 pb-4 pt-3" data-testid={`setup-key-panel-${provider.id}`}>
      <ApiKeyForm
        secretKey={slot}
        dashboardUrl={provider.dashboard_url}
        configured={slotConfigured(provider)}
        effectiveConfigured={slotEffective(provider)}
        credentialHelp={provider.credential_help}
        onChanged={onChanged}
      />
    </div>
  );
}

function KeyToggle({ open, saved, onClick, testId }: { saved: boolean; open: boolean; onClick: () => void; testId: string }) {
  const t = useT();
  return (
    <Button size="sm" variant="ghost" onClick={onClick} aria-expanded={open} data-testid={testId} className="text-muted-foreground">
      {t(saved ? "first_run.connect.manage_key" : "first_run.connect.api_key")}
      <ChevronRight aria-hidden className={cn("transition-transform", open && "rotate-90")} />
    </Button>
  );
}

function InstallCommandPanel({
  command,
  onCheckAgain,
  testId,
}: {
  command: string;
  onCheckAgain: () => void;
  testId: string;
}) {
  const t = useT();
  return (
    <div className="space-y-2 border-t border-border/70 px-4 py-3 pl-12" data-testid={testId}>
      <p className="text-xs text-muted-foreground">{t("first_run.connect.install_first")}</p>
      <CommandBlock command={command} />
      <Button size="sm" variant="ghost" onClick={onCheckAgain}>
        {t("first_run.connect.check_again")}
      </Button>
    </div>
  );
}

function subscriptionRowLabel(
  spec: ProviderRowSpec,
  sub: SubRowState,
  discovered: DiscoveredCli | undefined,
  keyProvider: ProviderDescriptor | undefined,
): string {
  const signedIn = sub.phase === "ready" || discovered?.signedIn === true;
  const installed = sub.status?.installed ?? discovered?.installed ?? false;
  const keySaved = Boolean(keyProvider && slotEffective(keyProvider));
  if (!signedIn && !installed && keySaved && keyProvider) return keyProvider.label;
  return discovered?.label || spec.label;
}

/** A provider with both ways in: a subscription sign-in and an API key. */
function ProviderRow({
  spec,
  sub,
  discovered,
  keyProvider,
  keyOpen,
  installOpen,
  onToggleKey,
  onToggleInstall,
  onConnect,
  onCheckAgain,
  onKeyChanged,
}: {
  spec: ProviderRowSpec;
  sub: SubRowState;
  discovered: DiscoveredCli | undefined;
  keyProvider: ProviderDescriptor | undefined;
  keyOpen: boolean;
  installOpen: boolean;
  onToggleKey: () => void;
  onToggleInstall: () => void;
  onConnect: () => void;
  onCheckAgain: () => void;
  onKeyChanged: () => void;
}) {
  const t = useT();
  const signedIn = sub.phase === "ready" || discovered?.signedIn === true;
  const keySaved = Boolean(keyProvider && slotEffective(keyProvider));
  const installed = sub.status?.installed ?? discovered?.installed ?? false;
  const installCommand = sub.installCommand ?? discovered?.installCommand ?? null;
  const showInstall = !signedIn && Boolean(installCommand) && (installOpen || Boolean(sub.installCommand));
  const label = subscriptionRowLabel(spec, sub, discovered, keyProvider);

  const parts: string[] = [];
  if (signedIn) {
    parts.push(
      sub.status?.user_email
        ? fill(t("first_run.connect.signed_in_as"), { account: sub.status.user_email })
        : t("first_run.connect.signed_in"),
    );
  }
  if (keySaved) parts.push(t("first_run.connect.key_saved"));
  const detail =
    sub.phase === "waiting"
      ? t("first_run.connect.finish_in_browser")
      : parts.length > 0
        ? parts.join(" · ")
        : keyProvider
          ? fill(t("first_run.connect.plans_or_key"), { plans: spec.subscription.plans })
          : spec.subscription.plans;

  return (
    <div className="rounded-lg border border-border bg-popover" data-testid={`setup-sub-${spec.id}`} data-state={sub.phase}>
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <Mark providerId={spec.logoId} label={label} />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">{label}</p>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">{detail}</p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {!signedIn && !installed && installCommand && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onToggleInstall}
              aria-expanded={showInstall}
              data-testid={`setup-sub-${spec.id}-install-toggle`}
              className="text-muted-foreground"
            >
              <Terminal aria-hidden className="h-3.5 w-3.5" />
              {t("first_run.connect.install_helper")}
            </Button>
          )}
          {keyProvider && (
            <KeyToggle saved={keySaved} open={keyOpen} onClick={onToggleKey} testId={`setup-sub-${spec.id}-key`} />
          )}
          {signedIn ? (
            <ReadyMark />
          ) : sub.phase === "checking" ? (
            <span className="px-2 text-xs text-muted-foreground">{t("first_run.connect.checking")}</span>
          ) : sub.phase === "waiting" ? (
            <span className="inline-flex items-center gap-1.5 px-2 text-xs text-muted-foreground">
              <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />
              {t("first_run.connect.waiting")}
            </span>
          ) : keySaved && !installed ? (
            <ReadyMark />
          ) : (
            <Button
              size="sm"
              variant="outline"
              onClick={onConnect}
              disabled={sub.phase === "starting"}
              data-testid={`setup-sub-${spec.id}-connect`}
            >
              {sub.phase === "starting" && <Loader2 aria-hidden className="animate-spin" />}
              {t("first_run.connect.sign_in")}
            </Button>
          )}
        </div>
      </div>
      {showInstall && installCommand && (
        <InstallCommandPanel
          command={installCommand}
          onCheckAgain={onCheckAgain}
          testId={`setup-sub-${spec.id}-install`}
        />
      )}
      {sub.error && !signedIn && <p className="px-4 pb-3 pl-12 text-xs text-destructive">{sub.error}</p>}
      {keyOpen && keyProvider && <KeyPanel provider={keyProvider} onChanged={onKeyChanged} />}
    </div>
  );
}

/** Any coding CLI discovered from the agent registry/catalog without a managed subscription row. */
function DiscoveredCliRow({
  cli,
  onCheckAgain,
}: {
  cli: DiscoveredCli;
  onCheckAgain: () => void;
}) {
  const t = useT();
  const [installOpen, setInstallOpen] = useState(false);
  const state = cliConnectionState(cli);
  const baseSubtitle =
    state === "ready"
      ? t(cli.custom ? "first_run.connect.cli_custom" : "first_run.connect.cli_detected")
      : state === "unverified"
        ? t("first_run.connect.cli_unverified")
        : state === "needs_login"
          ? t("first_run.connect.cli_needs_login")
          : t("first_run.connect.cli_not_installed");
  const subtitle = cli.version && state !== "not_installed" ? `${baseSubtitle} · ${cli.version}` : baseSubtitle;

  return (
    <div
      className="rounded-lg border border-border bg-popover"
      data-testid={`setup-cli-${cli.agent}`}
      data-state={state}
    >
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <AgentMark agent={cli.agent} label={cli.label} logoUrl={cli.logoUrl} variant="plain" size="md" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">{cli.label}</p>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">{subtitle}</p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {state === "ready" ? (
            <ReadyMark />
          ) : state === "unverified" ? (
            <span className="px-2 text-xs text-muted-foreground">{t("first_run.connect.status_unverified")}</span>
          ) : state === "needs_login" ? (
            <span className="px-2 text-xs text-muted-foreground">{t("first_run.connect.status_needs_login")}</span>
          ) : cli.installCommand ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setInstallOpen((o) => !o)}
              aria-expanded={installOpen}
              data-testid={`setup-cli-${cli.agent}-install-toggle`}
              className="text-muted-foreground"
            >
              <Terminal aria-hidden className="h-3.5 w-3.5" />
              {t("first_run.connect.install_helper")}
            </Button>
          ) : null}
        </div>
      </div>
      {state === "not_installed" && installOpen && cli.installCommand && (
        <InstallCommandPanel
          command={cli.installCommand}
          onCheckAgain={onCheckAgain}
          testId={`setup-cli-${cli.agent}-install`}
        />
      )}
    </div>
  );
}

/** A provider that only takes an API key. */
function KeyOnlyRow({ provider, onKeyChanged }: { provider: ProviderDescriptor; onKeyChanged: () => void }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const saved = slotEffective(provider);
  return (
    <div className="rounded-lg border border-border bg-popover" data-testid={`setup-key-row-${provider.id}`}>
      <div className="flex items-center gap-3 px-4 py-3">
        <Mark providerId={provider.id} label={provider.label} />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">{provider.label}</p>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">
            {saved ? t("first_run.connect.key_saved") : t("first_run.connect.key_only")}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <KeyToggle saved={saved} open={open} onClick={() => setOpen((o) => !o)} testId={`setup-key-row-${provider.id}-key`} />
          {saved && <ReadyMark />}
        </div>
      </div>
      {open && <KeyPanel provider={provider} onChanged={onKeyChanged} />}
    </div>
  );
}

function CommandBlock({ command }: { command: string }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // No clipboard access: the command stays selectable on screen.
    }
  }
  return (
    <div className="flex items-center justify-between gap-3 rounded-lg border border-border bg-secondary px-3 py-2 font-mono text-xs">
      <span className="min-w-0 select-all truncate">
        <span className="mr-2 text-muted-foreground">$</span>
        {command}
      </span>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label={t("first_run.connect.copy")}
        className="shrink-0 rounded p-1 text-muted-foreground transition-colors hover:bg-surface-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {copied ? <Check aria-hidden className="h-3.5 w-3.5" /> : <Copy aria-hidden className="h-3.5 w-3.5" />}
      </button>
    </div>
  );
}

export interface KeyActivation {
  /** A key (or a local brain) is there to think with. */
  hasKey: boolean;
  connecting: boolean;
  /** The plan or provider a key saved during setup switched on. */
  connected: string | null;
  partial: string | null;
  /** A saved key runs live voice (a realtime starter plan is complete). */
  liveVoice: boolean;
  /** The brain provider whose key was saved during setup. */
  savedProvider: string | null;
}

/**
 * A key saved during setup is also switched on: a starter plan that key
 * completes points live voice and its thinking model at it; any other Brain
 * key becomes the Brain when none is active yet. A key that was already
 * there is left exactly as it is.
 */
export function useKeyActivation(providers: ProviderDescriptor[]): KeyActivation {
  const [plans, setPlans] = useState<StarterPlan[]>([]);
  const [savedSlot, setSavedSlot] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [connected, setConnected] = useState<string | null>(null);
  const [partial, setPartial] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getStarterPlans()
      .then((res) => {
        if (!cancelled) setPlans(res.plans);
      })
      .catch(() => {
        // No plans (older backend): a saved key still becomes the Brain.
      });
    const onSaved = (event: Event) => {
      const detail = (event as CustomEvent<{ key?: string; action?: string }>).detail;
      if (detail?.action === "set" && typeof detail.key === "string") setSavedSlot(detail.key);
    };
    window.addEventListener("jarvis:secret-configured", onSaved);
    return () => {
      cancelled = true;
      window.removeEventListener("jarvis:secret-configured", onSaved);
    };
  }, []);

  const withKey = providers.filter((p) => (p.secret_keys?.length ?? 0) > 0 && slotEffective(p));
  const startableNow = startableProviders(providers);
  const liveVoice = plans.some((p) => planKeysComplete(p, startableNow));
  const localBrain = providers.some((p) => p.tier === "brain" && p.active && (p.secret_keys?.length ?? 0) === 0);
  const hasKey = startableNow.some(slotEffective) || localBrain;

  useEffect(() => {
    if (!savedSlot || connecting || connected) return;
    // Wait until the provider list reflects the key that was just saved.
    const landed = providers.some((p) => p.secret_keys?.includes(savedSlot) && slotEffective(p));
    if (!landed) return;
    const startable = startableProviders(providers);
    const plan = plans.find((p) => p.key_slots.some((s) => s.slot === savedSlot) && planKeysComplete(p, startable));
    let cancelled = false;
    setConnecting(true);
    void (async () => {
      try {
        if (plan) {
          await selectStarterPlan(plan.id).catch(() => undefined);
          const outcome = await applyStarterPlan(plan);
          if (cancelled) return;
          if (outcome.failed.length > 0) setPartial(outcome.failed.map((f) => f.surface).join(", "));
          setConnected(plan.label);
        } else {
          const brain = startable.find((p) => p.secret_keys.includes(savedSlot) && slotEffective(p));
          if (brain && !startable.some((p) => p.active)) await switchBrainProvider(brain.id);
          if (cancelled) return;
          setConnected(brain?.label ?? withKey.find((p) => p.secret_keys.includes(savedSlot))?.label ?? savedSlot);
        }
      } catch (e) {
        if (!cancelled) setPartial(e instanceof Error ? e.message : String(e));
      } finally {
        if (!cancelled) setConnecting(false);
      }
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedSlot, providers, plans]);

  const savedProvider = savedSlot
    ? startableNow.find((p) => p.secret_keys.includes(savedSlot) && slotEffective(p))?.id ?? null
    : null;
  return { hasKey, connecting, connected, partial, liveVoice, savedProvider };
}

function DetectedBanner({ labels }: { labels: readonly string[] }) {
  const t = useT();
  if (labels.length === 0) return null;
  return (
    <div
      data-testid="setup-detected-banner"
      className="flex items-start gap-2.5 rounded-xl border border-success/30 bg-success/10 px-4 py-3 text-sm"
    >
      <Check aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-success" />
      <div className="min-w-0 flex-1">
        <p className="font-medium text-foreground">
          {fill(t("first_run.connect.detected_banner"), { items: labels.join(", ") })}
        </p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {t("first_run.connect.detected_sub")}
        </p>
      </div>
    </div>
  );
}

function KeyStatusFooter({ activation }: { activation: KeyActivation }) {
  const t = useT();
  const { connecting, connected, partial, liveVoice, hasKey } = activation;
  return (
    <div className="space-y-1.5 pt-1 text-xs leading-relaxed text-muted-foreground" data-testid="setup-key-status">
      {connecting ? (
        <p>{t("first_run.connect.key_connecting")}</p>
      ) : connected ? (
        <p>{fill(t("first_run.connect.key_connected"), { provider: connected })}</p>
      ) : null}
      {partial && <p className="text-warning">{fill(t("first_run.connect.key_partial"), { parts: partial })}</p>}
      {hasKey && !connecting && (
        <p data-testid="setup-key-live">{liveVoice ? t("first_run.connect.live_ready") : t("first_run.connect.live_missing")}</p>
      )}
      <p className="flex items-start gap-1.5">
        <Lock aria-hidden className="mt-0.5 h-3 w-3 shrink-0" />
        {t("first_run.connect.key_security")}
      </p>
    </div>
  );
}

function bucketSubscriptions(
  specs: readonly ProviderRowSpec[],
  subStates: Record<string, SubRowState>,
  discoveredByAgent: ReadonlyMap<string, DiscoveredCli>,
  keyFor: (family: string) => ProviderDescriptor | undefined,
) {
  const readySubs: ProviderRowSpec[] = [];
  const installedSignInSubs: ProviderRowSpec[] = [];
  const moreSubs: ProviderRowSpec[] = [];
  for (const spec of specs) {
    const sub = subStates[spec.id] ?? INITIAL_SUB;
    const discovered = discoveredByAgent.get(spec.agent);
    const kp = keyFor(spec.keyFamily);
    const signedIn = sub.phase === "ready" || discovered?.signedIn === true;
    const keySaved = Boolean(kp && slotEffective(kp));
    const installed = sub.status?.installed ?? discovered?.installed ?? false;
    if (signedIn || keySaved) readySubs.push(spec);
    else if (installed) installedSignInSubs.push(spec);
    else moreSubs.push(spec);
  }
  return { readySubs, installedSignInSubs, moreSubs };
}

function bucketDiscoveredClis(
  clis: readonly DiscoveredCli[],
  subAgents: ReadonlySet<string>,
) {
  const readyClis: DiscoveredCli[] = [];
  const unverifiedClis: DiscoveredCli[] = [];
  const needsLoginClis: DiscoveredCli[] = [];
  const moreClis: DiscoveredCli[] = [];
  for (const cli of clis) {
    if (subAgents.has(cli.agent)) continue;
    const state = cliConnectionState(cli);
    if (state === "ready") readyClis.push(cli);
    else if (state === "unverified") unverifiedClis.push(cli);
    else if (state === "needs_login") needsLoginClis.push(cli);
    else moreClis.push(cli);
  }
  return { readyClis, unverifiedClis, needsLoginClis, moreClis };
}

/**
 * The connect body: detects all coding CLIs, API keys, and local Ollama on
 * open and reports readiness so the first screen can offer "Start coding".
 */
export function ConnectStep({
  onConnectedChange,
  onPick,
}: {
  onConnectedChange: (any: boolean, checking?: boolean, hasUnverified?: boolean) => void;
  /** What the person just connected here; the first chat starts on it. */
  onPick: (pick: FirstSeatPick) => void;
}) {
  const t = useT();
  const { providers, refetch } = useProviders();
  const activation = useKeyActivation(providers);
  const startable = useMemo(() => startableProviders(providers), [providers]);

  const [discoveredClis, setDiscoveredClis] = useState<DiscoveredCli[]>([]);
  const [ollamaProbe, setOllamaProbe] = useState<OllamaProbeState>({ ready: false, label: null });
  const [envChecking, setEnvChecking] = useState(true);
  const [localQuickstartReady, setLocalQuickstartReady] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [openKeys, setOpenKeys] = useState<Record<string, boolean>>({});
  const [openInstalls, setOpenInstalls] = useState<Record<string, boolean>>({});

  const refreshEnv = useCallback(async () => {
    const result = await fetchDiscoveredEnvironment();
    setDiscoveredClis(result.clis);
    setOllamaProbe(result.ollama);
    setEnvChecking(false);
  }, []);

  useEffect(() => {
    let active = true;
    void fetchDiscoveredEnvironment().then((result) => {
      if (!active) return;
      setDiscoveredClis(result.clis);
      setOllamaProbe(result.ollama);
      setEnvChecking(false);
    });
    return () => {
      active = false;
    };
  }, []);

  const subs = useAllSubscriptions(PROVIDER_ROWS, refreshEnv);
  const onKeyChanged = useCallback(() => void refetch(), [refetch]);

  const discoveredByAgent = useMemo(
    () => new Map(discoveredClis.map((cli) => [cli.agent, cli])),
    [discoveredClis],
  );
  const subAgentSet = useMemo(() => new Set(PROVIDER_ROWS.map((r) => r.agent)), []);
  const rowFamilies = useMemo(() => new Set(PROVIDER_ROWS.map((r) => r.keyFamily)), []);
  const keyFor = useCallback(
    (family: string) => startable.find((p) => providerFamily(p.id) === family),
    [startable],
  );
  const others = useMemo(
    () => startable.filter((p) => !rowFamilies.has(providerFamily(p.id) ?? "")),
    [startable, rowFamilies],
  );

  const { readySubs, installedSignInSubs, moreSubs } = useMemo(
    () => bucketSubscriptions(PROVIDER_ROWS, subs.states, discoveredByAgent, keyFor),
    [subs.states, discoveredByAgent, keyFor],
  );
  const { readyClis, unverifiedClis, needsLoginClis, moreClis } = useMemo(
    () => bucketDiscoveredClis(discoveredClis, subAgentSet),
    [discoveredClis, subAgentSet],
  );

  const readyOthers = useMemo(() => others.filter(slotEffective), [others]);
  const moreOthers = useMemo(() => others.filter((p) => !slotEffective(p)), [others]);
  const localBrain = useMemo(
    () => providers.some((p) => p.tier === "brain" && p.active && (p.secret_keys?.length ?? 0) === 0),
    [providers],
  );
  const localReady = localQuickstartReady || localBrain || ollamaProbe.ready;

  const readyLabels = useMemo(() => {
    const labels: string[] = [
      ...readySubs.map((spec) =>
        subscriptionRowLabel(
          spec,
          subs.states[spec.id] ?? INITIAL_SUB,
          discoveredByAgent.get(spec.agent),
          keyFor(spec.keyFamily),
        ),
      ),
      ...readyClis.map((cli) => cli.label),
      ...readyOthers.map((p) => p.label),
    ];
    if (localReady) labels.push(ollamaProbe.label ? `Ollama (${ollamaProbe.label})` : "Ollama");
    return labels;
  }, [readySubs, readyClis, readyOthers, localReady, ollamaProbe.label, discoveredByAgent, subs.states, keyFor]);

  const anything = readyLabels.length > 0 || activation.hasKey;
  const hasUnverified = unverifiedClis.length > 0;
  const checking = subs.initialChecking || envChecking;
  const hasSignInRows = installedSignInSubs.length > 0 || needsLoginClis.length > 0;
  const hasDetected = readyLabels.length > 0 || hasUnverified || hasSignInRows;
  const hasReadyRows = readySubs.length > 0 || readyClis.length > 0 || readyOthers.length > 0;
  const hasMoreToggle = hasDetected || moreClis.length > 0 || moreOthers.length > 0;

  useEffect(() => {
    onConnectedChange(anything, checking, hasUnverified);
  }, [anything, checking, hasUnverified, onConnectedChange]);

  const { savedProvider } = activation;
  useEffect(() => {
    if (savedProvider) onPick({ provider: savedProvider });
  }, [savedProvider, onPick]);

  const toggleKey = (id: string) => setOpenKeys((prev) => ({ ...prev, [id]: !prev[id] }));
  const toggleInstall = (id: string) => setOpenInstalls((prev) => ({ ...prev, [id]: !prev[id] }));
  const onLocalReady = (plan: QuickstartPlan) => {
    setLocalQuickstartReady(true);
    onPick({ provider: "ollama", model: plan.model });
    void refetch();
  };

  const renderSubRow = (spec: ProviderRowSpec) => (
    <ProviderRow
      key={spec.id}
      spec={spec}
      sub={subs.states[spec.id] ?? INITIAL_SUB}
      discovered={discoveredByAgent.get(spec.agent)}
      keyProvider={keyFor(spec.keyFamily)}
      keyOpen={Boolean(openKeys[spec.id])}
      installOpen={Boolean(openInstalls[spec.id])}
      onToggleKey={() => toggleKey(spec.id)}
      onToggleInstall={() => toggleInstall(spec.id)}
      onConnect={() => void subs.connect(spec).then((ready) => ready && onPick({ provider: spec.agent }))}
      onCheckAgain={() => void subs.checkAgain(spec)}
      onKeyChanged={onKeyChanged}
    />
  );

  if (checking) {
    return (
      <div className="space-y-4">
        <div
          data-testid="setup-connect-checking"
          className="flex items-center gap-2.5 rounded-xl border border-border bg-popover px-4 py-4 text-sm text-muted-foreground"
        >
          <Loader2 aria-hidden className="h-4 w-4 animate-spin" />
          <span>{t("first_run.connect.checking")}</span>
        </div>
        <KeyStatusFooter activation={activation} />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <DetectedBanner labels={readyLabels} />

      {hasReadyRows && (
        <div className="space-y-1.5" data-testid="setup-ready-group">
          {readySubs.map(renderSubRow)}
          {readyClis.map((cli) => (
            <DiscoveredCliRow key={cli.agent} cli={cli} onCheckAgain={() => void refreshEnv()} />
          ))}
          {readyOthers.map((p) => (
            <KeyOnlyRow key={p.id} provider={p} onKeyChanged={onKeyChanged} />
          ))}
        </div>
      )}

      {hasUnverified && (
        <div className="space-y-1.5" data-testid="setup-unverified-clis">
          <p className="px-0.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">
            {t("first_run.connect.group_unverified")}
          </p>
          {unverifiedClis.map((cli) => (
            <DiscoveredCliRow key={cli.agent} cli={cli} onCheckAgain={() => void refreshEnv()} />
          ))}
        </div>
      )}

      {hasSignInRows && (
        <div className="space-y-1.5" data-testid="setup-installed-signin">
          <p className="px-0.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">
            {t("first_run.connect.group_installed_signin")}
          </p>
          {installedSignInSubs.map(renderSubRow)}
          {needsLoginClis.map((cli) => (
            <DiscoveredCliRow key={cli.agent} cli={cli} onCheckAgain={() => void refreshEnv()} />
          ))}
        </div>
      )}

      {!hasDetected && (
        <div className="space-y-1.5">
          {moreSubs.map(renderSubRow)}
          <LocalModelQuickstart className="mt-1" onReady={onLocalReady} />
        </div>
      )}

      {hasMoreToggle && (
        <div className="pt-0.5">
          <button
            type="button"
            onClick={() => setMoreOpen((o) => !o)}
            aria-expanded={moreOpen}
            data-testid="setup-more-providers"
            className="group flex items-center gap-1.5 rounded text-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ChevronRight aria-hidden className={cn("h-3.5 w-3.5 transition-transform", moreOpen && "rotate-90")} />
            {t(hasDetected ? "first_run.connect.more_with_local" : "first_run.connect.more")}
          </button>
          {moreOpen && (
            <div className="mt-2 space-y-1.5">
              {hasDetected && moreSubs.map(renderSubRow)}
              {moreClis.map((cli) => (
                <DiscoveredCliRow key={cli.agent} cli={cli} onCheckAgain={() => void refreshEnv()} />
              ))}
              {moreOthers.map((p) => (
                <KeyOnlyRow key={p.id} provider={p} onKeyChanged={onKeyChanged} />
              ))}
              {hasDetected && <LocalModelQuickstart className="mt-1" onReady={onLocalReady} />}
            </div>
          )}
        </div>
      )}

      <KeyStatusFooter activation={activation} />
    </div>
  );
}
