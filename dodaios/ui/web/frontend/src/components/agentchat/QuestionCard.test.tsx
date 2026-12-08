import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AgentChatApiError, type AgentChatEvent } from "@/lib/agentChatApi";
import { createAgentChatStore as rawCreateAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { AgentChatStoreProvider } from "./AgentChatStoreContext";
import { QuestionCard } from "./QuestionCard";
import { EMPTY_TIMELINE, reduceEvents, type QuestionState, type ToolBlock, type TurnItem } from "./reduce";
import { EMPTY_DRAFT, useQuestionDrafts } from "./questions/questionDraftStore";
import { answeredByMessage, ownWords, pickedIndices, recommendationOf } from "./questions/questionModel";
import { resetQuestionKeyboard } from "./questions/useQuestionKeyboard";

let seq = 0;
function ev(kind: string, payload: Record<string, unknown>, tsMs = 1000): AgentChatEvent {
  return { seq: ++seq, ts_ms: tsMs, kind, payload } as AgentChatEvent;
}

const DB = {
  question: "Which database should the project use?",
  options: [
    { label: "SQLite", description: "Zero setup" },
    { label: "Postgres", description: "Scales further" },
  ],
  recommended: 0,
  recommendation_reason: "No server to run.",
};
const HOST = {
  question: "Where should it run?",
  options: [{ label: "Laptop" }, { label: "VPS" }, { label: "Both" }],
  recommended: 0,
  recommendation_reason: "Nothing to pay for.",
};
const FEATURES = {
  question: "Which features ship first?",
  kind: "multi",
  options: [{ label: "Search" }, { label: "Export" }, { label: "Sharing" }],
  recommended: 0,
  recommended_count: 2,
  recommendation_reason: "Most asked for.",
};
const NAME = { question: "What should it be called?", kind: "text", options: [] };

function asking(extra: AgentChatEvent[] = [], questions: unknown[] = [DB, HOST], payload: Record<string, unknown> = {}): AgentChatEvent[] {
  return [
    ev("turn_started", { turn_id: "t1" }),
    ev("tool_call", { turn_id: "t1", call_id: "c1", name: "mcp__jarvis__society_ask_user", input: {} }),
    ev("question_required", {
      turn_id: "t1",
      question_id: "q1",
      asker: "Ada",
      questions,
      expires_ms: Date.now() + 5 * 60_000,
      ...payload,
    }),
    ...extra,
  ];
}

function questionOf(events: AgentChatEvent[]): QuestionState {
  const turn = reduceEvents(EMPTY_TIMELINE, events).items.find((i) => i.type === "turn") as TurnItem;
  return (turn.blocks.find((b) => b.kind === "tool" && (b as ToolBlock).question) as ToolBlock).question!;
}

const createdStores: Array<ReturnType<typeof rawCreateAgentChatStore>> = [];
function createAgentChatStore(...args: Parameters<typeof rawCreateAgentChatStore>) {
  const store = rawCreateAgentChatStore(...args);
  createdStores.push(store);
  return store;
}

afterEach(() => {
  cleanup();
  for (const store of createdStores.splice(0)) store.getState().disconnect();
  seq = 0;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
  useQuestionDrafts.setState({ drafts: {} });
  resetQuestionKeyboard();
});

describe("question events", () => {
  it("attach the series to the ask call and record each answer", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, asking([
      ev("question_progress", {
        turn_id: "t1",
        question_id: "q1",
        answers: [{ answer: "Postgres", option_index: 1, source: "person" }, null],
      }),
      ev("question_resolved", {
        turn_id: "t1",
        question_id: "q1",
        answers: [
          { answer: "Postgres", option_index: 1, source: "person" },
          { answer: "Laptop", option_index: 0, source: "timeout" },
        ],
      }),
    ]));
    const turn = tl.items[0] as TurnItem;
    expect(turn.blocks).toHaveLength(1);
    const block = turn.blocks[0] as ToolBlock;
    expect(block.callId).toBe("c1");
    expect(block.question?.questions.map((q) => q.question)).toEqual([DB.question, HOST.question]);
    expect(block.question?.answers.map((a) => a?.source)).toEqual(["person", "timeout"]);
    expect(block.question?.closed).toBe(true);
  });

  it("settle a card answered from the composer with the typed answer and its option", () => {
    const q = questionOf(asking([
      ev("question_resolved", {
        turn_id: "t1",
        question_id: "q1",
        answers: [
          { answer: "Postgres", option_index: 1, source: "message" },
          { answer: "Laptop", option_index: 0, source: "moved_on" },
        ],
      }),
    ]));
    expect(q.closed).toBe(true);
    expect(q.answers[0]).toMatchObject({ text: "Postgres", optionIndex: 1, source: "message" });
    expect(answeredByMessage(q)).toBe(true);
    expect(pickedIndices(q.answers[0])).toEqual([1]);
    expect(ownWords(q.answers[0], q.questions[0])).toBe("");
  });

  it("read an older single-question event as a single-select question", () => {
    const tl = reduceEvents(EMPTY_TIMELINE, [
      ev("turn_started", { turn_id: "t1" }),
      ev("question_required", { turn_id: "t1", question_id: "q0", ...DB }),
      ev("question_resolved", { turn_id: "t1", question_id: "q0", answer: "SQLite", option_index: 0, source: "timeout" }),
    ]);
    const block = (tl.items[0] as TurnItem).blocks[0] as ToolBlock;
    expect(block.question?.questions[0]).toMatchObject({ kind: "single", allowCustom: true, recommendedCount: 1 });
    expect(block.question?.answers[0]).toEqual({ text: "SQLite", optionIndex: 0, source: "timeout" });
  });

  it("read multi-select and text-only questions with their picks", () => {
    const q = questionOf(asking([
      ev("question_resolved", {
        turn_id: "t1",
        question_id: "q1",
        answers: [
          { answer: "Search\nSharing", option_index: null, option_indices: [0, 2], source: "person" },
          { answer: "", option_index: null, source: "declined" },
        ],
      }),
    ], [FEATURES, NAME]));
    expect(q.questions.map((i) => i.kind)).toEqual(["multi", "text"]);
    expect(q.questions[0].recommendedCount).toBe(2);
    expect(q.questions[1].options).toEqual([]);
    expect(q.answers[0]?.optionIndices).toEqual([0, 2]);
  });

  it("close an unanswered card when the turn ends", () => {
    const q = questionOf(asking([ev("turn_finished", { turn_id: "t1", status: "cancelled" })]));
    expect(q.closed).toBe(true);
    expect(q.answers.map((a) => a?.source)).toEqual(["closed", "closed"]);
  });
});

