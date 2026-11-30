import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadLocaleChunk } from "@/i18n";
import { TrustView } from "@/views/TrustView";

const BASE = {
  surface: "instructions",
  target: "me.md",
  version: 1,
  diff: "-old\n+new\n",
  author: "agent:lead",
  turn: "t1",
  reason: "the owner prefers short answers",
  core: false,
  core_reasons: [],
  gate: { status: "pass", checks: [{ name: "lead_routing", status: "pass", detail: "routing accuracy 90.0% -> 90.0%" }] },
  note: "",
  waits: "",
  created_ms: 1_700_000_000_000,
  updated_ms: 1_700_000_000_000,
};
const ROWS = [
  { ...BASE, id: "c5", surface: "parameter", target: "recall.min_score", state: "proposed", waits: "measurement", note: "a candidate" },
  { ...BASE, id: "c4", surface: "lesson", target: "a how-to note", state: "live" },
  { ...BASE, id: "c3", surface: "prompt", target: "persona", state: "proposed", core: true, core_reasons: ["it rewrites the persona"] },
  { ...BASE, id: "c2", state: "trial" },
  { ...BASE, id: "c1", surface: "skill", target: "tidy-desk", state: "blocked", note: "routing accuracy fell from 90.0% to 80.0%" },
];
const SUMMARY = { total: 5, candidates: 1, not_applied: 1, on_trial: 1, live: 1, reverted: 0, blocked: 1 };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Trust: self-changes", () => {
  it("lists changes with state and reason, asks for no approval, and rolls back", async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        calls.push(`${init?.method ?? "GET"} ${String(input)}`);
        const body = init?.method === "POST" ? { ok: true, change: ROWS[3] } : { changes: ROWS, summary: SUMMARY };
        return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );
    await loadLocaleChunk("trust");
    render(<TrustView initialTab="changes" />);
    await waitFor(() => expect(screen.getAllByTestId("self-change")).toHaveLength(5));
    const rows = screen.getAllByTestId("self-change");
    const states = screen.getAllByTestId("self-change-state").map((s) => s.textContent);
    expect(states).toEqual(["Being measured", "Live", "Not applied", "On trial", "Blocked"]);
    expect(rows[0].textContent).toContain("Value recall.min_score");
    expect(rows[0].textContent).not.toContain("Not applied");
    expect(rows[1].textContent).toContain("Note a how-to note");
    // One an earlier version left waiting for the person: readable, and there is nothing to decide.
    expect(rows[2].textContent).toContain("Not applied: it rewrites the persona");
    expect(rows[4].textContent).toContain("routing accuracy fell");
    const list = screen.getByTestId("self-changes").textContent ?? "";
    expect(list).not.toContain("trust.page.");
    expect(list).toContain("Nothing here waits for your approval.");
    expect(screen.queryByTestId("self-change-approve")).toBeNull();
    expect(screen.queryByTestId("self-change-reject")).toBeNull();
    expect(screen.getAllByTestId("self-change-rollback")).toHaveLength(2);
    expect(screen.getByTestId("self-changes-counts").textContent).toBe(
      "1 being measured, 1 on trial, 1 live, 0 reverted, 1 blocked, 1 not applied",
    );

    fireEvent.click(screen.getAllByTestId("self-change-diff-toggle")[3]);
    expect(screen.getByTestId("self-change-detail").textContent).toContain("+new");

    fireEvent.click(screen.getAllByTestId("self-change-rollback")[1]);
    await waitFor(() => expect(calls).toContain("POST /api/self-change/c2/rollback"));

    // Reverting everything since a time takes a second click.
    fireEvent.click(screen.getByTestId("self-changes-since-day"));
    expect(calls.some((c) => c.includes("rollback-since"))).toBe(false);
    fireEvent.click(await screen.findByTestId("self-changes-revert-confirm"));
    await waitFor(() => expect(calls.some((c) => c === "POST /api/self-change/rollback-since")).toBe(true));
  });

  it("says so when nothing was changed", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ changes: [], summary: { ...SUMMARY, total: 0, candidates: 0, not_applied: 0, on_trial: 0, live: 0, blocked: 0 } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    await loadLocaleChunk("trust");
    render(<TrustView initialTab="changes" />);
    expect(await screen.findByTestId("self-changes-empty")).toBeTruthy();
  });
});
