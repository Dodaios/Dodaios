import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ProviderOption } from "@/store/agentChat";
import ShipDialog from "./ShipDialog";

vi.mock("../useSessionGitHub", () => ({ useThreadGitHub: () => ({ status: null }) }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const target = {
  repo: "org/demo", number: 22, title: "Check sign-out", state: "OPEN", isDraft: false,
  headRefOid: "a".repeat(40), baseRefOid: "b".repeat(40), baseRefName: "main", headRefName: "change",
  additions: 2, deletions: 1,
};

function open(events: object[], isDraft = false) {
  const draftFeedback = vi.fn();
  const post = vi.fn();
  vi.stubGlobal("fetch", async (url: string, options: RequestInit) => {
    if (url.includes("/detail?")) return Response.json({ ...target, isDraft });
    if (!url.endsWith("/ship")) throw new Error("unexpected request");
    post(JSON.parse(String(options.body)));
    return new Response(events.map((row) => JSON.stringify(row) + "\n").join(""), {
      headers: { "content-type": "application/x-ndjson" },
    });
  });
  const provider = { id: "chosen", label: "Chosen", agent: "test", connected: true, ship_review: true };
  render(<ShipDialog initial="org/demo#22" close={vi.fn()} draftFeedback={draftFeedback}
    providers={[{ ...provider, id: "ineligible", ship_review: false }, provider] as ProviderOption[]} />);
  return { draftFeedback, post };
}

it("binds all four independent assignments to the chosen revision only on launch", async () => {
  const { post } = open([{ stage: "queued" }]);
  const launch = await screen.findByRole("button", { name: "Start and allow merge" });
  expect(post).not.toHaveBeenCalled();
  fireEvent.click(launch);
  expect(await screen.findByText(/Added to the merge queue/)).toBeTruthy();
  expect(post).toHaveBeenCalledExactlyOnceWith({
    repo: "org/demo", number: 22, head: target.headRefOid, base: target.baseRefOid, target: "main",
    allow_merge: true, language: "en",
    team: { review: "chosen", security: "chosen", privacy: "chosen", approve: "chosen" },
  });
});

it("keeps draft reviews read-only and hands findings back only on explicit selection", async () => {
  const { post, draftFeedback } = open([
    { stage: "reviewing", round: 1 },
    { stage: "report", role: "privacy", verdict: "block", reason: "Address in log" },
    { stage: "decision", decision: "feedback", reason: "Remove the address" },
    { stage: "feedback" },
  ], true);
  await screen.findByText(target.title);
  expect((screen.getByRole("checkbox") as HTMLInputElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Review only" }));
  const draft = await screen.findByRole("button", { name: "Draft feedback in chat" });
  expect(post.mock.calls[0][0].allow_merge).toBe(false);
  expect(draftFeedback).not.toHaveBeenCalled();
  fireEvent.click(draft);
  expect(draftFeedback.mock.calls[0][0]).toContain("Address in log");
  expect(draftFeedback.mock.calls[0][0]).toContain(target.headRefOid);
});

it("treats a stream that ends on an approval recommendation as incomplete", async () => {
  open([{ stage: "decision", decision: "merge", reason: "Looks good" }]);
  fireEvent.click(await screen.findByRole("button", { name: "Start and allow merge" }));
  expect(await screen.findByText(/did not return a complete result/)).toBeTruthy();
  expect(screen.queryByText("Merged")).toBeNull();
});