function draw(
  questions: QuestionState | QuestionState[],
  overrides: Record<string, unknown> = {},
  settled?: "summary" | "hidden",
) {
  const store = createAgentChatStore("society");
  const submit = vi.fn(async () => undefined);
  const skip = vi.fn(async () => undefined);
  const touch = vi.fn(async () => undefined);
  store.setState({ activeSessionId: "s1", submitQuestion: submit, skipQuestion: skip, touchQuestion: touch, ...overrides });
  const list = Array.isArray(questions) ? questions : [questions];
  const view = render(
    <AgentChatStoreProvider store={store}>
      {list.map((q) => <QuestionCard key={q.questionId} question={q} settled={settled} />)}
    </AgentChatStoreProvider>,
  );
  return { store, submit, skip, touch, view };
}

/** The step on screen, as the progress dots announce it ("1 of 2"). */
function stepOf(): string {
  return (screen.getByTestId("question-dots").getAttribute("aria-label") ?? "").split(",")[0];
}

function rowsOf(card: HTMLElement): HTMLButtonElement[] {
  return Array.from(card.querySelectorAll<HTMLButtonElement>(".qc-step[data-active] button[data-recommended]"));
}

describe("QuestionCard", () => {
  it("opens with the question itself, lettered rows and the recommendation, and no header row", () => {
    draw(questionOf(asking([], [DB])));
    const card = screen.getByTestId("question-card");
    expect(card.getAttribute("data-state")).toBe("open");
    // Who asks is plain from the chat; only a screen reader hears it.
    expect(within(card).getByText("Ada asks").className).toBe("qc-sr");
    expect(card.querySelector("header")).toBeNull();
    expect(within(card).getByRole("heading").textContent).toBe(DB.question);
    const rows = rowsOf(card);
    expect(rows.map((r) => r.getAttribute("aria-keyshortcuts"))).toEqual(["A", "B"]);
    expect(rows[0].getAttribute("data-recommended")).toBe("true");
    expect(rows[0].textContent).toContain("Recommended");
    // The reason sits behind a disclosure, not in the way.
    const why = within(card).getByRole("button", { name: /why this recommendation/i });
    expect(why.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(why);
    expect(why.getAttribute("aria-expanded")).toBe("true");
    expect(card.textContent).toContain("No server to run.");
  });

  it("marks no option when the agent recommends none", () => {
    const COLOUR = { question: "Which is your favourite colour?", options: [{ label: "Red" }, { label: "Blue" }], recommended: null, recommendation_reason: "" };
    const q = questionOf(asking([], [COLOUR]));
    expect(q.questions[0].recommendedCount).toBe(0);
    draw(q);
    const card = screen.getByTestId("question-card");
    const rows = rowsOf(card);
    expect(rows.map((r) => r.getAttribute("data-recommended"))).toEqual(["false", "false"]);
    expect(card.textContent).not.toContain("Recommended");
    expect(within(card).queryByRole("button", { name: /why this recommendation/i })).toBeNull();
    expect(recommendationOf(q.questions[0], "skipped")).toEqual({ text: "", optionIndex: null, source: "skipped" });
  });

  it("settles at once on a pick and sends the whole card", async () => {
    const { submit } = draw(questionOf(asking([], [DB])));
    fireEvent.click(rowsOf(screen.getByTestId("question-card"))[1]);
    // Optimistic: settled in the same frame, before the request returns.
    const card = screen.getByTestId("question-card");
    expect(card.hasAttribute("data-settled")).toBe(true);
    expect(card.textContent).toContain("Postgres");
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ option_index: 1 }]));
  });

  it("rolls back a failed answer and replays it with Try again", async () => {
    const submit = vi.fn()
      .mockRejectedValueOnce(new AgentChatApiError("network down", 500))
      .mockResolvedValueOnce(undefined);
    draw(questionOf(asking([], [DB])), { submitQuestion: submit });
    fireEvent.click(rowsOf(screen.getByTestId("question-card"))[1]);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/was not sent/i);
    expect(screen.getByTestId("question-card").getAttribute("data-state")).toBe("open");
    fireEvent.click(screen.getByRole("button", { name: /try again/i }));
    await waitFor(() => expect(submit).toHaveBeenCalledTimes(2));
    expect(submit.mock.calls[1]).toEqual(["q1", [{ option_index: 1 }]]);
    await waitFor(() => expect(screen.getByTestId("question-card").hasAttribute("data-settled")).toBe(true));
  });

  it("gives way quietly when the server already closed the card", async () => {
    const submit = vi.fn().mockRejectedValue(new AgentChatApiError("no such open question", 404));
    draw(questionOf(asking([], [DB])), { submitQuestion: submit });
    fireEvent.click(rowsOf(screen.getByTestId("question-card"))[0]);
    await waitFor(() => expect(submit).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("answers the newest open card by letter key, never while typing", async () => {
    const older = questionOf(asking([], [DB]));
    const newer = { ...questionOf(asking([], [HOST])), questionId: "q2" };
    const { submit } = draw([older, newer]);
    const input = document.createElement("input");
    document.body.appendChild(input);
    fireEvent.keyDown(input, { key: "b" });
    expect(submit).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(submit).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "b" });
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q2", [{ option_index: 1 }]));
    expect(submit).toHaveBeenCalledTimes(1);
    input.remove();
  });

  it("walks a series with auto-advance, review, change and one send", async () => {
    const { submit } = draw(questionOf(asking()));
    const card = screen.getByTestId("question-card");
    expect(stepOf()).toBe("1 of 2");
    fireEvent.keyDown(window, { key: "a" });
    await waitFor(() => expect(stepOf()).toBe("2 of 2"));
    fireEvent.click(rowsOf(card)[2]);
    const review = await screen.findByTestId("question-review");
    await waitFor(() => expect(review.closest(".qc-step")?.hasAttribute("data-active")).toBe(true));
    expect(review.textContent).toContain("SQLite");
    expect(review.textContent).toContain("Both");
    expect(submit).not.toHaveBeenCalled();
    // Change the first answer: the new pick returns straight to the review.
    fireEvent.click(within(review).getAllByRole("button")[0]);
    expect(stepOf()).toBe("1 of 2");
    expect(rowsOf(card)[0].querySelector("[data-on]")).not.toBeNull();
    fireEvent.click(rowsOf(card)[1]);
    await waitFor(() => expect(review.closest(".qc-step")?.hasAttribute("data-active")).toBe(true));
    expect(review.textContent).toContain("Postgres");
    fireEvent.click(screen.getByTestId("question-send"));
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ option_index: 1 }, { option_index: 2 }]));
  });

  it("returns to the review from a step opened there, by Next or by a pick", async () => {
    vi.useFakeTimers();
    const { submit } = draw(questionOf(asking([], [DB, HOST, FEATURES])));
    const card = screen.getByTestId("question-card");
    const active = () => card.querySelector(".qc-step[data-active] .qc-title")?.textContent;
    const advance = () => act(() => { vi.advanceTimersByTime(200); });
    const reviewRow = (i: number) => within(screen.getByTestId("question-review")).getAllByRole("button")[i];
    fireEvent.click(rowsOf(card)[0]);
    advance();
    fireEvent.click(rowsOf(card)[0]);
    advance();
    fireEvent.click(rowsOf(card)[1]);
    fireEvent.click(within(card).getByRole("button", { name: /^review$/i }));
    expect(active()).toBe("Your answers");
    // Opened from the review, Next reads Review and goes back there.
    fireEvent.click(reviewRow(0));
    expect(active()).toBe(DB.question);
    fireEvent.click(within(card).getByRole("button", { name: /^review$/i }));
    expect(active()).toBe("Your answers");
    // A new single pick returns there too, never to the step after it.
    fireEvent.click(reviewRow(0));
    fireEvent.click(rowsOf(card)[1]);
    advance();
    expect(active()).toBe("Your answers");
    expect(screen.getByTestId("question-review").textContent).toContain("Postgres");
    // A multi step opened there returns with its Review button as well.
    fireEvent.click(reviewRow(2));
    expect(active()).toBe(FEATURES.question);
    fireEvent.click(rowsOf(card)[2]);
    fireEvent.click(within(card).getByRole("button", { name: /^review$/i }));
    expect(active()).toBe("Your answers");
    // Walking with Back and Next moves step by step again.
    fireEvent.click(within(card).getByRole("button", { name: /^back$/i }));
    fireEvent.click(within(card).getByRole("button", { name: /^back$/i }));
    expect(active()).toBe(HOST.question);
    fireEvent.click(within(card).getByRole("button", { name: /^next$/i }));
    expect(active()).toBe(FEATURES.question);
    fireEvent.click(within(card).getByRole("button", { name: /^review$/i }));
    fireEvent.click(screen.getByTestId("question-send"));
    vi.useRealTimers();
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [
      { option_index: 1 }, { option_index: 0 }, { option_indices: [1, 2] },
    ]));
  });

  it("keeps the way back to the review in the draft store", async () => {
    expect(EMPTY_DRAFT.returnToReview).toBe(false);
    draw(questionOf(asking()));
    const card = screen.getByTestId("question-card");
    fireEvent.click(within(card).getByRole("button", { name: /^skip$/i }));
    fireEvent.click(within(card).getByRole("button", { name: /^skip$/i }));
    fireEvent.click(within(screen.getByTestId("question-review")).getAllByRole("button")[1]);
    expect(useQuestionDrafts.getState().drafts.q1).toMatchObject({ step: 1, returnToReview: true });
    fireEvent.click(within(card).getByRole("button", { name: /^back$/i }));
    expect(useQuestionDrafts.getState().drafts.q1).toMatchObject({ step: 0, returnToReview: false });
  });

  it("marks answered, current and open steps in the progress dots", async () => {
    draw(questionOf(asking([], [DB, HOST, FEATURES])));
    const card = screen.getByTestId("question-card");
    const states = () => Array.from(screen.getByTestId("question-dots").querySelectorAll(".qc-dot"))
      .map((d) => d.getAttribute("data-state"));
    expect(states()).toEqual(["current", "open", "open"]);
    fireEvent.click(rowsOf(card)[0]);
    await waitFor(() => expect(states()).toEqual(["done", "current", "open"]));
    fireEvent.click(within(card).getByRole("button", { name: /^skip$/i }));
    expect(states()).toEqual(["done", "done", "current"]);
    fireEvent.click(rowsOf(card)[0]);
    fireEvent.click(within(card).getByRole("button", { name: /^review$/i }));
    // The review: every step answered, none on screen.
    expect(states()).toEqual(["done", "done", "done"]);
    expect(screen.getByTestId("question-dots").getAttribute("aria-label")).toBe("3 of 3 answered");
    // Only the review takes part in the layout, so the card sizes to it.
    expect(card.querySelector(".qc-steps")?.hasAttribute("data-reviewing")).toBe(true);
    expect(card.querySelector(".qc-steps-frame")).not.toBeNull();
  });

  it("goes back and skips steps in a series", async () => {
    const { submit } = draw(questionOf(asking()));
    const card = screen.getByTestId("question-card");
    fireEvent.click(within(card).getByRole("button", { name: /^skip$/i }));
    expect(stepOf()).toBe("2 of 2");
    fireEvent.click(within(card).getByRole("button", { name: /^back$/i }));
    expect(stepOf()).toBe("1 of 2");
    fireEvent.click(within(card).getByRole("button", { name: /^skip$/i }));
    fireEvent.click(within(card).getByRole("button", { name: /^skip$/i }));
    fireEvent.click(screen.getByTestId("question-send"));
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ skip: true }, { skip: true }]));
  });

  it("toggles a multi-select question and sends it with Done", async () => {
    const { submit } = draw(questionOf(asking([], [FEATURES])));
    const card = screen.getByTestId("question-card");
    expect(card.textContent).toMatch(/select all that apply/i);
    const rows = rowsOf(card);
    expect(rows.filter((r) => r.getAttribute("data-recommended") === "true")).toHaveLength(2);
    fireEvent.click(rows[0]);
    fireEvent.keyDown(window, { key: "c" });
    expect(rows[0].getAttribute("aria-pressed")).toBe("true");
    expect(rows[2].getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(rows[0]);
    expect(rows[0].getAttribute("aria-pressed")).toBe("false");
    fireEvent.change(within(card).getByRole("textbox"), { target: { value: "Dark mode" } });
    fireEvent.click(screen.getByTestId("question-done"));
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ option_indices: [2], text: "Dark mode" }]));
  });

  it("skips a multi-select question sent with nothing picked", async () => {
    const { submit } = draw(questionOf(asking([], [FEATURES])));
    fireEvent.click(screen.getByTestId("question-done"));
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ skip: true }]));
    expect(screen.getByTestId("question-card").textContent).toContain("Skipped");
  });

  it("sends a text-only answer with Enter", async () => {
    const { submit } = draw(questionOf(asking([], [NAME])));
    const field = within(screen.getByTestId("question-card")).getByRole("textbox");
    fireEvent.change(field, { target: { value: "Atlas" } });
    fireEvent.keyDown(field, { key: "Enter" });
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ text: "Atlas" }]));
  });

  it("offers a Send button once own words are typed on a lone single question", async () => {
    const { submit } = draw(questionOf(asking([], [DB])));
    expect(screen.queryByTestId("question-done")).toBeNull();
    fireEvent.change(within(screen.getByTestId("question-card")).getByRole("textbox"), { target: { value: "MySQL" } });
    fireEvent.click(screen.getByTestId("question-done"));
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ text: "MySQL" }]));
  });

  it("keeps every multi pick when a store answers one question at a time", async () => {
    const answerQuestion = vi.fn(async () => undefined);
    draw(questionOf(asking([], [FEATURES])), { submitQuestion: undefined, answerQuestion });
    const rows = rowsOf(screen.getByTestId("question-card"));
    fireEvent.click(rows[0]);
    fireEvent.click(rows[2]);
    fireEvent.click(screen.getByTestId("question-done"));
    await waitFor(() =>
      expect(answerQuestion).toHaveBeenCalledWith("q1", 0, { optionIndices: [0, 2], text: undefined }),
    );
  });

  it("skips a lone question with the Skip pill in the foot, and shows no menu", async () => {
    const { skip, submit } = draw(questionOf(asking([], [DB])));
    const card = screen.getByTestId("question-card");
    expect(within(card).queryByRole("button", { name: /question options/i })).toBeNull();
    expect(screen.queryByTestId("question-dots")).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: /^skip$/i }));
    await waitFor(() => expect(submit).toHaveBeenCalledWith("q1", [{ skip: true }]));
    expect(skip).not.toHaveBeenCalled();
  });

  it("lets the agent decide a whole series from the menu beside the dots", async () => {
    const { skip, submit } = draw(questionOf(asking()));
    const foot = screen.getByTestId("question-card").querySelector("footer")!;
    // The foot: dots and the menu on the left, Skip and Next on the right.
    expect(within(foot).getByTestId("question-dots")).toBeTruthy();
    expect(within(foot).getAllByRole("button").map((b) => b.textContent || b.getAttribute("aria-label")))
      .toEqual(["Question options", "Skip", "Next"]);
    fireEvent.click(within(foot).getByRole("button", { name: /question options/i }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getAllByRole("menuitem").map((m) => m.textContent)).toEqual([
      expect.stringMatching(/let ada decide all/i),
    ]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: /let ada decide all/i }));
    await waitFor(() => expect(skip).toHaveBeenCalledWith("q1"));
    expect(submit).not.toHaveBeenCalled();
    // Settled optimistically with the recommendations.
    expect(screen.getByTestId("question-card").textContent).toContain("SQLite");
  });

  it("shows the countdown ring only in the last minute of a live card", () => {
    const { view } = draw(questionOf(asking([], [DB])));
    expect(screen.queryByTestId("question-countdown")).toBeNull();
    view.unmount();
    draw(questionOf(asking([], [DB], { expires_ms: Date.now() + 42_000 })));
    expect(screen.getByTestId("question-countdown").getAttribute("aria-label")).toMatch(/0:4\d/);
    cleanup();
    draw(questionOf(asking([], [DB], { deferred: true, expires_ms: Date.now() + 42_000 })));
    expect(screen.queryByTestId("question-countdown")).toBeNull();
  });

  it("restarts a live card's quiet window while the person works on it", () => {
    const { touch } = draw(questionOf(asking()));
    fireEvent.click(rowsOf(screen.getByTestId("question-card"))[0]);
    fireEvent.click(rowsOf(screen.getByTestId("question-card"))[0]);
    expect(touch).toHaveBeenCalledTimes(1);
    expect(touch).toHaveBeenCalledWith("q1");
  });

  it("keeps picks and the step when the card remounts", async () => {
    const q = questionOf(asking());
    const first = draw(q);
    fireEvent.click(rowsOf(screen.getByTestId("question-card"))[1]);
    await waitFor(() => expect(stepOf()).toBe("2 of 2"));
    first.view.unmount();
    draw(q);
    expect(stepOf()).toBe("2 of 2");
    fireEvent.click(screen.getByRole("button", { name: /^back$/i }));
    expect(rowsOf(screen.getByTestId("question-card"))[1].querySelector("[data-on]")).not.toBeNull();
  });

  it("collapses a finished series to its answers and pages through them", () => {
    draw(questionOf(asking([
      ev("question_resolved", {
        turn_id: "t1",
        question_id: "q1",
        answers: [
          { answer: "Postgres", option_index: 1, source: "person" },
          { answer: "Laptop", option_index: 0, source: "timeout" },
        ],
      }),
    ])));
    const card = screen.getByTestId("question-card");
    expect(card.getAttribute("data-state")).toBe("person timeout");
    expect(card.textContent).toContain("Postgres");
    expect(card.textContent).toContain("Laptop");
    const summary = within(card).getByRole("button", { name: /show the answers/i });
    fireEvent.click(summary);
    expect(summary.getAttribute("aria-expanded")).toBe("true");
    expect(card.querySelector(".qc-step[data-active] .qc-title")?.textContent).toBe(DB.question);
    fireEvent.click(within(card).getByRole("button", { name: /^next$/i }));
    expect(card.querySelector(".qc-step[data-active] .qc-title")?.textContent).toBe(HOST.question);
    expect(card.textContent).toMatch(/no answer came/i);
  });

  it("says when the assistant answered for the person", () => {
    const previousAssistantName = useEventStore.getState().assistantName;
    useEventStore.setState({ assistantName: "Nova" });
    try {
      draw(questionOf(asking([
        ev("question_resolved", {
          turn_id: "t1", question_id: "q1",
          answers: [{ answer: "SQLite", option_index: 0, source: "delegator" }],
        }),
      ], [DB])));
      const card = screen.getByTestId("question-card");
      expect(card.getAttribute("data-state")).toBe("delegator");
      expect(card.textContent).toContain("SQLite");
      fireEvent.click(within(card).getByRole("button", { name: /show the answers/i }));
      expect(card.textContent).toContain("Nova answered this for you.");
      expect(card.textContent).not.toMatch(/no answer came|recommendation/i);
    } finally {
      useEventStore.setState({ assistantName: previousAssistantName });
    }
  });

  it("reads a dismissed card as muted", () => {
    draw(questionOf(asking([
      ev("question_resolved", { turn_id: "t1", question_id: "q1", answers: [{ answer: "", option_index: null, source: "declined" }] }),
    ], [DB])));
    const card = screen.getByTestId("question-card");
    expect(card.hasAttribute("data-dismissed")).toBe(true);
    expect(card.textContent).toContain("Skipped");
  });

  it("settles a card answered in the chat with answer chips and keeps the reply", () => {
    draw(questionOf(asking([
      ev("question_resolved", {
        turn_id: "t1",
        question_id: "q1",
        answers: [
          { answer: "Neither, use files", option_index: null, source: "message" },
          { answer: "Laptop", option_index: 0, source: "moved_on" },
        ],
      }),
    ])));
    const card = screen.getByTestId("question-card");
    expect(card.hasAttribute("data-settled")).toBe(true);
    expect(card.hasAttribute("data-in-chat")).toBe(true);
    const chips = Array.from(card.querySelectorAll(".qc-chip")).map((c) => c.textContent);
    expect(chips).toEqual(["Neither, use files", "ALaptop"]);
    const reply = screen.getByTestId("question-answered-in-chat").querySelector(".qc-reply-bubble");
    expect(reply?.textContent).toBe("Neither, use files");
  });

  it("maps a chat answer that named an option to its letter", () => {
    draw(questionOf(asking([
      ev("question_resolved", {
        turn_id: "t1",
        question_id: "q1",
        answers: [{ answer: "Postgres", option_index: 1, source: "message" }],
      }),
    ], [DB])));
    const card = screen.getByTestId("question-card");
    expect(card.hasAttribute("data-settled")).toBe(true);
    const chip = card.querySelector(".qc-chip");
    expect(chip?.querySelector(".qc-keycap")?.textContent).toBe("B");
    expect(chip?.textContent).toBe("BPostgres");
    expect(card.querySelector(".qc-chip[data-plain]")).toBeNull();
    const reply = screen.getByTestId("question-answered-in-chat").querySelector(".qc-reply-bubble");
    expect(reply?.textContent).toBe("Postgres");
  });

  it("leaves an end-of-turn card's chat reply to the chat's own message", () => {
    draw(questionOf(asking([
      ev("question_resolved", {
        turn_id: "t1",
        question_id: "q1",
        answers: [{ answer: "Use files", option_index: null, source: "message" }],
      }),
    ], [DB], { deferred: true })));
    const card = screen.getByTestId("question-card");
    expect(card.hasAttribute("data-settled")).toBe(true);
    expect(card.textContent).toContain("Use files");
    expect(screen.queryByTestId("question-answered-in-chat")).toBeNull();
  });
});

