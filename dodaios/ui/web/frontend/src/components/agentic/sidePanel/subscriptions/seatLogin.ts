import { create } from "zustand";
import { fill, translate } from "@/i18n";
import {
  cancelLoginFlow,
  createAgentAccount,
  deleteAgentAccount,
  fetchAgentAccounts,
  getLoginFlow,
  loginAgentAccount,
  startLoginFlow,
  type AccountPlatformGroup,
  type LoginFlowState,
} from "@/lib/agentAccountsApi";
import { SUBSCRIPTION_CHANGED } from "@/lib/subscriptionEvents";
import { useEventStore } from "@/store/events";

/**
 * Adding a subscription from the side panel: one seat, one sign-in at a time.
 *
 * It lives outside React because the tab unmounts as soon as another tab of the
 * panel comes forward, and the browser the person signs in with can be that tab.
 */
export interface SeatLogin {
  platform: string;
  tool: string;
  /** The name a seat minted here gets; the row itself shows the account's email. */
  label: string;
  /** The seat being signed in; null until it exists. */
  accountId: string | null;
  /** Whether this sign-in minted the seat, so giving up removes it again. */
  created: boolean;
  /** Null while the CLI's sign-in is being started. */
  flow: LoginFlowState | null;
  /** The email of a subscription that was already connected, once the new login turns out to be the same one. */
  duplicate: string;
}

const POLL_MS = 1200;

export const useSeatLogin = create<{ login: SeatLogin | null }>(() => ({ login: null }));

const current = () => useSeatLogin.getState().login;
const patch = (change: Partial<SeatLogin>) =>
  useSeatLogin.setState(({ login }) => ({ login: login && { ...login, ...change } }));
const toast = (kind: "success" | "info" | "error", text: string) =>
  useEventStore.getState().pushToast(kind, text);
function announce(kind: string): void {
  window.dispatchEvent(new CustomEvent(SUBSCRIPTION_CHANGED, { detail: { kind } }));
}

/** The first free "<tool> 2", "<tool> 3", …: the CLI's own login is number one. */
function freeLabel(group: AccountPlatformGroup, tool: string): string {
  const taken = new Set(group.accounts.map((account) => account.label));
  let number = 2;
  while (taken.has(`${tool} ${number}`)) number += 1;
  return `${tool} ${number}`;
}

/** Start adding a subscription of one CLI. Does nothing while another one is being added. */
export async function addSeat(group: AccountPlatformGroup): Promise<void> {
  if (current()) return;
  const tool = group.display_name || group.platform;
  // The CLI's own login comes first, and a seat left without a login is
  // finished rather than joined by a second empty one.
  const open = group.accounts.find((account) => !account.connected && (account.builtin || !account.email));
  useSeatLogin.setState({
    login: {
      platform: group.platform, tool, label: freeLabel(group, tool),
      accountId: open?.id ?? null, created: false, flow: null, duplicate: "",
    },
  });
  await signIn();
}

async function seatId(login: SeatLogin): Promise<string> {
  if (login.accountId) return login.accountId;
  const { account } = await createAgentAccount(login.platform, login.label);
  patch({ accountId: account.id, created: true });
  return account.id;
}

/** Start the sign-in, or start it again after it failed. */
export async function signIn(): Promise<void> {
  const login = current();
  if (!login) return;
  patch({ flow: null, duplicate: "" });
  try {
    const flow = await startLoginFlow(await seatId(login));
    patch({ flow });
    void follow(flow.flow_id);
  } catch (cause) {
    fail((cause as Error).message);
  }
}

/** The stated way out when the in-app sign-in cannot run: the CLI's own terminal window. */
export async function signInInTerminal(): Promise<void> {
  const login = current();
  if (!login) return;
  patch({ flow: null });
  try {
    const { message } = await loginAgentAccount(await seatId(login));
    toast("info", message);
    useSeatLogin.setState({ login: null });
  } catch (cause) {
    fail((cause as Error).message);
  }
}

/** Show a refusal in the same box as a sign-in that failed, with the same ways out. */
function fail(message: string): void {
  const login = current();
  if (!login) return;
  patch({
    flow: {
      flow_id: "", account_id: login.accountId ?? "", platform: login.platform, label: login.label,
      status: "failed", url: null, code_expected: false, message, tail: "", finished: true,
    },
  });
}

async function follow(flowId: string): Promise<void> {
  for (;;) {
    await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
    if (!running(flowId)) return;
    try {
      receive(await getLoginFlow(flowId));
    } catch (cause) {
      if (running(flowId)) fail((cause as Error).message);
    }
  }
}

function running(flowId: string): boolean {
  const flow = current()?.flow;
  return flow?.flow_id === flowId && !flow.finished;
}

/** Take in what the backend says about the running sign-in. */
export function receive(flow: LoginFlowState): void {
  if (!running(flow.flow_id)) return;
  patch({ flow });
  if (flow.status === "success") void finish(flow);
}

async function finish(flow: LoginFlowState): Promise<void> {
  let email = "";
  let twin = false;
  try {
    const { platforms } = await fetchAgentAccounts();
    const accounts = platforms.find((group) => group.platform === flow.platform)?.accounts ?? [];
    email = accounts.find((account) => account.id === flow.account_id)?.email ?? "";
    const same = email.trim().toLowerCase();
    twin = !!same && accounts.some((account) => account.id !== flow.account_id && account.connected
      && account.email?.trim().toLowerCase() === same);
  } catch (cause) {
    // The login is stored either way; only its name is missing from the message.
    console.debug("signed-in account could not be read", cause);
  }
  announce(flow.platform);
  if (current()?.flow?.flow_id !== flow.flow_id) return;
  if (twin && current()?.created) {
    patch({ duplicate: email });
    return;
  }
  useSeatLogin.setState({ login: null });
  toast("success", fill(translate("ide_side_panel.subscriptions.add.done"), { account: email || flow.label }));
}

/** Give up: stop the sign-in and take back the seat it minted. */
export async function cancelSeatLogin(): Promise<void> {
  const login = current();
  if (!login) return;
  useSeatLogin.setState({ login: null });
  try {
    if (login.flow && !login.flow.finished) {
      const last = await cancelLoginFlow(login.flow.flow_id);
      // The login landed just before the cancel: it is real, so it stays.
      if (last.status === "success") {
        announce(login.platform);
        return;
      }
    }
    if (login.created && login.accountId) await deleteAgentAccount(login.accountId);
  } catch (cause) {
    toast("error", (cause as Error).message);
  }
}

/** Keep a login that repeats a connected account: one address can hold two plans. */
export function keepDuplicate(): void {
  useSeatLogin.setState({ login: null });
}

/** Drop the login that repeats a connected account and sign in once more. */
export async function replaceDuplicate(): Promise<void> {
  const login = current();
  if (!login?.accountId || !login.duplicate) return;
  patch({ flow: null, duplicate: "" });
  try {
    await deleteAgentAccount(login.accountId, true);
    patch({ accountId: null, created: false });
    announce(login.platform);
  } catch (cause) {
    return fail((cause as Error).message);
  }
  await signIn();
}
