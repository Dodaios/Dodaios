import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { passDevinGates, useDevinGate } from "@/store/devinGate";
import { DevinGateHost } from "./DevinGateHost";

const DIGEST_A = "a".repeat(64);
const DIGEST_B = "b".repeat(64);

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

interface State {
  signed_in?: boolean | null;
  trust?: boolean;
  digest?: string;
  warnings?: string[];
  choiceRequired?: boolean;
  confirm?: boolean;
}

function state({ signed_in = true, trust = false, digest = DIGEST_A, warnings = [], choiceRequired = false, confirm = false }: State = {}) {
  return {
    mode: "ask",
    signed_in,
    folder_trust: { required: trust, settings_digest: digest },
    cloud: {
      session_id: "",
      url: "",
      end_confirmed: false,
      may_still_be_working: false,
      history_choice: "",
      history_decided_through_seq: 7,
      history_choice_required: choiceRequired,
      repository_warnings: warnings,
      repository_check_digest: digest,
      send_confirmation_required: confirm,
    },
  };
}

let puts: { url: string; body: Record<string, unknown> }[];

/** Each GET answers the next state; each PUT answers the next status. */
function serve(states: ReturnType<typeof state>[], statuses: number[] = []) {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PUT") {
      puts.push({ url, body: JSON.parse(String(init.body)) });
      const status = statuses.shift() ?? 200;
      return json(status === 200 ? { trusted: true, recorded: true } : { detail: "changed" }, status);
    }
    return json(states.length > 1 ? states.shift() : states[0]);
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

const local = { session_id: "s1", provider: "devin", cwd: "C:\\Repo" };
const cloud = { session_id: "s1", provider: "devin-cloud", cwd: "C:\\Repo" };

/** The gate's outcome once settled: "sent" lets the message go, "held" keeps it. */
function start(session: typeof local) {
  const outcome = { value: "pending" };
  const done = passDevinGates(session).then(
    () => { outcome.value = "sent"; },
    () => { outcome.value = "held"; },
  );
  return { outcome, done };
}

const click = async (name: string) => {
  const button = await screen.findByRole("button", { name });
  await act(async () => { fireEvent.click(button); });
};

beforeEach(() => {
  puts = [];
  useDevinGate.setState({ question: null });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Devin send gates", () => {
  it("asks nothing for another coding agent", async () => {
    const fetch = serve([state({ trust: true })]);

    await passDevinGates({ session_id: "s1", provider: "claude-api", cwd: "" });

    expect(fetch).not.toHaveBeenCalled();
  });

  it("asks to trust the folder's settings and sends once trusted", async () => {
    render(<DevinGateHost />);
    serve([state({ trust: true }), state()]);
    const { outcome, done } = start(local);

    expect(await screen.findByText("C:\\Repo")).toBeTruthy();
    await click("Trust these settings");
    await done;

    expect(outcome.value).toBe("sent");
    expect(puts).toEqual([
      { url: "/api/agent-chat/sessions/s1/devin/folder-trust", body: { settings_digest: DIGEST_A } },
    ]);
  });

  it("keeps the message when the person cancels, and records nothing", async () => {
    render(<DevinGateHost />);
    serve([state({ trust: true })]);
    const { outcome, done } = start(local);

    await click("Cancel");
    await done;

    expect(outcome.value).toBe("held");
    expect(puts).toEqual([]);
  });

  it("asks again about the current settings after they changed", async () => {
    render(<DevinGateHost />);
    serve([state({ trust: true }), state({ trust: true, digest: DIGEST_B }), state()], [409, 200]);
    const { outcome, done } = start(local);

    await click("Trust these settings");
    await screen.findByText("Something changed while you were deciding. Check again.");
    await click("Trust these settings");
    await done;

    expect(outcome.value).toBe("sent");
    expect(puts.map((put) => put.body.settings_digest)).toEqual([DIGEST_A, DIGEST_B]);
  });

  it("lists what stays behind and records the history answer before a Cloud send", async () => {
    render(<DevinGateHost />);
    serve([
      state({ warnings: ["unpushed_commits", "untracked_files"], choiceRequired: true, confirm: true }),
      state(),
    ]);
    const { outcome, done } = start(cloud);

    expect(await screen.findByText("Commits that were never pushed")).toBeTruthy();
    expect(screen.getByText("New files that are not in the repository")).toBeTruthy();
    expect(screen.getByText(/Uncommitted changes stay on this computer/)).toBeTruthy();
    // Nothing is chosen for the person.
    expect((screen.getByRole("button", { name: "Send task anyway" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: "Start without them" }));
    await click("Send task anyway");
    await done;

    expect(outcome.value).toBe("sent");
    expect(puts).toEqual([
      {
        url: "/api/agent-chat/sessions/s1/devin/cloud-consent",
        body: {
          history_choice: "omit",
          history_decided_through_seq: 7,
          repository_warnings: ["unpushed_commits", "untracked_files"],
          repository_check_digest: DIGEST_A,
        },
      },
    ]);
  });

  it("does not ask again once the person has answered this check", async () => {
    render(<DevinGateHost />);
    serve([state({ warnings: ["no_remote"], confirm: false })]);

    await passDevinGates(cloud);

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(puts).toEqual([]);
  });

  it("holds the message while Devin is signed out", async () => {
    render(<DevinGateHost />);
    serve([state({ signed_in: false, trust: true })]);
    const { outcome, done } = start(local);

    expect(await screen.findByText("Devin needs signing in")).toBeTruthy();
    await click("Cancel");
    await done;

    expect(outcome.value).toBe("held");
    expect(puts).toEqual([]);
  });

  it("lets the backend decide when the sign-in cannot be read", async () => {
    render(<DevinGateHost />);
    serve([state({ signed_in: null })]);

    await waitFor(() => expect(passDevinGates(local)).resolves.toBeUndefined());
  });
});
