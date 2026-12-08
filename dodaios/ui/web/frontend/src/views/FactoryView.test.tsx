import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import type { FactoryOrder } from "@/components/factory/data/orders";
import type { OrderSource } from "@/components/factory/data/source";

/**
 * Factory without 3D graphics: a computer or window with no WebGL (a remote
 * session, a locked-down shell, a server's browser) still shows the orders
 * and still takes an answer. The world itself is never built here.
 */

const answered: { session: string; answers: unknown }[] = [];

const asking: FactoryOrder = {
  session_id: "s-ask", code: "ask001", title: "Draw the banner", provider: "p", agent: "codex", agent_label: "Agent One", model: "", folder: "f",
  started_by: "", running: true, updated_ms: 2, order: { turn_id: "t1", number: 1, text: "Draw the banner", started_ms: 1 }, state: "question", waiting_on: [],
  question: { id: "q1", kind: "question", asked_ms: 2, tool: "", summary: "", prompts: [{ text: "Which format?", options: [{ label: "SVG", description: "" }, { label: "PNG", description: "" }], multi: false, recommended: 0 }] },
  revisions: 0, files: 0, revision: null, lineage: [], changed: [], check: null, checks: 0, artifacts: [], finished: null, seq: 3,
};
const done: FactoryOrder = { ...asking, session_id: "s-done", code: "done02", title: "Fix the parser", state: "delivered", running: false, question: null };

const source: OrderSource = {
  kind: "fixture",
  read: async () => [asking, done],
  answer: async (order, answers) => { answered.push({ session: order.session_id, answers }); },
  decide: async () => undefined,
  send: async () => undefined,
  dispatch: async () => "new",
  askAssistant: async () => undefined,
};

let FactoryView: typeof import("./FactoryView").FactoryView;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/lib/graphDimension", () => ({ useWebglSupported: () => false, reportWebglLost: () => undefined }));
  vi.doMock("@/components/factory/data/source", () => ({ fixtureWanted: () => true, orderSource: () => source }));
  vi.doMock("@/components/factory/FactoryWorld", () => ({ FactoryWorld: () => { throw new Error("the world must not be built without WebGL"); } }));
  ({ FactoryView } = await import("./FactoryView"));
});

afterAll(() => {
  vi.doUnmock("@/lib/graphDimension");
  vi.doUnmock("@/components/factory/data/source");
  vi.doUnmock("@/components/factory/FactoryWorld");
  vi.resetModules();
});

afterEach(() => {
  cleanup();
  answered.length = 0;
});

describe("Factory without 3D graphics", () => {
  it("says so, lists the orders on the handheld and sends an answer to the thread that asked", async () => {
    render(<FactoryView />);
    await waitFor(() => expect(screen.getByTestId("factory-fallback")).toBeTruthy(), { timeout: 8000 });
    expect(screen.queryByTestId("factory-world")).toBeNull();
    expect(screen.getByTestId("factory-beta-badge")).toBeTruthy();
    expect(screen.getByTestId("factory-beta-banner")).toBeTruthy();
    fireEvent.click(screen.getByTestId("factory-beta-dismiss"));
    expect(screen.queryByTestId("factory-beta-banner")).toBeNull();
    expect(screen.getByTestId("factory-beta-badge")).toBeTruthy();

    // The question reaches the person as a notice, and the handheld opens on it.
    await waitFor(() => expect(screen.getByTestId("factory-question-toast")).toBeTruthy(), { timeout: 8000 });
    fireEvent.click(screen.getByTestId("factory-handheld-button"));
    const card = await screen.findByTestId("factory-question");
    expect(card.getAttribute("data-session")).toBe("s-ask");
    fireEvent.click(screen.getAllByTestId("factory-question-option")[1]);
    await waitFor(() => expect(answered).toEqual([{ session: "s-ask", answers: [{ option: 1 }] }]));

    fireEvent.click(screen.getByTestId("factory-tab-orders"));
    const rows = screen.getAllByTestId("factory-order-row");
    expect(rows.map((row) => [row.getAttribute("data-session"), row.getAttribute("data-state")])).toEqual([["s-ask", "question"], ["s-done", "delivered"]]);
  }, 30000);
});