describe("a conversation that keeps no settled cards", () => {
  const answered = (source: string, answer = "Postgres", option: number | null = 1) =>
    ev("question_resolved", {
      turn_id: "t1",
      question_id: "q1",
      answers: [{ answer, option_index: option, source }],
    });

  it("draws nothing for a card that was answered, skipped or closed", () => {
    for (const source of ["person", "timeout", "skipped", "declined", "moved_on"]) {
      const { view } = draw(questionOf(asking([answered(source)], [DB])), {}, "hidden");
      expect(screen.queryByTestId("question-card")).toBeNull();
      expect(view.container.textContent).toBe("");
      view.unmount();
      seq = 0;
    }
    const { view } = draw(questionOf(asking([ev("turn_finished", { turn_id: "t1", status: "cancelled" })], [DB])), {}, "hidden");
    expect(view.container.textContent).toBe("");
  });

  it("takes the card away the moment the person answers, and brings it back if that failed", async () => {
    const submit = vi.fn()
      .mockRejectedValueOnce(new AgentChatApiError("network down", 500))
      .mockResolvedValueOnce(undefined);
    const { view } = draw(questionOf(asking([], [DB])), { submitQuestion: submit }, "hidden");
    fireEvent.click(rowsOf(screen.getByTestId("question-card"))[1]);
    // Gone in the same frame, before the request returns.
    expect(screen.queryByTestId("question-card")).toBeNull();
    // The answer did not get through: the card is back, with the way to send it again.
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/was not sent/i);
    fireEvent.click(screen.getByRole("button", { name: /try again/i }));
    await waitFor(() => expect(submit).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByTestId("question-card")).toBeNull());
    expect(view.container.textContent).toBe("");
  });

  it("keeps the reply the person typed to answer the card as their bubble", () => {
    const { view } = draw(questionOf(asking([answered("message", "Take Postgres please", null)], [DB])), {}, "hidden");
    expect(screen.queryByTestId("question-card")).toBeNull();
    expect(screen.getByTestId("question-answered-in-chat").textContent).toBe("Take Postgres please");
    expect(view.container.textContent).toBe("Take Postgres please");
  });

  it("still shows the open card", () => {
    draw(questionOf(asking([], [DB])), {}, "hidden");
    expect(screen.getByTestId("question-card").getAttribute("data-state")).toBe("open");
  });
});

