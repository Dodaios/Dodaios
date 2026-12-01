import {
  answerAgentChatQuestion, createAgentChatSession, fetchLeadSession, replyToAgentChatQuestion, resolveAgentChatApproval,
  sendAgentChatMessage, submitAgentChatQuestion, type QuestionSubmitAnswer,
} from "@/lib/agentChatApi";

import { FixtureOrders } from "./fixture";
import { fetchFactoryOrders, type FactoryOrder } from "./orders";

/**
 * Where the Factory's orders come from and where the person's words go.
 *
 * Two sources share one shape. The live one reads the running app and writes
 * to real threads: an answer goes to the session that asked, by its id, and
 * to no other. The fixture replays a script and keeps every action inside
 * itself, so a walkthrough can be repeated without starting a coding agent.
 */

export type QuestionAnswer = { option: number } | { text: string };

export interface NewOrder {
  provider: string;
  agent: string;
  agentLabel: string;
  cwd: string;
  text: string;
}

export interface OrderSource {
  kind: "live" | "fixture";
  read: (limit: number, signal?: AbortSignal) => Promise<FactoryOrder[]>;
  /** Answer the open question of exactly this order's thread. */
  answer: (order: FactoryOrder, answers: QuestionAnswer[]) => Promise<void>;
  /** Allow or decline what the thread asked permission for. */
  decide: (order: FactoryOrder, allow: boolean) => Promise<void>;
  /** A message to exactly this order's thread. */
  send: (order: FactoryOrder, text: string) => Promise<void>;
  /** Start a new order with a chosen coding agent. Returns the new thread's id. */
  dispatch: (order: NewOrder) => Promise<string>;
  /** Hand a request to the assistant, which decides who works on it. */
  askAssistant: (text: string) => Promise<void>;
}

const liveSource: OrderSource = {
  kind: "live",
  read: (limit, signal) => fetchFactoryOrders(limit, signal),
  answer: async (order, answers) => {
    const question = order.question;
    if (!question || question.kind !== "question") throw new Error("factory: no open question");
    if (question.prompts.length <= 1) {
      const only = answers[0];
      if (!only) throw new Error("factory: no answer");
      await answerAgentChatQuestion(order.session_id, question.id, 0, "option" in only ? { optionIndex: only.option } : { text: only.text });
      return;
    }
    const body: QuestionSubmitAnswer[] = question.prompts.map((_, index) => {
      const given = answers[index];
      if (!given) return { skip: true };
      return "option" in given ? { option_index: given.option } : { text: given.text };
    });
    await submitAgentChatQuestion(order.session_id, question.id, body);
  },
  decide: async (order, allow) => {
    const question = order.question;
    if (!question || question.kind !== "approval") throw new Error("factory: no open approval");
    await resolveAgentChatApproval(order.session_id, question.id, allow ? "allow" : "deny");
  },
  send: async (order, text) => {
    // While a question card is open, the message is its answer; a running turn takes it as such.
    if (order.question?.kind === "question") {
      const taken = await replyToAgentChatQuestion(order.session_id, text);
      if (taken.consumed) return;
    }
    await sendAgentChatMessage(order.session_id, text);
  },
  dispatch: async (order) => {
    const session = await createAgentChatSession({ provider: order.provider, cwd: order.cwd || null, surface: "agent" });
    await sendAgentChatMessage(session.session_id, order.text);
    return session.session_id;
  },
  askAssistant: async (text) => {
    const lead = await fetchLeadSession();
    await sendAgentChatMessage(lead.session_id, text);
  },
};

function fixtureSource(): OrderSource {
  const fixture = new FixtureOrders(Date.now());
  return {
    kind: "fixture",
    read: async () => fixture.read(Date.now()),
    answer: async (order) => { fixture.answer(order.session_id, Date.now()); },
    decide: async (order) => { fixture.answer(order.session_id, Date.now()); },
    send: async (order) => { fixture.answer(order.session_id, Date.now()); },
    dispatch: async (order) => fixture.dispatch(order.agent, order.agentLabel, order.provider, order.text, Date.now()),
    askAssistant: async (text) => { fixture.dispatch("claude", "Claude Code", "claude-api", text, Date.now()); },
  };
}

const FIXTURE_KEY = "dodaios.factory.fixture";

/** The fixture is chosen by `?factoryFixture=1` in the address or a stored switch; live otherwise. */
export function fixtureWanted(): boolean {
  try {
    if (new URLSearchParams(window.location.search).get("factoryFixture") === "1") return true;
    return localStorage.getItem(FIXTURE_KEY) === "1";
  } catch {
    // No storage: the live source.
    return false;
  }
}

export function setFixtureWanted(wanted: boolean): void {
  try {
    if (wanted) localStorage.setItem(FIXTURE_KEY, "1");
    else localStorage.removeItem(FIXTURE_KEY);
  } catch {
    // The switch then holds for this page only.
  }
}

let fixture: OrderSource | null = null;

export function orderSource(useFixture: boolean): OrderSource {
  if (!useFixture) return liveSource;
  if (!fixture) fixture = fixtureSource();
  return fixture;
}
