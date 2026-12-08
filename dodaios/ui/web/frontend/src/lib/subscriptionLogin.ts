import { create } from "zustand";
import {
  codexLogout,
  loginAntigravity,
  loginClaude,
  logoutAntigravity,
  logoutClaude,
  startCodexLogin,
} from "@/hooks/useProviders";
import { fetchAgentProviderPrefs, saveAgentProviderPrefs, toggled } from "@/lib/agentProviderPrefs";
import {
  SUBSCRIPTION_CHANGED,
  pollUntilConnected,
  readSubscriptionConnected,
  subscriptionStatusUrl,
  type SubscriptionKind,
} from "@/lib/providerFamilies";
import { useEventStore } from "@/store/events";

/**
 * Signing in to a coding agent's subscription, the same way wherever it
 * starts: the API Keys page and the model picker share this state, so a
 * sign-in begun in one shows as running in the other. It lives outside React
 * because the picker closes while the person is in the browser.
 */

interface SubscriptionCli {
  /** The short name a message uses. */
  name: string;
  login: () => Promise<void>;
  logout: () => Promise<void>;
  /** The route that checks the installed CLI. */
  test: string;
  /** Where the person finishes the sign-in. */
  where: "browser" | "terminal";
  /** The agents' rows when the plan and the company's API key have one each. */
  rows?: { plan: string; key: string };
}

/** Runs a login route and turns a refusal into its own words. */
async function postLogin(url: string): Promise<void> {
  const res = await fetch(url, { method: "POST" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail ?? `HTTP ${res.status}`);
}

/** Starts the interactive Grok Build sign-in (POST /api/grok-build/login). */
async function loginGrokBuild(): Promise<void> {
  const res = await fetch("/api/grok-build/login", { method: "POST" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = body.detail;
    throw new Error(
      typeof detail === "object" && detail?.message
        ? detail.message
        : detail ?? `HTTP ${res.status}`,
    );
  }
}

/** Disconnects the Grok Build subscription login (POST /api/grok-build/logout). */
async function logoutGrokBuild(): Promise<void> {
  const res = await fetch("/api/grok-build/logout", { method: "POST" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.detail ?? `HTTP ${res.status}`);
  }
}

/** Each subscription login: its short name and the vendor CLI's own flows. */
export const SUBSCRIPTION_CLI: Record<SubscriptionKind, SubscriptionCli> = {
  codex: { name: "Codex", login: () => startCodexLogin(), logout: () => codexLogout(), test: "/api/codex/test", where: "browser", rows: { plan: "openai-codex", key: "openai" } },
  claude_cli: { name: "Claude", login: loginClaude, logout: logoutClaude, test: "/api/claude/test", where: "terminal" },
  antigravity: { name: "Antigravity", login: loginAntigravity, logout: logoutAntigravity, test: "/api/antigravity/test", where: "terminal", rows: { plan: "antigravity", key: "gemini" } },
  // Its own sign-in menu (Grok or Cursor account) opens in the terminal first.
  grok_build: { name: "Grok Build", login: loginGrokBuild, logout: logoutGrokBuild, test: "/api/grok-build/test", where: "terminal", rows: { plan: "grok-build", key: "grok" } },
  devin: { name: "Devin", login: () => postLogin("/api/devin/login"), logout: () => postLogin("/api/devin/logout"), test: "/api/devin/test", where: "terminal" },
};

const KIND_OF_RUNNER: Record<string, SubscriptionKind> = {
  "claude-cli": "claude_cli",
  "codex-cli": "codex",
  "agy-cli": "antigravity",
  "grok-cli": "grok_build",
  "devin-cli": "devin",
};

/** The subscription a seat's runner signs in with; null when it has none here. */
export function subscriptionOfRunner(runner: string): SubscriptionKind | null {
  return KIND_OF_RUNNER[runner] ?? null;
}

export type LoginStep = "login" | "waiting" | "logout";

/** How long a sign-in may take: an account choice, a password, a second factor. */
const LOGIN_MAX_MS = 180_000;

export const useSubscriptionLogins = create<{ steps: Partial<Record<SubscriptionKind, LoginStep>> }>(() => ({ steps: {} }));

function setStep(kind: SubscriptionKind, step: LoginStep | undefined): void {
  useSubscriptionLogins.setState(({ steps }) => ({ steps: { ...steps, [kind]: step } }));
}

function announceChange(kind: SubscriptionKind): void {
  window.dispatchEvent(new CustomEvent(SUBSCRIPTION_CHANGED, { detail: { kind } }));
}

/**
 * Let the agents use the plan that was just connected. Turning a company on
 * while only its key works switches the plan's row off; left that way, a new
 * login would stay unused and the API Keys page would show the key alone. The
 * key stays on, and a company that is off as a whole stays off.
 */
async function offerPlanToAgents(rows: { plan: string; key: string }): Promise<void> {
  const { disabled } = await fetchAgentProviderPrefs();
  if (!disabled.includes(rows.plan) || disabled.includes(rows.key)) return;
  await saveAgentProviderPrefs({ disabled: toggled(disabled, [rows.plan], true) });
}

type Translate = (key: string) => string;

/** Start the CLI's own sign-in and wait until it reports the login. */
export async function connectSubscription(kind: SubscriptionKind, t: Translate): Promise<void> {
  if (useSubscriptionLogins.getState().steps[kind]) return;
  const cli = SUBSCRIPTION_CLI[kind];
  const { pushToast } = useEventStore.getState();
  setStep(kind, "login");
  try {
    const url = subscriptionStatusUrl(kind);
    if (!await readSubscriptionConnected(url, 5000)) {
      await cli.login();
      pushToast("info", t(`providers_page.login_started_${cli.where}`));
      setStep(kind, "waiting");
      if (!await pollUntilConnected(url, () => undefined, { maxMs: LOGIN_MAX_MS })) {
        pushToast("error", t("plugins_view.err_timeout"));
        return;
      }
    }
    pushToast("success", t("providers_page.login_done").replace("{0}", cli.name));
    if (cli.rows) await offerPlanToAgents(cli.rows);
  } catch (cause) {
    pushToast("error", (cause as Error).message);
  } finally {
    setStep(kind, undefined);
    // Also after a timeout: the login may have landed since the last read.
    announceChange(kind);
  }
}

export async function disconnectSubscription(kind: SubscriptionKind, t: Translate): Promise<void> {
  if (useSubscriptionLogins.getState().steps[kind]) return;
  const cli = SUBSCRIPTION_CLI[kind];
  const { pushToast } = useEventStore.getState();
  setStep(kind, "logout");
  try {
    await cli.logout();
    pushToast("info", t("providers_page.logout_done").replace("{0}", cli.name));
  } catch (cause) {
    pushToast("error", (cause as Error).message);
  } finally {
    setStep(kind, undefined);
    announceChange(kind);
  }
}
