import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const openExternalUrl = vi.fn(async (_url: string) => true);
vi.mock("@/lib/openExternal", () => ({
  openExternalUrl: (url: string) => openExternalUrl(url),
}));

import { ActionLinkCards } from "./ActionLinkCards";
import type { TurnItem } from "./reduce";

afterEach(() => {
  cleanup();
  openExternalUrl.mockClear();
});

function makeTurn(blocks: TurnItem["blocks"]): TurnItem {
  return {
    type: "turn",
    id: "turn-1",
    startedMs: 1_700_000_000_000,
    durationMs: 2500,
    status: "done",
    provider: "codex",
    model: "gpt-5",
    effort: "",
    runner: "cli",
    usage: null,
    liveUsage: null,
    costUsd: null,
    error: null,
    blocks,
  };
}

describe("ActionLinkCards", () => {
  it("renders a GitHub Actions workflow run card and opens the URL on click", () => {
    const url = "https://github.com/Dodaios/Dodaios/actions/runs/47066820001";
    const turn = makeTurn([
      {
        kind: "tool",
        callId: "c1",
        name: "Bash",
        input: { command: "gh workflow run release-cut.yml -f bump=major" },
        output: url,
        isError: false,
        durationMs: 100,
        approval: null,
        startedMs: 1,
      },
      {
        kind: "text",
        id: "t1",
        text: `Workflow run: [Release cut v6.0.0](${url})`,
      },
    ]);

    render(<ActionLinkCards turn={turn} />);

    expect(screen.getByTestId("action-link-cards")).toBeTruthy();
    const card = screen.getByTestId("action-link-card");
    expect(card.getAttribute("data-kind")).toBe("github_workflow_run");
    expect(screen.getByTestId("action-link-github-icon")).toBeTruthy();
    expect(card.textContent).toContain("Release cut v6.0.0");
    expect(card.textContent).toContain("Dodaios/Dodaios");

    fireEvent.click(screen.getByTestId("action-link-open"));
    expect(openExternalUrl).toHaveBeenCalledTimes(1);
    expect(openExternalUrl).toHaveBeenCalledWith(url);
  });

  it("renders nothing when a turn has no actionable links", () => {
    const turn = makeTurn([
      {
        kind: "text",
        id: "t1",
        text: "All unit tests pass.",
      },
    ]);
    const { container } = render(<ActionLinkCards turn={turn} />);
    expect(container.firstChild).toBeNull();
  });

  it("omits GitHub PR links because pull requests render natively inline in responses", () => {
    const url = "https://github.com/Dodaios/Dodaios/pull/2223";
    const turn = makeTurn([
      {
        kind: "tool",
        callId: "c1",
        name: "Bash",
        input: { command: "gh pr create --fill" },
        output: url,
        isError: false,
        durationMs: 100,
        approval: null,
        startedMs: 1,
      },
    ]);

    const { container } = render(<ActionLinkCards turn={turn} />);
    expect(container.firstChild).toBeNull();
  });

  it("renders a compact chip for GitLab merge requests", () => {
    const url = "https://gitlab.com/acme/web/-/merge_requests/19";
    const turn = makeTurn([
      {
        kind: "tool",
        callId: "c1",
        name: "Bash",
        input: { command: "glab mr create --fill" },
        output: url,
        isError: false,
        durationMs: 100,
        approval: null,
        startedMs: 1,
      },
    ]);

    render(<ActionLinkCards turn={turn} />);
    const card = screen.getByTestId("action-link-card");
    expect(card.querySelector("article")).toBeNull();
    expect(card.tagName).toBe("SPAN");
    expect(card.textContent).toContain("#19");
    expect(card.textContent).toContain("acme/web");
    fireEvent.click(screen.getByTestId("action-link-open"));
    expect(openExternalUrl).toHaveBeenCalledWith(url);
  });
});
