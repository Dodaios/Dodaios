import { conversationHistory } from "../home/conversationHistory";
import { DodaiosMessageRow } from "../dodaiosChat/DodaiosMessageRow";
import { withoutSuppressedDodaiosNotices } from "../dodaiosChat/dodaiosNotices";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { loadUiLocale, useI18nStore } from "@/i18n";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { useAgentChatStore } from "@/store/agentChat";
import { AgentTimeline } from "../agentchat/AgentTimeline";
import { EMPTY_TIMELINE, reduceEvent, reduceEvents, type Timeline } from "../agentchat/reduce";
import { openCodingThread } from "./threads/openCodingThread";

vi.mock("./threads/openCodingThread", async importOriginal => ({
  ...await importOriginal<typeof import("./threads/openCodingThread")>(),
  openCodingThread: vi.fn(),
}));

let seq = 0;
const notice = (payload: Record<string, unknown>): AgentChatEvent => ({
  kind: "notice", seq: ++seq, ts_ms: seq * 1000, payload,
});
const decision = { id: "D17", rule: "Use UTC", reason: "Stable sorting", source_ev: "ev:9", paths: ["src/clocks/"] };
const warning = {
  kind: "pushback_warning", reason: "decision_conflict", question: "Server boilerplate",
  paths: ["clock.py"], conflicts: [{ decision, evidence: "Use local time" }],
};
const run = { run_id: "job_4", session_id: "worker" };
const drift = {
  ...run, kind: "drift_detected", turn_id: "turn2", reason: "repeated_failure",
  count: 3, actions: ["pause", "steer", "switch_model"],
};
const retry = {
  ...run, kind: "follow_up_sent", iteration: 0, template: "T2", rules: ["C2"], paths: ["test_clock.py"],
  scan_findings: [{ rule: "C2", path: "test_clock.py", line: 42 }],
};
const summary = {
  ...run, kind: "senior_handoff", verdict: "local_verified", scan_status: "clean", files: 2,
  outcome: "Handled missing keys.", changed: "Server boilerplate", caught_and_verified: ["Server boilerplate"], needs_user_call: ["Server boilerplate"],
  paths: ["clock.py", "test_clock.py"], commit: "abc123", added: 5, deleted: 2,
  interventions: [retry], decisions: [decision], decision_refs: [decision.id],
  review_status: "approve", reviewed_lines: ["clock.py:18"],
  local_checks: [{ command: "pytest", duration_ms: 52, exit_code: 0, status: "passed" }],
};
const timeline = (events: AgentChatEvent[]) => reduceEvents(EMPTY_TIMELINE, events);
const chat = (state: Timeline) => (
  <AgentTimeline items={state.items} bubbles assistantName="Lead" providerLabel={id => id} onDecide={() => undefined} />
);
afterEach(() => {
  cleanup();
  seq = 0;
  useAgentChatStore.setState({ activeSessionId: null });
  useI18nStore.getState().setUi("en", { push: false });
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("keeps the run's intervention visible and replaces the pending result on replay and live delivery", async () => {
  const events = [notice(warning), notice(retry)];
  const current = timeline(events);
  const view = render(chat(current));
  const card = await screen.findByTestId("pushback_warning");
  expect(card.textContent).toContain("Use UTC");
  expect(card.textContent).toContain("preserve the recorded rule");
  const step = screen.getByTestId("follow_up_sent");
  expect(step.textContent).toContain("C2 · Skipped test");
  expect(step.textContent).toContain("Awaiting retry result");
  const final = notice(summary);
  const updated = reduceEvent(current, final);
  view.rerender(chat(updated));
  expect(step.textContent).toContain("Retry · Verified locally");
  expect(timeline([...events, final])).toEqual(updated);
  const handoff = screen.getByTestId("senior_handoff");
  expect(within(handoff).getAllByRole("heading").map(h => h.textContent))
    .toEqual(["Changed", "Caught & Verified", "Needs your call"]);
  expect(handoff.textContent).toContain("No CI result is available.");
  expect(handoff.textContent).toContain("Agent reports “Handled missing keys.”");
  expect(handoff.textContent).toContain("Local checks · 1/1 passed");
  fireEvent.click(within(handoff).getByText("Diff & decision history"));
  expect(handoff.querySelector("details")?.open).toBe(true);
  for (const fact of ["Stable sorting", "D17", "ev:9", "src/clocks/", "clock.py:18", "test_clock.py:42", "pytest", "52 ms", "abc123"]) {
    expect(handoff.textContent).toContain(fact);
  }
});

it("keeps a long review compact and preserves every citation and fix on expansion", async () => {
  const findings = [
    { file: "clock.py", line: 18, problem: "Missing offset. ".repeat(20), fix: "Include the offset" },
    { file: "adapter.py", line: 42, problem: "Dropped timestamp", fix: "Keep it" },
  ];
  const objection = { ...retry, template: "T3", rules: [], paths: [], scan_findings: [], findings };
  render(chat(timeline([notice(objection), notice({ ...summary, interventions: [objection] })])));
  const step = await screen.findByTestId("follow_up_sent");
  const details = step.querySelector("details")!;
  const header = details.querySelector("summary")!;
  expect(details.open).toBe(false);
  expect(header.textContent).toContain("clock.py:18");
  expect(header.textContent).toContain("and 1 more");
  expect(header.textContent!.length).toBeLessThan(160);
  fireEvent.click(header);
  expect(details.open).toBe(true);
  for (const fragment of ["Include the offset", "adapter.py:42", "Keep it"]) {
    expect(details.textContent).toContain(fragment);
    expect(screen.getByTestId("senior_handoff").querySelector("details")?.textContent).toContain(fragment);
  }
});

it("ties each retry result to the right run and only the final retry to the verdict", async () => {
  render(chat(timeline([
    notice(retry), notice({ ...retry, run_id: "job_5" }),
    notice({ ...retry, iteration: 1, template: "T1", rules: [], checks: ["type-check"] }),
    notice({ ...summary, verdict: "failed", reason_code: "ci_failed", ci_status: "failing", ci_failing: ["type-check"] }),
  ])));
  const steps = await screen.findAllByTestId("follow_up_sent");
  expect(steps[0].textContent).toContain("Sent back again");
  expect(steps[1].textContent).toContain("Awaiting retry result");
  expect(steps[2].textContent).toContain("type-check");
  expect(steps[2].textContent).toContain("Retry · Failed");
  expect(screen.getByTestId("senior_handoff").textContent).toContain("CI failed");
});

it.each(["en", "de", "es", "pt", "zh"] as const)("renders persisted structured evidence in %s", async lang => {
  await loadUiLocale(lang);
  useI18nStore.getState().setUi(lang, { push: false });
  const locale = (await import(`../../i18n/locales/${lang}.json`)).default.agentic_senior;
  const { container } = render(chat(timeline([notice(warning), notice(drift), notice(retry), notice(summary)])));
  const handoff = await screen.findByTestId("senior_handoff");
  for (const label of [locale.changed, locale.caught, locale.call, locale.rules.C2, locale.needs.local_verified,
    locale.applies_to, locale.reviewed_lines]) {
    expect(handoff.textContent).toContain(label);
  }
  const gate = screen.getByTestId("pushback_warning");
  expect(gate.textContent).toContain(locale.applies_to);
  expect(gate.textContent).toContain("src/clocks/");
  expect(container.textContent).toContain(locale.question.decision_conflict);
  expect(container.textContent).not.toContain("Server boilerplate");
  expect(container.textContent).not.toContain("agentic_senior.");
});

it.each([retry, summary, { ...drift, kind: "drift_resolved" }])("retires actionable drift on $kind", async event => {
  useAgentChatStore.setState({ activeSessionId: "lead" });
  render(chat(timeline([notice(drift), notice(event)])));
  const pill = await screen.findByTestId("drift_detected");
  expect(pill.textContent).toContain("3 times");
  expect(within(pill).queryByRole("button")).toBeNull();
});

it("honors capabilities and a stale response without affecting another turn", async () => {
  useAgentChatStore.setState({ activeSessionId: "lead" });
  const post = vi.fn().mockResolvedValue(new Response(null, { status: 409 }));
  vi.stubGlobal("fetch", post);
  render(chat(timeline([notice({ ...drift, actions: ["pause"] })])));
  expect(screen.queryByText("Steer")).toBeNull();
  fireEvent.click(await screen.findByText("Pause turn"));
  expect(await screen.findByText("This turn is no longer active.")).toBeTruthy();
  expect(screen.queryByText("Pause turn")).toBeNull();
  expect(post).toHaveBeenCalledWith("/api/agent-chat/sessions/lead/delegated/job_4/intervene", expect.objectContaining({
    method: "POST", body: JSON.stringify({ worker_session_id: "worker", turn_id: "turn2", action: "pause", text: "" }),
  }));
});

it("opens the model picker thread without changing the model and steers only on explicit submit", async () => {
  useAgentChatStore.setState({ activeSessionId: "lead" });
  const post = vi.fn().mockResolvedValue(new Response(JSON.stringify({ accepted: true })));
  vi.stubGlobal("fetch", post);
  render(chat(timeline([notice(drift)])));
  fireEvent.click(await screen.findByText("Choose model in thread"));
  expect(openCodingThread).toHaveBeenCalledWith("worker");
  fireEvent.click(screen.getByText("Steer"));
  const send = screen.getByRole("button", { name: "Send" });
  fireEvent.click(send);
  expect(post).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "  Stay in scope  " } });
  fireEvent.click(send);
  expect(await screen.findByText("Instruction sent")).toBeTruthy();
  expect(JSON.parse(post.mock.calls[0][1].body)).toEqual({
    worker_session_id: "worker", turn_id: "turn2", action: "steer", text: "Stay in scope",
  });
});

