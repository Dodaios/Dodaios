import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { loadDeferredLocalePartition, loadLocaleChunk } from "@/i18n";
import CodeReviewView from "./CodeReviewView";
import { parseRef } from "./api";

vi.mock("./ReviewChat", () => ({ ReviewChat: () => null }));
const jump = vi.hoisted(() => vi.fn());
vi.mock("@/components/agentic/threads/openCodingThread", () => ({ openCodingThread: jump }));

const pr = {
  repo: "org/project", number: 7, title: "Handle missing files", state: "OPEN", body: "## Why\n\n![tracking](https://example.com/image)",
  login: "sam", author: { login: "sam" }, viewerDidAuthor: true, isDraft: false, mergeable: "CONFLICTING",
  createdAt: "2026-03-02T08:00:00Z", updatedAt: "2026-03-02T09:00:00Z",
  headRefName: "fix", baseRefName: "main", headRefOid: "a".repeat(40), baseRefOid: "b".repeat(40),
  additions: 1, deletions: 1, changedFiles: 1, commits: { nodes: [] },
  labels: { nodes: [{ name: "blocked", color: "ff0022" }] },
  agents: [{ name: "Runner A", model: "small", thread: "s1", title: "Handle input" }],
  reviewRequests: { nodes: [] }, repository: { squashMergeAllowed: true },
  reviews: { nodes: [], totalCount: 0 }, comments: { nodes: [], totalCount: 0 },
  reviewThreads: { nodes: [], totalCount: 0 },
};
const posts: unknown[] = [];
let offline = false;
vi.mock("@/components/agentic/useSessionGitHub", () => ({
  useThreadGitHub: () => ({ status: null, pending: false }),
  useSessionGitHubPane: () => ({ status: null, pending: false }),
}));
const json = (body: object) => new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
function mount() {
  render(<QueryClientProvider client={new QueryClient()}><CodeReviewView/></QueryClientProvider>);
}

beforeEach(async () => {
  await loadDeferredLocalePartition("ide", "en");
  await loadLocaleChunk("agent_reviews", "en");
  offline = false;
  localStorage.clear();
  posts.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (raw: string, init?: RequestInit) => {
    const url = new URL(raw, "https://local.test");
    if (url.pathname.endsWith("/panes")) return json({ panes: [] });
    if (url.pathname.endsWith("/threads")) return json({ sessions: offline ? [{
      session_id: "abc", title: "Work without GitHub", model: "test", provider: "local", cwd: "/tmp/project",
      updated_ms: 1000, pulls: [],
    }] : [], more: false });
    if (url.pathname.endsWith("/work")) return json({ branch: "feature", head: "a".repeat(40),
      commits: [{ oid: "a".repeat(40), messageHeadline: "Add new field", author: { name: "Sam" } }],
      localMain: true, githubMain: null, files: [{ path: "sample.py", added: 2, removed: 1 }] });
    if (url.pathname.endsWith("/inbox")) {
      if (offline) return new Response(JSON.stringify({ detail: "not_connected" }),
        { status: 403, headers: { "Content-Type": "application/json" } });
      const rows = url.searchParams.get("scope") === "mine" ? [pr] : [];
      return json({ login: "sam", rows, total: rows.length, next: null });
    }
    if (url.pathname.endsWith("/files")) return json({ rows: [{
      filename: "src/app.ts", additions: 1, deletions: 1, patch: "@@ -8 +8 @@\n-old\n+new",
    }] });
    if (url.pathname.endsWith("/submit")) {
      posts.push(JSON.parse(String(init?.body)));
      return json({ ok: true });
    }
    return json({ ...pr, number: Number(url.searchParams.get("number")), localMain: false, githubMain: true,
      history: { totalCount: 1, nodes: [{ commit: { oid: "c".repeat(40), messageHeadline: "Test missing files", author: { name: "Alex" } } }] },
      commits: { nodes: [{ commit: { statusCheckRollup: { state: "FAILURE", contexts: {
        nodes: [{ name: "Build", conclusion: "FAILURE" }], totalCount: 1 } } } }] } });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

it("opens only GitHub PR links and short references", () => {
  expect(parseRef("https://github.com/org/project/pull/42/files#diff")).toEqual({ repo: "org/project", number: 42 });
  expect(parseRef("org/project#7")).toEqual({ repo: "org/project", number: 7 });
  expect(parseRef("https://github.com.evil/org/project/pull/7")).toBeNull();
  expect(parseRef("https://github.com/org/../pull/7")).toBeNull();
});

it("shows attribution independently of author, skips remote images and blocks self-approval", async () => {
  mount();
  await screen.findByText("Merge conflicts");
  expect(screen.getByText("blocked")).toBeTruthy();
  expect(screen.queryByRole("img", { name: "tracking" })).toBeNull();
  expect((screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByText("small"));
  expect(jump).toHaveBeenCalledWith("s1");
  fireEvent.click(screen.getByRole("button", { name: "Pin" }));
  expect(screen.getByText("Pinned")).toBeTruthy();
  const search = screen.getByPlaceholderText("Search or paste a PR link");
  fireEvent.change(search, { target: { value: "org/project#99" } });
  fireEvent.submit(search.closest("form")!);
  expect(await screen.findByText("org/project #99")).toBeTruthy();
  expect(posts).toHaveLength(0);
});

it("holds line comments until review submission and sends the exact revision", async () => {
  mount();
  fireEvent.click(await screen.findByRole("button", { name: /Changes/ }));
  const lines = await screen.findAllByRole("button", { name: "Comment on line 8" });
  fireEvent.click(lines[1]);
  fireEvent.change(screen.getByRole("textbox", { name: "Comment on line" }), { target: { value: "Check this" } });
  fireEvent.click(screen.getByRole("button", { name: "Add to review" }));
  fireEvent.click(screen.getByRole("button", { name: "Review (1)" }));
  expect(posts).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: /Send to GitHub/ }));
  await waitFor(() => expect(posts).toEqual([{
    repo: pr.repo, number: 7, head: pr.headRefOid, base: pr.baseRefOid, action: "COMMENT", text: "",
    comments: [{ path: "src/app.ts", line: 8, side: "RIGHT", body: "Check this" }],
  }]));
});

it("keeps the viewed marker tied to the displayed revision", async () => {
  mount();
  fireEvent.click(await screen.findByRole("button", { name: /Changes/ }));
  fireEvent.click(await screen.findByRole("checkbox", { name: "Viewed" }));
  expect(screen.getByText("1 / 1 Viewed")).toBeTruthy();
  expect(Object.keys(localStorage).some((key) => key.includes(pr.headRefOid) && key.includes(pr.baseRefOid))).toBe(true);
});

it("keeps local work visible without a GitHub account or pull request", async () => {
  offline = true;
  mount();
  await screen.findByRole("heading", { name: "Work without GitHub" });
  expect(await screen.findByText("Included")).toBeTruthy();
  expect(screen.getAllByText("Unknown").length).toBeGreaterThan(0);
  fireEvent.click(screen.getByRole("button", { name: /Changes/ }));
  expect(await screen.findByText("sample.py")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Commits/ }));
  expect(screen.getByText("Add new field")).toBeTruthy();
  expect(posts).toHaveLength(0);
});

it("shows independent main facts and separate commit and check lists", async () => {
  mount();
  await screen.findByText("Not included");
  expect(screen.getByText("Included")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Commits/ }));
  expect(screen.getByText("Test missing files")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: /Checks/ }));
  expect(screen.getByText("Build")).toBeTruthy();
  expect(screen.getByText("Failed")).toBeTruthy();
});
