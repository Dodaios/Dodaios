import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { usePullRequestPanelStore } from "@/store/idePullRequest";
import { GitHubStatusBadge } from "./SessionGitHubBadge";
import type { SessionGitHubStatus } from "./useSessionGitHub";
import { PANE_BRAND } from "./terminalThemes";

vi.mock("@/lib/openExternal", () => ({ openExternalUrl: vi.fn().mockResolvedValue(true) }));
afterEach(() => { cleanup(); vi.clearAllMocks(); usePullRequestPanelStore.setState({ current: null }); });

/** A pull request opens in the side panel's Pull request tab, never in a browser. */
function expectPullRequestShown(repo: string, number: number) {
  expect(usePullRequestPanelStore.getState().current).toEqual({ repo, number });
}

function status(extra: Partial<SessionGitHubStatus> = {}): SessionGitHubStatus {
  return {
    repo: "owner/repo", branch: "feature/test", url: "https://github.com/owner/repo/pull/7",
    owned: true, published: true, available: true, reason: "", fetched_at: Date.now() / 1000,
    state: "open", number: 7, title: "fix: header pull request card", additions: 42, deletions: 8,
    ci_stale: false,
    ci: { state: "running", url: "https://github.com/owner/repo/actions/runs/1", commit: "1234567",
      total: 2, passed: 1, failed: 0, running: 1, pending: 0, names: ["tests"] },
    ...extra,
  };
}