it("prevents duplicate pauses and offers a retry after a transient failure", async () => {
  useAgentChatStore.setState({ activeSessionId: "lead" });
  let finish!: (response: Response) => void;
  const post = vi.fn()
    .mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve; }))
    .mockResolvedValue(new Response(JSON.stringify({ accepted: true })));
  vi.stubGlobal("fetch", post);
  render(chat(timeline([notice(drift)])));
  const pause = await screen.findByText("Pause turn");
  fireEvent.click(pause);
  fireEvent.click(pause);
  expect(post).toHaveBeenCalledTimes(1);
  finish(new Response(null, { status: 503 }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  fireEvent.click(pause);
  expect(await screen.findByText(/Turn stopped/)).toBeTruthy();
  expect(screen.queryByText("Steer")).toBeNull();
});

it("shows only the last live alert's controls for the same worker", async () => {
  useAgentChatStore.setState({ activeSessionId: "lead" });
  render(chat(timeline([
    notice(drift),
    notice({ ...drift, turn_id: "turn3", reason: "outside_scope", count: 2, paths: ["config.yml"] }),
    notice({ ...drift, kind: "drift_resolved" }),
  ])));
  const rows = await screen.findAllByTestId("drift_detected");
  expect(within(rows[0]).queryByRole("button")).toBeNull();
  expect(within(rows[1]).getByText("Pause turn")).toBeTruthy();
  expect(rows[1].textContent).toContain("config.yml");
});

