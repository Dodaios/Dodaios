import { create } from "zustand";

import { translate } from "@/i18n";
import {
  type DevinCloudState,
  fetchDevinState,
  recordDevinCloudConsent,
  trustDevinFolder,
} from "@/lib/devinApi";

/** false: hold the message. "ok": go on. "send"/"omit": the history answer. */
export type DevinAnswer = false | "ok" | "send" | "omit";

interface Asked {
  /** The previous answer was about something that has changed since. */
  stale: boolean;
  answer: (value: DevinAnswer) => void;
}

/** The one question a Devin send is waiting on. */
export type DevinQuestion =
  | (Asked & { kind: "sign_in" })
  | (Asked & { kind: "trust"; folder: string })
  | (Asked & { kind: "cloud"; cloud: DevinCloudState });

export const useDevinGate = create<{ question: DevinQuestion | null }>(() => ({ question: null }));

type Wanted =
  | { kind: "sign_in" }
  | { kind: "trust"; folder: string }
  | { kind: "cloud"; cloud: DevinCloudState };

function ask(wanted: Wanted, stale: boolean): Promise<DevinAnswer> {
  // A newer send replaces an open question; the older message stays unsent.
  useDevinGate.getState().question?.answer(false);
  return new Promise((resolve) => {
    const question: DevinQuestion = {
      ...wanted,
      stale,
      answer: (value) => {
        if (useDevinGate.getState().question === question) useDevinGate.setState({ question: null });
        resolve(value);
      },
    };
    useDevinGate.setState({ question });
  });
}

const held = () => new Error(translate("devin.nothing_sent"));

/**
 * Resolve once a Devin send may go to the backend; reject to keep the message.
 * The backend checks every gate again, so a race here starts nothing.
 */
export async function passDevinGates(
  session: { session_id: string; provider: string; cwd: string } | null | undefined,
): Promise<void> {
  if (!session || (session.provider !== "devin" && session.provider !== "devin-cloud")) return;
  const { session_id: id, provider, cwd } = session;
  let stale = false;
  for (;;) {
    const state = await fetchDevinState(id);
    if (!state) return;
    if (state.signed_in === false) {
      await ask({ kind: "sign_in" }, false);
      throw held();
    }
    if (provider === "devin" && state.folder_trust.required) {
      if (!(await ask({ kind: "trust", folder: cwd }, stale))) throw held();
      stale = !(await trustDevinFolder(id, state.folder_trust.settings_digest));
      continue;
    }
    if (provider === "devin-cloud" && state.cloud.send_confirmation_required) {
      const choice = await ask({ kind: "cloud", cloud: state.cloud }, stale);
      if (choice !== "send" && choice !== "omit") throw held();
      stale = !(await recordDevinCloudConsent(id, state.cloud, choice));
      continue;
    }
    return;
  }
}