describe("session GitHub link", () => {
  it.each([null, status({ owned: false }),
    status({ owned: undefined as unknown as boolean })])("hides a pane without a branch", (value) => {
    const { container } = render(<GitHubStatusBadge status={value} appearance="dark" />);
    expect(container.innerHTML).toBe("");
  });

  it.each([
    status({ published: false, state: "branch", number: null }),
    status({ published: false, available: false }),
    status({ state: "branch", number: null, url: "https://github.com/owner/repo/tree/feature%2Ftest" }),
  ])("shows nothing for a branch without a pull request", (value) => {
    const { container } = render(<GitHubStatusBadge status={value} appearance="dark" />);
    expect(container.innerHTML).toBe("");
  });

  it.each(["draft", "open", "queued", "merged", "closed"] as const)("draws the %s pull request in GitHub's colour", (state) => {
    render(<GitHubStatusBadge status={status({ state })} appearance="dark" />);
    expect(screen.getByRole("link").querySelector("svg")?.getAttribute("class")).toMatch(/text-\[#/);
  });

  it("renders just one quiet icon even with running CI and merge warnings", () => {
    render(<GitHubStatusBadge status={status({ merge_status: "dirty", review: "changes_requested" })} appearance="dark" />);
    const link = screen.getByRole("link");
    expect(link.textContent).toBe("");
    expect(link.querySelectorAll("svg")).toHaveLength(1);
    expect(link.querySelector("svg")?.getAttribute("width")).toBe("16");
    expect(link.style.background).toBe("");
    expect(link.style.border).toBe("");
    expect(link.className).not.toMatch(/(?:^|\s)(?:bg-|border(?:\s|-))/);
    expect(link.getAttribute("title")).toBeNull();
    expect(screen.queryByText(/Running|#7/)).toBeNull();
  });

  it("opens the shared sidebar pull request card on hover for a single pull request", () => {
    render(<GitHubStatusBadge status={status()} appearance="dark" />);
    const link = screen.getByTestId("session-github-status");
    expect(screen.queryByTestId("session-github-branches")).toBeNull();

    fireEvent.mouseEnter(link);
    const card = screen.getByTestId("session-github-branches");
    expect(card.textContent).toContain("fix: header pull request card");
    expect(card.textContent).toContain("owner/repo #7");
    expect(card.textContent).toContain("+42");
    expect(card.textContent).toContain("−8");
    expect(card.querySelector("[title]")).toBeNull();

    fireEvent.click(screen.getByTestId("thread-pr-card-row-7"));
    expectPullRequestShown("owner/repo", 7);
    expect(screen.queryByTestId("session-github-branches")).toBeNull();
  });

  it.each(["draft", "open", "queued", "merged", "closed"] as const)("opens the %s pull request in the Pull request tab on click", (state) => {
    const drag = vi.fn();
    render(<div onPointerDown={drag} onClick={drag}><GitHubStatusBadge status={status({ state })} appearance="dark" /></div>);
    const link = screen.getByRole("link", { name: /#7/ });
    expect(link.getAttribute("href")).toBe("https://github.com/owner/repo/pull/7");
    fireEvent.pointerDown(link);
    fireEvent.click(link);
    expect(drag).not.toHaveBeenCalled();
    expectPullRequestShown("owner/repo", 7);
  });

  it("opens the upstream pull request for a fork's branch", () => {
    render(<GitHubStatusBadge status={status({ repo: "contributor/fork",
      url: "https://github.com/upstream/project/pull/7" })} appearance="dark" />);
    fireEvent.click(screen.getByRole("link", { name: /#7/ }));
    expectPullRequestShown("upstream/project", 7);
  });

  it.each(["https://github.com/", "https://github.com/owner/repo",
    "https://github.com.evil.invalid/owner/repo/pull/7", "https://github.com@evil.invalid/owner/repo/pull/7",
    "javascript:alert(1)", "https://github.com/owner/repo/pull/0"])("shows nothing for an invalid PR URL %s", (url) => {
    const { container } = render(<GitHubStatusBadge status={status({ url })} appearance="dark" />);
    expect(container.innerHTML).toBe("");
  });

  it.each(["light", "dark"] as const)("uses normal %s terminal chrome", (appearance) => {
    render(<GitHubStatusBadge status={status({ state: "merged" })} appearance={appearance} />);
    const reference = document.createElement("a");
    reference.style.color = PANE_BRAND[appearance].inkMuted;
    expect(screen.getByRole("link").style.color).toBe(reference.style.color);
  });

  it("rejects invalid repository link metadata", () => {
    const { container } = render(<GitHubStatusBadge status={status({ repo: "evil.invalid/a/b" })} appearance="dark" />);
    expect(container.innerHTML).toBe("");
  });
});

describe("a session with several pull requests", () => {
  const several = () => status({
    branch: "claude/still-open", url: "https://github.com/owner/repo/pull/9", number: 9, state: "open",
    title: "feat: open work", additions: 120, deletions: 14,
    others: [
      status({ branch: "claude/merged", url: "https://github.com/owner/repo/pull/8", number: 8, state: "merged",
        title: "fix: already merged", additions: 15, deletions: 3 }),
      status({ branch: "claude/closed", url: "https://github.com/owner/repo/pull/7", number: 7, state: "closed",
        title: "chore: closed draft", additions: 0, deletions: 0 }),
      status({ branch: "claude/local", published: false, state: "branch", number: null }),
    ],
  });

  it("shows one symbol with the number of pull requests and keeps the card closed until hovered or clicked", () => {
    render(<GitHubStatusBadge status={several()} appearance="dark" />);
    const button = screen.getByRole("button", { name: /#9.*#8.*#7/ });
    expect(button.textContent).toBe("3");
    expect(button.querySelectorAll("svg")).toHaveLength(1);
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(button.getAttribute("title")).toBeNull();
    expect(screen.queryByTestId("session-github-branches")).toBeNull();
  });

  it("opens the shared sidebar pull request card on hover with titles, states and diff stats", () => {
    render(<GitHubStatusBadge status={several()} appearance="dark" />);
    fireEvent.mouseEnter(screen.getByTestId("session-github-status"));
    const card = screen.getByTestId("session-github-branches");
    const rows = Array.from(card.querySelectorAll("[role=menuitem]"));
    expect(rows).toHaveLength(3);
    expect(rows[0].textContent).toContain("feat: open work");
    expect(rows[0].textContent).toContain("owner/repo #9");
    expect(rows[0].textContent).toContain("+120");
    expect(rows[0].textContent).toContain("−14");
    expect(rows[1].textContent).toContain("fix: already merged");
    expect(rows[1].textContent).toContain("owner/repo #8");
    expect(rows[2].textContent).toContain("chore: closed draft");
    expect(rows[2].textContent).toContain("owner/repo #7");
    expect(card.querySelector("[title]")).toBeNull();
  });

  it("opens the chosen pull request and closes the card", () => {
    const drag = vi.fn();
    render(<div onPointerDown={drag} onClick={drag}><GitHubStatusBadge status={several()} appearance="dark" /></div>);
    fireEvent.pointerDown(screen.getByTestId("session-github-status"));
    fireEvent.click(screen.getByTestId("session-github-status"));
    fireEvent.click(screen.getByTestId("thread-pr-card-row-8"));
    expectPullRequestShown("owner/repo", 8);
    expect(screen.queryByTestId("session-github-branches")).toBeNull();
    expect(drag).not.toHaveBeenCalled();
  });

  it("leaves a branch without a pull request out of the card", () => {
    render(<GitHubStatusBadge status={several()} appearance="dark" />);
    fireEvent.click(screen.getByTestId("session-github-status"));
    expect(screen.queryByText("claude/local")).toBeNull();
  });

  it("closes on Escape and on a press outside", () => {
    render(<GitHubStatusBadge status={several()} appearance="dark" />);
    const button = screen.getByTestId("session-github-status");
    fireEvent.click(button);
    const card = screen.getByTestId("session-github-branches");
    fireEvent.keyDown(card, { key: "Escape" });
    expect(screen.queryByTestId("session-github-branches")).toBeNull();
    fireEvent.click(button);
    expect(screen.getByTestId("session-github-branches")).toBeTruthy();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByTestId("session-github-branches")).toBeNull();
  });

  it("drops a listed branch with invalid repository metadata", () => {
    render(<GitHubStatusBadge status={status({ others: [status({ repo: "evil.invalid/a/b", branch: "x", number: 99 })] })} appearance="dark" />);
    expect(screen.getByRole("link")).toBeTruthy();
    expect(screen.queryByTestId("session-github-branches")).toBeNull();
  });
});

describe("a status that is still being confirmed", () => {
  it("shows nothing before anything is known", () => {
    const { container } = render(<GitHubStatusBadge status={null} pending appearance="dark" />);
    expect(container.innerHTML).toBe("");
  });

  it("keeps the symbol inside the spinner while refreshing", () => {
    const old = status({ state: "queued", fetched_at: Date.now() / 1000 - 600 });
    render(<GitHubStatusBadge status={old} pending appearance="dark" />);
    const link = screen.getByRole("link");
    expect(link.getAttribute("aria-label")).toContain("Refreshing GitHub status…");
    expect(screen.getByTestId("session-github-pending")).toBeTruthy();
    expect(link.querySelector("svg")?.getAttribute("width")).toBe("10");
  });

  it("spins round the symbol of a session with several pull requests", () => {
    const shown = status({ others: [status({ branch: "feature/other", number: 8, url: "https://github.com/owner/repo/pull/8", state: "merged" })] });
    render(<GitHubStatusBadge status={shown} pending appearance="light" />);
    const button = screen.getByTestId("session-github-status");
    expect(button.tagName).toBe("BUTTON");
    expect(button.textContent).toBe("2");
    expect(button.getAttribute("aria-label")).toContain("Refreshing GitHub status…");
    expect(screen.getByTestId("session-github-pending").style.color).toBe("rgb(139, 87, 0)");
  });

  it.each(["light", "dark"] as const)("takes the pending hue from the %s pane appearance", (appearance) => {
    render(<GitHubStatusBadge status={status()} pending appearance={appearance} />);
    const ring = screen.getByTestId("session-github-pending");
    expect(ring.style.color).toBe(appearance === "light" ? "rgb(139, 87, 0)" : "rgb(210, 148, 62)");
  });
});