it("surfaces concrete unresolved evidence and the agent's question without promoting a self-check", async () => {
  render(chat(timeline([
    notice({ ...summary, verdict: "self_checked", local_checks: [] }),
    notice({ ...summary, run_id: "job_5", verdict: "needs_decision", decision_question: "Which time zone?" }),
    notice({ ...summary, run_id: "job_6", verdict: "failed", reason_code: "review_objected",
      findings: [{ file: "clock.py", line: 18, problem: "Missing offset", fix: "Include the offset" }] }),
  ])));
  const cards = await screen.findAllByTestId("senior_handoff");
  expect(cards[0].textContent).toContain("Independent verification is missing.");
  expect(cards[0].textContent).not.toContain("Verified locally");
  expect(cards[1].textContent).toContain("Which time zone?");
  expect(cards[2].textContent).toContain("clock.py:18 · Missing offset · Include the offset");
});

it("distinguishes why an independent check is missing without displaying unsupported references", async () => {
  const causes = ["review_ungrounded", "review_partial", "review_limit", "review_restart", "review_no_seat", "local_timeout", "local_inconclusive"] as const;
  const { agentic_senior: text } = (await import("../../i18n/locales/en.json")).default;
  render(chat(timeline(causes.map((reason_code, i) => notice({
    ...summary, run_id: `job_${i}`, verdict: "unverified", review_status: "none", reason_code,
  })))));
  const cards = await screen.findAllByTestId("senior_handoff");
  expect(cards).toHaveLength(causes.length);
  cards.forEach((card, i) => {
    expect(card.textContent).toContain(text[causes[i]]);
    expect(card.textContent).not.toContain("clock.py:18");
  });
});

it("leaves other workers' retries open until the plan verdict", async () => {
  const running = timeline([notice(retry), notice({ ...retry, session_id: "second" })]);
  const view = render(chat(running));
  expect(await screen.findAllByText("Awaiting retry result")).toHaveLength(2);
  view.rerender(chat(reduceEvent(running, notice({ ...summary, session_id: "plan" }))));
  expect(screen.getAllByText("Retry · Verified locally")).toHaveLength(2);
});

it("preserves the structured cards in the lead's compact chat", async () => {
  const events = [warning, drift, retry, summary];
  const rows = withoutSuppressedDodaiosNotices(conversationHistory(timeline(events.map(notice)).items));
  render(<>{rows.map(item => <DodaiosMessageRow key={item.id} item={item} onDecide={async () => undefined} />)}</>);
  for (const event of events) expect(await screen.findByTestId(event.kind)).toBeTruthy();
});

it("counts failed and skipped checks without claiming success", async () => {
  render(chat(timeline([notice({
    ...summary, verdict: "failed", reason_code: "local_failed",
    local_checks: [
      { command: "pytest", duration_ms: 52, exit_code: 1, status: "failed" },
      { command: "ruff check", duration_ms: 0, exit_code: null, status: "skipped" },
    ],
  })])));
  const handoff = await screen.findByTestId("senior_handoff");
  expect(handoff.textContent).toContain("Local checks · 0/2 passed");
  expect(handoff.textContent).toContain("Local checks failed.");
  expect(handoff.textContent).toContain("pytest · Failed (1)");
  expect(handoff.textContent).toContain("ruff check · Skipped");
});
