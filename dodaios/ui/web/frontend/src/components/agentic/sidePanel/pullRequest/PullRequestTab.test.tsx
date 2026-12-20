import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { loadDeferredLocalePartition } from "@/i18n";
import { usePullRequestPanelStore } from "@/store/idePullRequest";
import { useEventStore } from "@/store/events";
import type { Detail } from "@/views/codeReview/api";
import { detail, HEAD } from "./pullRequest.fixture";
import { PullRequestTab } from "./PullRequestTab";
import { CONFIRM_MS } from "./useInlineConfirm";

vi.mock("@/views/codeReview/ReviewChat", () => ({ ReviewChat: () => <div data-testid="review-chat" /> }));
const thread = vi.hoisted(() => vi.fn());
vi.mock("@/components/agentic/threads/openCodingThread", () => ({ openCodingThread: thread, showCodingThreads: vi.fn() }));

let current: Detail;
const posts: Record<string, unknown>[] = [];
const json = (body: object, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function mount() {
  render(<QueryClientProvider client={new QueryClient()}><PullRequestTab /></QueryClientProvider>);
}

beforeEach(async () => {
  await loadDeferredLocalePartition("ide", "en");
  localStorage.clear();
  posts.length = 0;
  current = detail();
  usePullRequestPanelStore.setState({ current: { repo: "org/app", number: 12 }, recent: [] });
  vi.stubGlobal("fetch", vi.fn(async (raw: string, init?: RequestInit) => {
    const url = new URL(raw, "https://local.test");
    if (url.pathname.endsWith("/detail")) return json(current);
    if (url.pathname.endsWith("/submit")) {
      posts.push(JSON.parse(String(init?.body)));
      return json({ ok: true });
    }
    return json({ detail: "Not Found" }, 404);
  }));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  thread.mockClear();
});

describe("the Pull request tab", () => {
  it("shows the pull request the way it stands on GitHub", async () => {
    mount();
    expect((await screen.findByTestId("pr-title")).textContent).toBe("Add a panel");
    expect(screen.getByTestId("pr-open-github").textContent).toContain("org/app#12");
    expect(screen.getByTestId("pr-branches").textContent).toBe("main←feature/panel");
    expect(screen.getByTestId("pr-size").textContent).toBe("3 files+10−2");
    expect(screen.getByTestId("pr-copy-checkout").textContent).toBe("gh pr checkout 12");
    expect(screen.getByTestId("pr-checks-summary").textContent).toBe("All 2 checks passed");
    expect(screen.getByTestId("pr-primary").textContent).toBe("Merge");
    expect(within(screen.getByTestId("pr-comments")).getByText("No comments yet.")).toBeTruthy();
  });

  it("merges only on the second click, bound to the revision on screen", async () => {
    mount();
    const merge = await screen.findByTestId("pr-primary");
    fireEvent.click(merge);
    expect(merge.textContent).toBe("Confirm merge?");
    expect(posts).toEqual([]);
    fireEvent.click(merge);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ repo: "org/app", number: 12, head: HEAD, action: "MERGE", method: "MERGE" });
    await waitFor(() => expect(useEventStore.getState().toasts.at(-1)?.message).toBe("Pull request merged"));
  });

  it("disarms a merge that was not confirmed in time", async () => {
    mount();
    const merge = await screen.findByTestId("pr-primary");
    vi.useFakeTimers();
    fireEvent.click(merge);
    expect(merge.textContent).toBe("Confirm merge?");
    act(() => { vi.advanceTimersByTime(CONFIRM_MS + 10); });
    expect(merge.textContent).toBe("Merge");
    vi.useRealTimers();
    fireEvent.click(merge);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(merge.textContent).toBe("Merge");
    expect(posts).toEqual([]);
  });

  it("remembers the merge method picked in the menu", async () => {
    mount();
    fireEvent.click(await screen.findByTestId("pr-more"));
    fireEvent.click(screen.getByTestId("pr-method-squash"));
    expect(screen.getByTestId("pr-primary").textContent).toBe("Squash and merge");
    cleanup();
    mount();
    expect((await screen.findByTestId("pr-primary")).textContent).toBe("Squash and merge");
  });

  it("explains why GitHub would refuse the merge and sends nothing", async () => {
    current = detail({ mergeStateStatus: "BLOCKED" });
    mount();
    const merge = await screen.findByTestId("pr-primary");
    expect(merge.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(merge);
    fireEvent.click(merge);
    expect(posts).toEqual([]);
  });

  it("joins the merge queue where the base branch has one", async () => {
    current = detail({ isMergeQueueEnabled: true });
    mount();
    const merge = await screen.findByTestId("pr-primary");
    expect(merge.textContent).toBe("Merge when ready");
    fireEvent.click(merge);
    fireEvent.click(merge);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "MERGE" }));
    await waitFor(() => expect(useEventStore.getState().toasts.at(-1)?.message).toBe("Added to the merge queue"));
  });

  it("arms auto-merge while checks still run, and marks a draft ready", async () => {
    current = detail({ commits: { nodes: [{ commit: { statusCheckRollup: { state: "PENDING", contexts: { totalCount: 1, nodes: [{ name: "test", status: "IN_PROGRESS" }] } } } }] } });
    mount();
    expect((await screen.findByTestId("pr-checks-summary")).textContent).toBe("1 of 1 running");
    const auto = screen.getByTestId("pr-primary");
    expect(auto.textContent).toBe("Auto-merge");
    fireEvent.click(auto);
    fireEvent.click(auto);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "ENABLE", method: "MERGE" }));
    cleanup();
    current = detail({ isDraft: true });
    mount();
    fireEvent.click(await screen.findByText("Ready for review"));
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "READY" }));
  });

  it("shows a queued or merged pull request without a merge button", async () => {
    current = detail({ isInMergeQueue: true, mergeQueueEntry: { position: 3 } });
    mount();
    expect((await screen.findByTestId("pr-state-queued")).textContent).toBe("Merge queue #3");
    fireEvent.click(screen.getByTestId("pr-more"));
    fireEvent.click(screen.getByTestId("pr-menu-dequeue"));
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "DEQUEUE" }));
    cleanup();
    current = detail({ state: "MERGED", headRef: { id: "ref" } });
    mount();
    expect((await screen.findByTestId("pr-state-merged")).textContent).toBe("Merged");
    expect(screen.queryByTestId("pr-primary")).toBeNull();
    fireEvent.click(screen.getByTestId("pr-more"));
    const remove = screen.getByTestId("pr-menu-delete_branch");
    expect(remove.textContent).toBe("Delete branch feature/panel");
    fireEvent.click(remove);
    expect(remove.textContent).toBe("Confirm delete?");
    fireEvent.click(remove);
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "DELETE_BRANCH" }));
  });

  it("approves in two clicks and posts comments to GitHub", async () => {
    mount();
    const approve = await screen.findByTestId("pr-approve");
    fireEvent.click(approve);
    expect(approve.textContent).toBe("Confirm approve?");
    fireEvent.click(approve);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "APPROVE" }));
    fireEvent.change(screen.getByLabelText("Leave a comment"), { target: { value: "Ship it" } });
    fireEvent.click(screen.getByTestId("pr-comment-send"));
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "NOTE", text: "Ship it" }));
  });

  it("hides bot comments on request and orders the rest", async () => {
    const note = (login: string, createdAt: string) => ({ author: { login }, body: `from ${login}`, createdAt, url: `https://github.com/c/${login}` });
    current = detail({ comments: { totalCount: 2, nodes: [note("sam", "2026-12-01T10:00:00Z"), note("ci[bot]", "2026-12-01T11:00:00Z")] } });
    mount();
    await screen.findByTestId("pr-comments");
    expect(screen.getAllByTestId("pr-comment").map((item) => item.textContent?.includes("from ci[bot]"))).toEqual([true, false]);
    fireEvent.click(screen.getByTestId("pr-comment-order"));
    expect(screen.getAllByTestId("pr-comment")[0].textContent).toContain("from sam");
    fireEvent.click(screen.getByTestId("pr-comment-filter"));
    fireEvent.click(screen.getByTestId("pr-filter-bots"));
    expect(screen.getAllByTestId("pr-comment")).toHaveLength(1);
    expect(screen.getByTestId("pr-comment-filter").textContent).toBe("1 hidden");
  });

  it("lays out the history and resolves conflicts through the agent's thread", async () => {
    current = detail({ mergeable: "CONFLICTING", agents: [{ thread: "t1", title: "Panel work", name: "Runner", model: "m" }],
      history: { totalCount: 1, nodes: [{ commit: { oid: HEAD, messageHeadline: "Add a panel", committedDate: "2026-12-01T08:30:00Z", author: { name: "Sam" } } }] } });
    mount();
    fireEvent.click(await screen.findByTestId("pr-primary"));
    expect(thread).toHaveBeenCalledWith("t1");
    fireEvent.click(screen.getByTestId("pr-tab-timeline"));
    expect(screen.getAllByTestId("pr-timeline-entry").map((entry) => entry.dataset.kind)).toEqual(["opened", "commit"]);
  });

  it("says what went wrong when GitHub is not connected", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "not_connected" }, 403)));
    mount();
    expect((await screen.findByTestId("pr-error")).textContent).toContain("Connect GitHub");
  });

  it("opens a pasted pull request from the picker", async () => {
    usePullRequestPanelStore.setState({ current: null, recent: [{ repo: "org/old", number: 3 }] });
    mount();
    expect(screen.getByTestId("pr-recent").textContent).toContain("org/old#3");
    fireEvent.change(screen.getByTestId("pr-picker-input"), { target: { value: "nope" } });
    fireEvent.submit(screen.getByTestId("pr-picker-input"));
    expect(screen.getByRole("alert").textContent).toBe("That is not a GitHub pull request link.");
    fireEvent.change(screen.getByTestId("pr-picker-input"), { target: { value: "https://github.com/org/app/pull/12" } });
    fireEvent.submit(screen.getByTestId("pr-picker-input"));
    expect(await screen.findByTestId("pr-title")).toBeTruthy();
    expect(usePullRequestPanelStore.getState().recent.map((ref) => ref.number)).toEqual([12, 3]);
  });
});