describe("answering from the composer", () => {
  function storeWith(events: AgentChatEvent[]) {
    const store = createAgentChatStore("society");
    store.setState({ activeSessionId: "s1", timeline: reduceEvents(EMPTY_TIMELINE, events) });
    return store;
  }

  it("routes a message to the open card and reports whether the turn took it", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true, consumed: true, question_id: "q1" }), { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const store = storeWith(asking([], [DB]));
    await expect(store.getState().answerByMessage!("Postgres please")).resolves.toBe(true);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toBe("/api/agent-chat/sessions/s1/reply-to-question");
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ text: "Postgres please" });
  });

  it("sends nothing special without an open card, and falls back on a failed route", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const closed = storeWith(asking([ev("turn_finished", { turn_id: "t1", status: "done" })], [DB]));
    await expect(closed.getState().answerByMessage!("hello")).resolves.toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
    fetchMock.mockResolvedValue(new Response("{}", { status: 500 }));
    await expect(storeWith(asking([], [DB])).getState().answerByMessage!("hello")).resolves.toBe(false);
  });

  it("a newer message from the person means no card is open any more", async () => {
    const { openQuestionOf } = await import("./questions/questionModel");
    const open = reduceEvents(EMPTY_TIMELINE, asking([], [DB], { deferred: true }));
    expect(openQuestionOf(open)?.question.questionId).toBe("q1");
    const after = reduceEvents(EMPTY_TIMELINE, [
      ...asking([], [DB], { deferred: true }),
      ev("user_message", { turn_id: "t2", text: "never mind" }),
    ]);
    expect(openQuestionOf(after)).toBeNull();
  });
});

describe("the reviewed submit", () => {
  it("posts the answers and treats a closed card as done", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "no such open question" }), { status: 404 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const store = createAgentChatStore("society");
    store.setState({ activeSessionId: "s1" });
    await act(async () => {
      await store.getState().submitQuestion!("q1", [{ option_index: 1 }, { skip: true }]);
    });
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toBe("/api/agent-chat/sessions/s1/questions/q1/submit");
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ answers: [{ option_index: 1 }, { skip: true }] });
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ detail: "boom" }), { status: 500 }));
    await expect(store.getState().submitQuestion!("q1", [])).rejects.toThrow("boom");
  });
});
