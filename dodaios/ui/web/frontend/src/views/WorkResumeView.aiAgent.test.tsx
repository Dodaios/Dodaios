import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { WorkResumeView } from "./WorkResumeView";

vi.mock("@/i18n", () => ({
  useT: () => (key: string) => key,
  fill: (text: string, values: Record<string, string | number>) =>
    `${text} ${Object.values(values).join(" ")}`,
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const SUMMARY = {
  sections: { needs_you: [], interrupted: [], running: [], open: [], finished: [], recently_finished: [] },
  all: [],
  counts: { needs_you: 0, interrupted: 0, running: 0, open: 0, finished: 0 },
  unreadable: [],
  last_visit_ms: 0,
  ai_line_pending: false,
  ai_line_unavailable: false,
};
const AGENTS = [
  { id: "codex", label: "Codex", model: "gpt-6-luna", billing: "included", subscription: true },
  { id: "claude-cli", label: "Claude", model: "haiku", billing: "included", subscription: true },
];

/** A backend that records every settings write, like the real one keeps it. */
function backend() {
  const writes: { ai_front_lines: boolean; ai_agent: string }[] = [];
  let settings = { enabled: false, provider: "ollama", model: "qwen3.5:4b", billing: "included" };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
      if (path.startsWith("/api/work-resume/summary")) return ok(SUMMARY);
      if (path === "/api/work-resume/ai-agents") return ok({ agents: AGENTS });
      if (path === "/api/work-resume/settings" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body)) as { ai_front_lines: boolean; ai_agent: string };
        writes.push(body);
        const agent = AGENTS.find((a) => a.id === body.ai_agent);
        settings = { enabled: body.ai_front_lines, provider: agent?.id ?? "", model: agent?.model ?? "", billing: "included" };
        return ok({ ai_front_lines: settings });
      }
      if (path === "/api/work-resume/settings") return ok({ ai_front_lines: settings });
      return ok({});
    }),
  );
  return writes;
}

it("asks which agent writes the lines and turns them on with that agent", async () => {
  const writes = backend();
  render(<WorkResumeView />);

  fireEvent.click(await screen.findByTestId("work-resume-ai-lines"));
  const select = await screen.findByTestId("work-resume-ai-agent-select");
  expect(select.textContent).toContain("Codex");
  fireEvent.click(select);
  expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual(["Codex", "Claude"]);

  fireEvent.click(screen.getByRole("option", { name: "Claude" }));
  // The disclosure names the fast model the app picked, not one the person chose.
  expect(screen.getByText(/haiku/)).toBeTruthy();

  fireEvent.click(screen.getByTestId("work-resume-ai-lines-confirm"));
  await waitFor(() => expect(writes).toEqual([{ ai_front_lines: true, ai_agent: "claude-cli" }]));
  expect(await screen.findByTestId("work-resume-ai-agent")).toBeTruthy();
});
