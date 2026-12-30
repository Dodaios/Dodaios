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
import { showPullRequest } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";

vi.mock("@/views/codeReview/ReviewChat", () => ({ ReviewChat: () => <div data-testid="review-chat" /> }));
const thread = vi.hoisted(() => vi.fn());
vi.mock("@/components/agentic/threads/openCodingThread", () => ({ openCodingThread: thread, showCodingThreads: vi.fn() }));

let current: Detail;
let linked: Record<string, string> = {};
/** What the next submit answers; the default is GitHub accepting it. */
let refusal: Response | null = null;
/** Reads of the pull request after a submit stay unanswered. */
let holdReads = false;
const posts: Record<string, unknown>[] = [];
const git: { path: string; body: Record<string, unknown> }[] = [];
const chats: { path: string; body: Record<string, unknown> }[] = [];
const json = (body: object, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function mount() {
  render(<QueryClientProvider client={new QueryClient()}><PullRequestTab /></QueryClientProvider>);
}

const note = (login: string, createdAt: string, extra: object = {}) =>
  ({ author: { login }, body: `from ${login}`, createdAt, url: `https://github.com/c/${login}/${createdAt}`, ...extra });

beforeEach(async () => {
  await loadDeferredLocalePartition("ide", "en");
  localStorage.clear();
  posts.length = 0;
  git.length = 0;
  chats.length = 0;
  linked = {};
  refusal = null;
  holdReads = false;
  useEventStore.setState({ toasts: [] });
  current = detail();
  usePullRequestPanelStore.setState({ current: { repo: "org/app", number: 12 }, recent: [] });
  vi.stubGlobal("fetch", vi.fn(async (raw: string, init?: RequestInit) => {
    const url = new URL(raw, "https://local.test");
    if (url.pathname.endsWith("/detail")) return holdReads ? new Promise<Response>(() => {}) : json(current);
    if (url.pathname.endsWith("/artifacts")) return json({ more: false, rows: [
      { number: 1, name: "Release notes", type: "generic", author: "bot", updatedAt: "2026-12-01T00:00:00Z", markdown: "**Ship it**", html: null },
      { number: 2, name: "Coverage", type: "embedded_html", author: null, updatedAt: null, markdown: null, html: "<h1>92%</h1>" },
    ] });
    if (url.pathname.endsWith("/submit")) {
      posts.push(JSON.parse(String(init?.body)));
      return refusal ?? json({ ok: true });
    }
    if (url.pathname.endsWith("/github/linked")) return json({ linked: {}, folders: linked });
    if (url.pathname === "/api/agentic-ide/git/fetch" || url.pathname === "/api/agentic-ide/git/prepare") {
      git.push({ path: url.pathname, body: JSON.parse(String(init?.body)) });
      return json({ ok: true, folder: "/work/app-pr", branch: "feature/panel", created: true, message: "Worktree ready" });
    }
    if (url.pathname.startsWith("/api/agent-chat/sessions")) {
      const body = JSON.parse(String(init?.body));
      chats.push({ path: url.pathname, body });
      return url.pathname.endsWith("/messages") ? json({ turn_id: "turn" }) : json({ session_id: "s9", ...body }, 201);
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
    expect(screen.getByTestId("pr-open-repo").textContent).toBe("org/app");
    expect(screen.getByTestId("pr-open-github").textContent).toBe("#12");
    expect(screen.getByTestId("pr-branches").textContent).toBe("mainfeature/panel");
    expect(screen.getByTestId("pr-size").textContent).toBe("3 files+10 −2");
    expect(screen.getByTestId("pr-copy-checkout").textContent).toBe("gh pr checkout 12");
    expect(screen.getByTestId("pr-checks-summary").textContent).toBe("All checks passed");
    expect(screen.getByTestId("pr-primary").textContent).toBe("Merge");
    expect(screen.queryByTestId("pr-checkout")).toBeNull();
    expect(within(screen.getByTestId("pr-comments")).getByText("No comments yet.")).toBeTruthy();
  });

  it("merges only on the second click, bound to the revision on screen", async () => {
    mount();
    const merge = await screen.findByTestId("pr-primary");
    holdReads = true;
    fireEvent.click(merge);
    expect(merge.textContent).toBe("Confirm merge?");
    expect(posts).toEqual([]);
    fireEvent.click(merge);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ repo: "org/app", number: 12, head: HEAD, action: "MERGE", method: "MERGE" });
    expect(await screen.findByTestId("pr-state-merged")).toBeTruthy();
    expect(useEventStore.getState().toasts).toEqual([]);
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
    expect(merge.textContent).toBe("Merge");
    holdReads = true;
    fireEvent.click(merge);
    fireEvent.click(merge);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "MERGE" }));
    expect(await screen.findByTestId("pr-state-armed")).toBeTruthy();
    expect(useEventStore.getState().toasts).toEqual([]);
  });

  it("arms auto-merge while checks still run, and marks a draft ready", async () => {
    current = detail({ commits: { nodes: [{ commit: { statusCheckRollup: { state: "PENDING", contexts: { totalCount: 1, nodes: [{ name: "test", status: "IN_PROGRESS" }] } } } }] } });
    mount();
    expect((await screen.findByTestId("pr-checks-summary")).textContent).toBe("1 of 1 running");
    fireEvent.click(screen.getByTestId("pr-checks-summary"));
    expect(within(screen.getByTestId("pr-checks-popover")).getByText("test")).toBeTruthy();
    const auto = screen.getByTestId("pr-primary");
    expect(auto.textContent).toBe("Auto-merge");
    fireEvent.click(auto);
    fireEvent.click(auto);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "ENABLE", method: "MERGE" }));
    cleanup();
    current = detail({ isDraft: true });
    mount();
    fireEvent.click(await screen.findByTestId("pr-primary"));
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "READY" }));
  });

  it("marks the merge button with where the pull request stands, not with what it would do", async () => {
    current = detail({ labels: { nodes: [{ name: "awaiting-approval", color: "fbca04" }] }, isMergeQueueEnabled: true });
    mount();
    const merge = await screen.findByTestId("pr-primary");
    expect(within(merge).getByTestId("pr-state-icon").dataset.state).toBe("open");
    holdReads = true;
    fireEvent.click(merge);
    fireEvent.click(merge);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "MERGE" }));
    // Accepted: auto-merge is on, the pull request is still open and no longer waits for approval.
    const armed = await screen.findByTestId("pr-state-armed");
    expect(within(armed).getByTestId("pr-state-icon").dataset.state).toBe("open");
    expect(screen.queryAllByTestId("pr-label").map((label) => label.textContent)).toEqual([]);
    cleanup();
    holdReads = false;
    current = detail({ isDraft: true });
    mount();
    expect(within(await screen.findByTestId("pr-primary")).getByTestId("pr-state-icon").dataset.state).toBe("draft");
  });

  it("shows a queued or merged pull request without a merge button", async () => {
    current = detail({ isInMergeQueue: true, mergeQueueEntry: { position: 3 } });
    mount();
    expect((await screen.findByTestId("pr-state-queued")).textContent).toBe("Merge queue #3");
    expect(within(screen.getByTestId("pr-state-queued")).getByTestId("pr-state-icon").dataset.state).toBe("queued");
    fireEvent.click(screen.getByTestId("pr-more"));
    fireEvent.click(screen.getByTestId("pr-menu-dequeue"));
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "DEQUEUE" }));
    cleanup();
    current = detail({ state: "MERGED", headRef: { id: "ref" } });
    mount();
    expect((await screen.findByTestId("pr-state-merged")).textContent).toBe("Merged");
    expect(within(screen.getByTestId("pr-state-merged")).getByTestId("pr-state-icon").dataset.state).toBe("merged");
    expect(screen.queryByTestId("pr-primary")).toBeNull();
    fireEvent.click(screen.getByTestId("pr-more"));
    const remove = screen.getByTestId("pr-menu-delete_branch");
    expect(remove.textContent).toBe("Delete branch feature/panel");
    fireEvent.click(remove);
    expect(remove.textContent).toBe("Confirm delete?");
    fireEvent.click(remove);
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "DELETE_BRANCH" }));
  });

  it("offers no merge for a feature bet's prototype, whatever its checks say", async () => {
    const running = { nodes: [{ commit: { statusCheckRollup: { state: "PENDING", contexts: { totalCount: 1, nodes: [{ name: "test", status: "IN_PROGRESS" }] } } } }] };
    for (const changes of [{}, { commits: running }]) {
      current = detail({ ...changes, neverMerged: true });
      mount();
      expect((await screen.findByTestId("pr-state-never-merged")).textContent).toBe("Never merged");
      expect(screen.queryByTestId("pr-primary")).toBeNull();
      fireEvent.click(screen.getByTestId("pr-more"));
      const menu = screen.getByTestId("pr-menu");
      for (const item of ["pr-menu-merge", "pr-menu-enable", "pr-method-squash"]) expect(within(menu).queryByTestId(item)).toBeNull();
      cleanup();
    }
    expect(posts).toEqual([]);
  });

  it("keeps the way out of the merge queue for a queued prototype, and nothing that merges", async () => {
    current = detail({ neverMerged: true, isInMergeQueue: true, mergeQueueEntry: { position: 1 } });
    mount();
    const queued = await screen.findByTestId("pr-state-queued");
    expect(queued.textContent).toBe("Merge queue #1");
    expect(screen.queryByTestId("pr-state-never-merged")).toBeNull();
    fireEvent.mouseEnter(queued.parentElement as HTMLElement);
    expect((await screen.findByRole("tooltip")).textContent).toContain("take it out with Remove from queue");
    fireEvent.mouseLeave(queued.parentElement as HTMLElement);
    fireEvent.click(screen.getByTestId("pr-more"));
    const menu = screen.getByTestId("pr-menu");
    for (const item of ["pr-menu-merge", "pr-menu-enable", "pr-method-squash"]) expect(within(menu).queryByTestId(item)).toBeNull();
    fireEvent.click(within(menu).getByTestId("pr-menu-dequeue"));
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "DEQUEUE" }));
  });

  it("shows a prototype armed for auto-merge as armed, with the way to turn it off", async () => {
    current = detail({ neverMerged: true, autoMergeRequest: { mergeMethod: "SQUASH" }, viewerCanDisableAutoMerge: true });
    mount();
    const armed = await screen.findByTestId("pr-state-armed");
    expect(armed.textContent).toBe("Auto-merge on");
    expect(screen.queryByTestId("pr-state-never-merged")).toBeNull();
    fireEvent.mouseEnter(armed.parentElement as HTMLElement);
    expect((await screen.findByRole("tooltip")).textContent).toContain("turn auto-merge off with Disable auto-merge");
    fireEvent.mouseLeave(armed.parentElement as HTMLElement);
    fireEvent.click(screen.getByTestId("pr-more"));
    const menu = screen.getByTestId("pr-menu");
    for (const item of ["pr-menu-merge", "pr-menu-enable", "pr-method-squash"]) expect(within(menu).queryByTestId(item)).toBeNull();
    fireEvent.click(within(menu).getByTestId("pr-menu-disable"));
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "DISABLE" }));
  });

  it("offers no auto-merge to a queued prototype, also to someone who cannot merge", async () => {
    const reader = { ...detail().repository, viewerPermission: "READ" };
    current = detail({ neverMerged: true, isInMergeQueue: true, repository: reader, viewerCanEnableAutoMerge: true });
    mount();
    fireEvent.click(await screen.findByTestId("pr-more"));
    const menu = screen.getByTestId("pr-menu");
    for (const item of ["pr-menu-merge", "pr-menu-enable", "pr-method-squash"]) expect(within(menu).queryByTestId(item)).toBeNull();
  });

  it("says why the server refused to merge a prototype", async () => {
    refusal = json({ detail: "never_merged" }, 409);
    mount();
    const merge = await screen.findByTestId("pr-primary");
    fireEvent.click(merge);
    fireEvent.click(merge);
    await waitFor(() => expect(useEventStore.getState().toasts.at(-1)?.message).toBe("This pull request is a feature bet's prototype: it is never merged."));
  });

  it("updates a branch that fell behind from the warning beside its base", async () => {
    current = detail({ mergeStateStatus: "BEHIND" });
    mount();
    fireEvent.click(await screen.findByTestId("pr-behind"));
    fireEvent.click(screen.getByTestId("pr-update-rebase"));
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "UPDATE_BRANCH", method: "REBASE" }));
  });

  it("approves in two clicks and comments from the composer in the corner", async () => {
    mount();
    const approve = await screen.findByTestId("pr-approve");
    fireEvent.click(approve);
    expect(approve.textContent).toBe("Confirm approve?");
    fireEvent.click(approve);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "APPROVE" }));
    fireEvent.click(screen.getByTestId("pr-composer-open"));
    fireEvent.change(screen.getByTestId("pr-composer-comment"), { target: { value: "Ship it" } });
    fireEvent.click(screen.getByTestId("pr-comment-send"));
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "NOTE", text: "Ship it" }));
    await waitFor(() => expect(screen.queryByTestId("pr-composer")).toBeNull());
  });

  it("submits a review with a verdict from the composer", async () => {
    mount();
    fireEvent.click(await screen.findByTestId("pr-composer-open"));
    fireEvent.click(screen.getByTestId("pr-composer-mode-review"));
    fireEvent.click(screen.getByTestId("pr-verdict-REQUEST_CHANGES"));
    const send = screen.getByTestId("pr-review-send");
    expect(send.hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByTestId("pr-composer-review"), { target: { value: "Needs a test" } });
    fireEvent.click(send);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "REQUEST_CHANGES", text: "Needs a test", comments: [] }));
  });

  it("hides bot comments by default and lists the rest newest first", async () => {
    current = detail({ comments: { totalCount: 3, nodes: [note("sam", "2026-12-01T10:00:00Z"), note("ci[bot]", "2026-12-01T11:00:00Z"), note("kim", "2026-12-01T12:00:00Z")] } });
    mount();
    await screen.findByTestId("pr-comments");
    expect(screen.getAllByTestId("pr-comment").map((item) => item.textContent?.includes("from kim"))).toEqual([true, false]);
    expect(screen.getByTestId("pr-comment-filter").textContent).toBe("1 hidden");
    fireEvent.click(screen.getByTestId("pr-comment-filter"));
    fireEvent.click(screen.getByTestId("pr-filter-bots"));
    expect(screen.getAllByTestId("pr-comment")).toHaveLength(3);
    fireEvent.click(screen.getByTestId("pr-comment-order"));
    expect(screen.getAllByTestId("pr-comment")[0].textContent).toContain("from sam");
  });

  it("answers and resolves a review thread in place", async () => {
    current = detail({ reviewThreads: { totalCount: 1, nodes: [{
      id: "PRRT_1", path: "src/panel.ts", line: 4, originalLine: 4, diffSide: "RIGHT", isResolved: false, isOutdated: false,
      viewerCanReply: true, viewerCanResolve: true, viewerCanUnresolve: false,
      comments: { totalCount: 2, nodes: [note("kim", "2026-12-01T10:00:00Z"), note("sam", "2026-12-01T11:00:00Z")] },
    }] } });
    mount();
    const card = await screen.findByTestId("pr-comment");
    expect(card.textContent).toContain("src/panel.ts:4");
    expect(card.textContent).toContain("from kim");
    expect(card.textContent).toContain("from sam");
    fireEvent.click(within(card).getByTestId("pr-thread-reply"));
    fireEvent.change(within(card).getByTestId("pr-thread-reply-input"), { target: { value: "Done" } });
    fireEvent.click(within(card).getByTestId("pr-thread-reply-send"));
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "REPLY", thread: "PRRT_1", text: "Done" }));
    fireEvent.click(within(card).getByTestId("pr-thread-resolve"));
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "RESOLVE", thread: "PRRT_1" }));
  });

  it("edits the title in place and toggles labels from the picker", async () => {
    current = detail({ repository: { ...detail().repository, labels: { nodes: [{ name: "bug", color: "d73a4a" }, { name: "ide", color: "0e8a16" }] } },
      labels: { nodes: [{ name: "bug", color: "d73a4a" }] } });
    mount();
    fireEvent.click(await screen.findByTestId("pr-edit-title"));
    fireEvent.change(screen.getByTestId("pr-title-input"), { target: { value: "Add the panel" } });
    fireEvent.submit(screen.getByTestId("pr-title-input"));
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "TITLE", text: "Add the panel" }));
    fireEvent.click(screen.getByTestId("pr-add-label"));
    const [bug, ide] = screen.getAllByTestId("pr-label-choice");
    expect(bug.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(ide);
    await waitFor(() => expect(posts[1]).toMatchObject({ action: "ADD_LABEL", text: "ide" }));
    fireEvent.click(bug);
    await waitFor(() => expect(posts[2]).toMatchObject({ action: "REMOVE_LABEL", text: "bug" }));
  });

  it("checks a pull request out in a worktree of its connected folder", async () => {
    linked = { "org/app": "/work/app" };
    current = detail({ headRef: { id: "ref" }, headRepository: { nameWithOwner: "org/app" } });
    mount();
    fireEvent.click(await screen.findByTestId("pr-checkout"));
    fireEvent.click(screen.getByTestId("pr-checkout-worktree"));
    await waitFor(() => expect(git).toHaveLength(2));
    expect(git[1]).toEqual({ path: "/api/agentic-ide/git/prepare",
      body: { folder: "/work/app", mode: "new_worktree", branch: "feature/panel", base: "origin/feature/panel" } });
    cleanup();
    current = detail({ headRef: { id: "ref" }, headRepository: { nameWithOwner: "someone/fork" } });
    mount();
    await screen.findByTestId("pr-title");
    expect(screen.queryByTestId("pr-checkout")).toBeNull();
  });

  it("shows the artifacts of the current head, HTML only on request and sandboxed", async () => {
    mount();
    fireEvent.click(await screen.findByTestId("pr-tab-artifacts"));
    const cards = await screen.findAllByTestId("pr-artifact");
    expect(cards[0].textContent).toContain("Ship it");
    expect(cards[1].querySelector("iframe")).toBeNull();
    fireEvent.click(within(cards[1]).getByTestId("pr-artifact-mode-preview"));
    expect(cards[1].querySelector("iframe")?.getAttribute("sandbox")).toBe("");
  });

  it("lays out the history and hands conflicts to the thread that opened the pull request", async () => {
    current = detail({ mergeable: "CONFLICTING", agents: [{ thread: "t1", title: "Panel work", name: "Runner", model: "m" }],
      history: { totalCount: 1, nodes: [{ commit: { oid: HEAD, messageHeadline: "Add a panel", committedDate: "2026-12-01T08:30:00Z", author: { name: "Sam" } } }] } });
    mount();
    fireEvent.click(await screen.findByTestId("pr-primary"));
    await waitFor(() => expect(thread).toHaveBeenCalledWith("t1"));
    expect(chats.map((chat) => chat.path)).toEqual(["/api/agent-chat/sessions/t1/messages"]);
    expect(chats[0].body.text).toContain("Its branch is `feature/panel`");
    fireEvent.click(screen.getByTestId("pr-tab-timeline"));
    expect(screen.getAllByTestId("pr-timeline-entry").map((entry) => entry.dataset.kind)).toEqual(["commit", "opened"]);
    fireEvent.click(screen.getByTestId("pr-timeline-order"));
    expect(screen.getAllByTestId("pr-timeline-entry").map((entry) => entry.dataset.kind)).toEqual(["opened", "commit"]);
  });

  it("starts a coding agent on the pull request's branch to resolve its conflicts", async () => {
    current = detail({ mergeable: "CONFLICTING", headRef: { id: "ref" }, headRepository: { nameWithOwner: "org/app" } });
    linked = { "org/app": "/work/app" };
    localStorage.setItem("jarvis.ide.threadSeat.v1", JSON.stringify({ provider: "claude-api", model: "m1", effort: "high", permissionMode: "default" }));
    mount();
    const button = await screen.findByTestId("pr-primary");
    expect(button.textContent).toBe("Resolve conflicts");
    fireEvent.click(button);

    await waitFor(() => expect(thread).toHaveBeenCalledWith("s9"));
    expect(git.map((call) => call.body)).toEqual([
      { folder: "/work/app" },
      { folder: "/work/app", mode: "new_worktree", branch: "feature/panel", base: "origin/feature/panel" },
    ]);
    expect(chats[0]).toMatchObject({ path: "/api/agent-chat/sessions",
      body: { provider: "claude-api", model: "m1", effort: "high", permission_mode: "default", cwd: "/work/app-pr", surface: "agent" } });
    expect(chats[1].path).toBe("/api/agent-chat/sessions/s9/messages");
    const prompt = String(chats[1].body.text);
    expect(prompt).toContain("Pull request #12 (https://github.com/org/app/pull/12) conflicts with its base branch `main`.");
    expect(prompt).toContain("Its branch `feature/panel` is checked out in this folder");
    expect(prompt).toContain("then push the branch");
  });

  it("says what went wrong when GitHub is not connected", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "not_connected" }, 403)));
    mount();
    expect((await screen.findByTestId("pr-error")).textContent).toContain("Connect GitHub");
  });

  it("opens a pasted pull request from the picker and goes back to it", async () => {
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
    fireEvent.click(screen.getByTestId("pr-back"));
    expect(screen.getByTestId("pr-picker")).toBeTruthy();
  });

  it("shows an accepted decision at once and reads only this pull request again", async () => {
    current = detail({ isDraft: true });
    mount();
    const ready = await screen.findByTestId("pr-primary");
    holdReads = true;
    fireEvent.click(ready);
    await waitFor(() => expect(posts[0]).toMatchObject({ action: "READY" }));
    // The read behind it has not answered yet: what shows is GitHub's acceptance.
    await waitFor(() => expect(screen.getByTestId("pr-primary").textContent).toBe("Merge"));
    const reads = vi.mocked(fetch).mock.calls.map(([raw]) => new URL(String(raw), "https://local.test"));
    expect(reads.every((url) => !url.pathname.endsWith("/inbox"))).toBe(true);
    expect(reads.filter((url) => url.pathname.endsWith("/detail")).every((url) => url.searchParams.get("lean") === "1")).toBe(true);
  });

  it("asks for a restart when the running server predates a decision", async () => {
    current = detail({ isDraft: true });
    refusal = json({ detail: [{ type: "literal_error", loc: ["body", "action"] }] }, 422);
    mount();
    fireEvent.click(await screen.findByTestId("pr-primary"));
    await waitFor(() => expect(useEventStore.getState().toasts.at(-1)?.message).toBe("This needs the updated app. Restart Dodaios, then try again."));
    expect(screen.getByTestId("pr-primary").textContent).toBe("Ready for review");
  });

  it("asks for a connected folder before checking out", async () => {
    current = detail({ headRef: { id: "ref" }, headRepository: { nameWithOwner: "org/app" } });
    mount();
    fireEvent.click(await screen.findByTestId("pr-checkout"));
    fireEvent.click(screen.getByTestId("pr-checkout-worktree"));
    await waitFor(() => expect(useEventStore.getState().toasts.at(-1)?.message).toBe("Connect a folder of org/app first, then check it out."));
    expect(git).toEqual([]);
  });

  it("loads the diff only when the Code tab opens, breaking long lines to the panel's width", async () => {
    mount();
    fireEvent.click(await screen.findByTestId("pr-tab-code"));
    const filter = await screen.findByLabelText("Filter loaded files");
    expect(filter.closest(".cr-changes")?.classList.contains("cr-wrap")).toBe(true);
  });

  it("starts reading a clicked pull request before its tab is drawn, and reads it once", async () => {
    usePullRequestPanelStore.setState({ current: null, recent: [] });
    showPullRequest({ repo: "org/app", number: 12 });
    mount();
    expect(await screen.findByTestId("pr-title")).toBeTruthy();
    const reads = vi.mocked(fetch).mock.calls.filter(([raw]) => String(raw).includes("/detail"));
    expect(reads).toHaveLength(1);
  });
});
