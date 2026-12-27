import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

const showPullRequest = vi.fn((_ref: { repo: string; number: number }) => true);
vi.mock("@/components/agentic/sidePanel/browser/ideBrowserLinks", () => ({
  openLink: vi.fn(async () => true),
  showPullRequest: (ref: { repo: string; number: number }) => showPullRequest(ref),
}));

import { ChatMarkdown } from "./ChatMarkdown";
import { ChatPullRequestContext, linkBarePullRequests } from "./prInlineLinks";
import {
  resetPullRequestStatesForTests,
  seedPullRequestState,
  type PullRequestStateEntry,
} from "@/components/agentic/pullRequestStates";

function makeEntry(overrides: Partial<PullRequestStateEntry> & Pick<PullRequestStateEntry, "state">): PullRequestStateEntry {
  return {
    repo: "Dodaios/Dodaios",
    number: 2622,
    title: "Optimize startup chunks",
    url: "https://github.com/Dodaios/Dodaios/pull/2622",
    additions: 42,
    deletions: 12,
    ...overrides,
  };
}

beforeEach(() => {
  resetPullRequestStatesForTests();
  showPullRequest.mockClear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({
      ok: true,
      json: async () => ({ states: {}, connected: true }),
    })),
  );
});

afterEach(() => {
  cleanup();
  resetPullRequestStatesForTests();
  vi.unstubAllGlobals();
});

describe("linkBarePullRequests", () => {
  it("links PR #n with defaultRepo and explicit owner/repo#n while leaving code blocks untouched", () => {
    const input = [
      "PR #2622 is merged and Dodaios/Dodaios#2666 is waiting.",
      "Inline code `PR #2622` stays code.",
      "```",
      "PR #2622 inside fence",
      "```",
      "Random issue #99 is untouched.",
    ].join("\n");

    const out = linkBarePullRequests(input, { defaultRepo: "Dodaios/Dodaios" });
    expect(out).toContain("PR [#2622](https://github.com/Dodaios/Dodaios/pull/2622)");
    expect(out).toContain("[Dodaios/Dodaios#2666](https://github.com/Dodaios/Dodaios/pull/2666)");
    expect(out).toContain("`PR #2622`");
    expect(out).toContain("PR #2622 inside fence");
    expect(out).toContain("Random issue #99 is untouched.");
  });

  it("links bare #n only when explicitly known as a PR in context", () => {
    const known = new Map([[2622, "Dodaios/Dodaios"]]);
    const out = linkBarePullRequests("Merged #2622, unrelated #42.", { knownPrs: known });
    expect(out).toContain("[#2622](https://github.com/Dodaios/Dodaios/pull/2622)");
    expect(out).toContain("unrelated #42.");
  });
});

describe("PullRequestLink inside ChatMarkdown", () => {
  it("renders correct GitHub state icon and colour for every PR state and updates retroactively", () => {
    seedPullRequestState(makeEntry({ state: "open" }));
    render(
      <ChatPullRequestContext.Provider value={{ defaultRepo: "Dodaios/Dodaios" }}>
        <ChatMarkdown text="PR #2622 is open." />
        <ChatMarkdown text="PR #2622 is approved." />
      </ChatPullRequestContext.Provider>,
    );

    const links = screen.getAllByTestId("pr-link");
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link.getAttribute("data-pr-state")).toBe("open");
      const icon = link.querySelector('[data-testid="pr-link-icon"]');
      expect(icon?.getAttribute("data-icon")).toBe("git-pull-request");
      expect(icon?.getAttribute("class")).toContain("text-[#1a7f37]");
    }

    // Transition to queued (yellow merge-queue icon) -> both older and newer badges update!
    act(() => {
      seedPullRequestState(makeEntry({ state: "queued" }));
    });
    for (const link of screen.getAllByTestId("pr-link")) {
      expect(link.getAttribute("data-pr-state")).toBe("queued");
      const icon = link.querySelector('[data-testid="pr-link-icon"]');
      expect(icon?.getAttribute("data-icon")).toBe("git-merge-queue");
      expect(icon?.getAttribute("class")).toContain("text-[#9a6700]");
    }

    // Transition to merged (purple merge icon) -> both badges update retroactively!
    act(() => {
      seedPullRequestState(makeEntry({ state: "merged" }));
    });
    for (const link of screen.getAllByTestId("pr-link")) {
      expect(link.getAttribute("data-pr-state")).toBe("merged");
      const icon = link.querySelector('[data-testid="pr-link-icon"]');
      expect(icon?.getAttribute("data-icon")).toBe("git-merge");
      expect(icon?.getAttribute("class")).toContain("text-[#8250df]");
    }

    // Draft and closed states
    act(() => {
      seedPullRequestState(makeEntry({ state: "draft" }));
    });
    expect(screen.getAllByTestId("pr-link")[0].querySelector('[data-testid="pr-link-icon"]')?.getAttribute("data-icon")).toBe("git-pull-request-draft");

    act(() => {
      seedPullRequestState(makeEntry({ state: "closed" }));
    });
    const closedIcon = screen.getAllByTestId("pr-link")[0].querySelector('[data-testid="pr-link-icon"]');
    expect(closedIcon?.getAttribute("data-icon")).toBe("git-pull-request-closed");
    expect(closedIcon?.getAttribute("class")).toContain("text-[#cf222e]");
  });

  it("opens the Pull Request side panel when clicked", () => {
    seedPullRequestState(makeEntry({ state: "merged" }));
    render(
      <ChatMarkdown text="See [PR #2622](https://github.com/Dodaios/Dodaios/pull/2622) for details." />,
    );

    const link = screen.getByTestId("pr-link");
    fireEvent.click(link);
    expect(showPullRequest).toHaveBeenCalledTimes(1);
    expect(showPullRequest).toHaveBeenCalledWith({ repo: "Dodaios/Dodaios", number: 2622 });
  });
});
