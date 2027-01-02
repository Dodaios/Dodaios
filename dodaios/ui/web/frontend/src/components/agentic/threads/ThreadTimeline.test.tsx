import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents, type NoticeItem, type ToolBlock, type TurnBlock, type TurnItem, type TurnStatus } from "@/components/agentchat/reduce";
import { petKeys } from "@/hooks/usePets";
import type { PetsState } from "@/lib/petsApi";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { useSideFileStore } from "@/store/sideFile";
import { pictureUrls, ThreadTimeline } from "./ThreadTimeline";
import { clearChatFileStatsCache } from "./useChatFileStats";

const tool = (id: string, command: string, over: Partial<ToolBlock> = {}): ToolBlock => ({
  kind: "tool", callId: id, name: "Bash", input: { command }, output: "ok", isError: false,
  durationMs: 300, approval: null, startedMs: 1, ...over,
});
const thought = (id: string, text: string, live = false): TurnBlock => ({ kind: "reasoning", id, text, durationMs: live ? null : 4200, live, startedMs: 1 });

function turn(blocks: TurnBlock[], status: TurnStatus = "done"): TurnItem {
  return {
    type: "turn", id: "t1", provider: "claude-api", model: "", effort: "", runner: "", status, blocks,
    startedMs: Date.now(), durationMs: status === "running" ? null : 5000, usage: null, liveUsage: null, costUsd: null, error: null,
  };
}

const show = (item: TurnItem) => render(<ThreadTimeline items={[item]} sessionId="s1" bottomInset={0} />);

function devinNotice(kind: string, cloudUrl = "https://app.devin.ai/sessions/one"): NoticeItem {
  return { type: "notice", id: kind, kind, text: "", agentName: "", agentId: "", status: "",
    tsMs: Date.now(), data: { kind, cloud_url: cloudUrl }, resolved: "" };
}

afterEach(cleanup);

describe("Devin Cloud notices", () => {
  it("shows a cloud approval waiting for the person", () => {
    render(<ThreadTimeline items={[devinNotice("devin_cloud_approval_waiting", "")]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByTestId("devin-cloud-notice").textContent).toContain("waiting for your approval");
  });
  it("keeps the session link and warns that Stop may leave cloud credit running", () => {
    render(<ThreadTimeline items={[devinNotice("devin_cloud_stop_warning")]} sessionId="s1" bottomInset={0} />);
    const notice = screen.getByTestId("devin-cloud-notice");
    expect(notice.textContent).toMatch(/may keep working|credit/i);
    const link = screen.getByRole("link", { name: /Devin Cloud/i });
    expect(link.getAttribute("href")).toBe("https://app.devin.ai/sessions/one");
  });

  it("does not render a dangerous session link", () => {
    render(<ThreadTimeline items={[devinNotice("devin_cloud_still_working", "javascript:alert(1)")]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByTestId("devin-cloud-notice")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("does not link a persisted Cloud API attachment notice", () => {
    render(<ThreadTimeline items={[devinNotice("devin_cloud_session", "https://api.devin.ai/v3/organizations/example/attachments")]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByTestId("devin-cloud-notice")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /Devin Cloud/i })).toBeNull();
  });

  it("distinguishes a confirmed end from a quiet session and shows account limits", () => {
    render(<ThreadTimeline items={[
      devinNotice("devin_cloud_still_working"),
      devinNotice("devin_cloud_end_confirmed"),
      { ...devinNotice("devin_account_limit", ""), text: "No credit left" },
    ]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByText(/may still be working/)).toBeTruthy();
    expect(screen.getByText(/confirmed that this cloud session ended/)).toBeTruthy();
    expect(screen.getByText(/No credit left/)).toBeTruthy();
    expect(screen.getAllByRole("link", { name: /Devin Cloud/i })).toHaveLength(2);
  });
});

describe("thread work log", () => {
  it("folds a finished turn's work behind one line and opens it to one counted line per stretch", () => {
    show(turn([thought("r1", "**Checking the build**"), tool("c1", "npm run build"), tool("c2", "npm test"), { kind: "text", id: "n1", text: "All green." }]));
    // A finished turn folds its work behind one "Worked for" line; the answer stays.
    expect(screen.getByText("All green.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Ran 2 commands/ })).toBeNull();
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    // The thought reads as one sentence; its calls are ONE closed line that counts what ran.
    expect(screen.getByTestId("thread-thought-sentence").textContent).toBe("Checking the build");
    const header = screen.getByRole("button", { name: /^Ran 2 commands/ });
    expect(screen.queryByText("npm test")).toBeNull();
    fireEvent.click(header);
    expect(screen.getByText("npm run build")).toBeTruthy();
    expect(screen.getByText("npm test")).toBeTruthy();
    expect(screen.getByText("All green.")).toBeTruthy();
  });

  it("keeps the running stretch closed and opens it to a list of every step", () => {
    show(turn([tool("c1", "npm run build"), tool("c2", "npm test", { output: null, durationMs: null })], "running"));
    // Never open by itself.
    const line = screen.getByRole("button", { name: /steps so far/ });
    expect(line.getAttribute("aria-expanded")).toBe("false");
    expect(line.textContent).toContain("Ran 2 commands");
    expect(screen.queryByTestId("thread-steps")).toBeNull();
    expect(screen.queryByText("npm run build")).toBeNull();
    fireEvent.click(line);
    // One row per step, no box: its mark, "Ran", then the line itself.
    const list = screen.getByTestId("thread-steps");
    expect(list.children).toHaveLength(2);
    expect(list.className).not.toContain("border");
    expect(list.querySelectorAll("svg").length).toBeGreaterThanOrEqual(2);
    expect(list.textContent).toContain("Ran npm run build");
    expect(screen.getByText("npm run build")).toBeTruthy();
    expect(screen.getByText("npm test")).toBeTruthy();
    expect(screen.getByTestId("thread-working").textContent).toMatch(/^Working for /);
  });

  it.each(["running", "done"] as const)("shows no bar that counts commands, only the work line (%s)", (status) => {
    show(turn([
      tool("c1", "npm run build"),
      tool("c2", "npm test", { output: "1 failed", isError: true }),
      tool("c3", "npm run lint", status === "running" ? { output: null, durationMs: null } : {}),
      ...(status === "done" ? [{ kind: "text", id: "n1", text: "All green." } as TurnBlock] : []),
    ], status));
    expect(document.body.textContent).not.toMatch(/\d+ (shells?|Failed|Finished)/);
    if (status === "done") {
      expect(screen.getByText("All green.")).toBeTruthy();
      fireEvent.click(screen.getByTestId("thread-worked-for"));
    } else {
      expect(screen.getByTestId("thread-working")).toBeTruthy();
    }
    // Every command stays in the work log.
    fireEvent.click(screen.getByRole("button", { name: /Ran 3 commands/ }));
    for (const command of ["npm run build", "npm test", "npm run lint"]) expect(screen.getByText(command)).toBeTruthy();
  });

  it("reads every thought as one short sentence between the lines, a repeat once", () => {
    show(turn([
      thought("r1", "Checking the workflow."),
      tool("c1", "gh run list"),
      thought("r2", "The gate never ran."),
      thought("r2b", "The gate never ran."),
      { kind: "text", id: "n1", text: "The failure hits several pull requests." },
      tool("c2", "gh pr list"),
      thought("r3", "Nobody is on it.\n\nI will look at main.", true),
    ], "running"));
    // Each thought is one white sentence, a repeated one told once.
    const sentences = screen.getAllByTestId("thread-thought-sentence").map((row) => row.textContent);
    expect(sentences).toEqual(["Checking the workflow.", "The gate never ran.", "Nobody is on it."]);
    // The work between them stays closed lines.
    expect(screen.getAllByRole("button", { name: /gh run list/ })[0].getAttribute("aria-expanded")).toBe("false");
    // A longer thought opens to its whole text.
    expect(screen.queryByText("I will look at main.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Nobody is on it." }));
    expect(screen.getByText("I will look at main.")).toBeTruthy();
  });

  it("opens a thought of its own to its whole text with one click", () => {
    show(turn([
      { kind: "text", id: "pre", text: "Looking into it." },
      thought("r1", "Reading the config. It has three sections.\n\nNow the router."),
      { kind: "text", id: "a", text: "Done." },
      tool("c9", "ls"),
    ], "running"));
    const line = screen.getByRole("button", { name: "Reading the config." });
    expect(screen.queryByText("Now the router.")).toBeNull();
    fireEvent.click(line);
    expect(screen.getByText("Now the router.")).toBeTruthy();
  });

  it("shows the finding and the test target in a live thread", () => {
    show(turn([
      thought("r", "**Checking gate results**\n\nThe storage test failed in the full suite."),
      tool("cmd", '"C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -Command "Set-Location project\npython -m pytest -q tests/unit/folio"', { name: "RunCommand" }),
    ], "running"));
    expect(screen.getByRole("button", { name: "The storage test failed in the full suite." })).toBeTruthy();
    expect(screen.getByText("Ran tests in tests/unit/folio")).toBeTruthy();
  });

  it("keeps descriptive step titles visible in a group of calls", () => {
    show(turn([
      tool("shell", "Get-Content -LiteralPath criteria.txt"),
      tool("js", "", { name: "js", input: { code: "read()", title: "Read acceptance criteria" } }),
    ], "running"));
    expect(screen.getByRole("button", { name: /Read criteria.txt.*Read acceptance criteria/ })).toBeTruthy();
  });

  it("names a command by the agent's own words for it", () => {
    const said = (id: string, command: string, description: string) => tool(id, command, { input: { command, description } });
    show(turn([
      said("c1", "grep -n ']\(\./' README.md", "Show the lines with relative links"),
      { kind: "text", id: "n1", text: "Seven links are relative." },
      said("c2", "sed -i 's/a/b/' README.md", "Make links absolute"),
      tool("c3", "git push"),
    ], "running"));
    // A lone command's line is its purpose; the command is behind its row.
    const lone = screen.getByRole("button", { name: /^Show the lines with relative links/ });
    expect(screen.queryByText(/grep -n/)).toBeNull();
    fireEvent.click(lone);
    expect(screen.getByTestId("thread-steps").textContent).toContain("grep -n");
    // Opened, every step reads as what it ran; the agent's words for it are its hover title.
    fireEvent.click(screen.getByRole("button", { name: /steps so far/ }));
    const list = screen.getAllByTestId("thread-steps")[1];
    expect(list.textContent).toContain("Ran sed -i");
    expect(list.querySelector("[title='Make links absolute']")).toBeTruthy();
    expect(list.textContent).toContain("git push");
  });

  it("keeps the answer in view when a thought lands after it", () => {
    show(turn([
      tool("c1", "gh pr view 1191"),
      { kind: "text", id: "pre", text: "Fetching the description." },
      { kind: "text", id: "a", text: "The pull request adds two pets." },
      thought("r1", "Summarizing the pull request.\n\nIt adds two pets."),
    ]));
    expect(screen.getByText("Fetching the description.")).toBeTruthy();
    expect(screen.getByText("The pull request adds two pets.")).toBeTruthy();
    expect(screen.queryByTestId("thread-thought-sentence")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    expect(screen.getByTestId("thread-thought-sentence").textContent).toBe("Summarizing the pull request.");
  });

  it("folds a preamble that an earlier step separates from the answer", () => {
    show(turn([
      { kind: "text", id: "pre", text: "Fetching the description." },
      tool("c1", "gh pr view 1191"),
      { kind: "text", id: "a", text: "The pull request adds two pets." },
      thought("r1", "Done thinking."),
    ]));
    expect(screen.getByText("The pull request adds two pets.")).toBeTruthy();
    expect(screen.queryByText("Fetching the description.")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    expect(screen.getByText("Fetching the description.")).toBeTruthy();
  });

  it("keeps the answer in view when the agent, woken again, only adds a line", () => {
    // A background task it waited on finished after the answer: the agent
    // thought briefly and wrote one sentence. That sentence is no answer of its own.
    show(turn([
      { kind: "text", id: "pre", text: "Waiting for the merge." },
      tool("c1", "python scripts/agent_done_gate.py --wait"),
      { kind: "text", id: "a", text: "PR #1652 is merged and live in your app." },
      thought("r1", "Nothing needs doing here."),
      { kind: "text", id: "b", text: "That message was only my old watch. Nothing changed." },
      thought("r2", "Still nothing."),
      { kind: "text", id: "c", text: "The last watch ended too." },
    ]));
    expect(screen.getByText("PR #1652 is merged and live in your app.")).toBeTruthy();
    expect(screen.getByText("That message was only my old watch. Nothing changed.")).toBeTruthy();
    expect(screen.getByText("The last watch ended too.")).toBeTruthy();
    // Words before a step stay with the work, and so do the thoughts in between.
    expect(screen.queryByText("Waiting for the merge.")).toBeNull();
    expect(screen.queryByTestId("thread-thought-sentence")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    expect(screen.getByText("Waiting for the merge.")).toBeTruthy();
    expect(screen.getAllByTestId("thread-thought-sentence").map((node) => node.textContent)).toEqual(["Nothing needs doing here.", "Still nothing."]);
  });

  it("folds earlier words when the woken agent worked before its last answer", () => {
    show(turn([
      { kind: "text", id: "a", text: "The PR waits in the merge queue." },
      thought("r1", "The queue moved."),
      tool("c1", "gh pr view 1652"),
      { kind: "text", id: "b", text: "PR #1652 is merged." },
    ]));
    expect(screen.getByText("PR #1652 is merged.")).toBeTruthy();
    expect(screen.queryByText("The PR waits in the merge queue.")).toBeNull();
  });

  it("keeps the answer in view when post-answer cleanup kills leftover tasks and sub-agents", () => {
    show(turn([
      { kind: "text", id: "pre", text: "Running CI gates now." },
      tool("c1", "python scripts/agent_land.py"),
      tool("c2", "", { name: "update_steps", input: { steps: [{ title: "Land PR", status: "done" }] } }),
      { kind: "text", id: "main", text: "Done! PR #2145 is open with all 31 gates green." },
      tool("c3", "", { name: "manage_task", input: { Action: "kill", TaskId: "t1" } }),
      tool("c4", "", { name: "manage_subagents", input: { Action: "kill_all" } }),
      { kind: "text", id: "cleanup", text: "Leftover background tasks were cleaned up." },
    ]));
    expect(screen.getByText("Done! PR #2145 is open with all 31 gates green.")).toBeTruthy();
    expect(screen.getByText("Leftover background tasks were cleaned up.")).toBeTruthy();
    expect(screen.queryByText("Running CI gates now.")).toBeNull();
  });

  it("keeps a substantial answer when a brief addendum follows a small read-only check", () => {
    const detailed = "Detailed root-cause analysis and summary of all five findings across the codebase. ".repeat(8).trim();
    show(turn([
      tool("c1", "git status"),
      { kind: "text", id: "main", text: detailed },
      tool("c2", "", { name: "mcp__dodaios__job_status", input: { job: "scan" } }),
      { kind: "text", id: "note", text: "Addendum: PR #1765 is already merged." },
    ]));
    expect(screen.getByText(detailed)).toBeTruthy();
    expect(screen.getByText("Addendum: PR #1765 is already merged.")).toBeTruthy();
  });

  it("still folds an earlier long analysis when file edits happen before the final summary", () => {
    const plan = "Long intermediate analysis of the files we are about to refactor in detail. ".repeat(8).trim();
    show(turn([
      { kind: "text", id: "plan", text: plan },
      tool("e1", "", { name: "Edit", input: { file_path: "src/app.ts", old_string: "a", new_string: "b\nc" } }),
      { kind: "text", id: "done", text: "Done, src/app.ts is updated." },
    ]));
    expect(screen.getByText("Done, src/app.ts is updated.")).toBeTruthy();
    expect(screen.queryByText(plan)).toBeNull();
  });

  it("shows wordless live thinking as one Thinking step", () => {
    show(turn([thought("r1", "", true)], "running"));
    expect(screen.getByText("Thinking")).toBeTruthy();
  });
});

describe("changed files card", () => {
  const edit = (id: string, path: string): ToolBlock =>
    tool(id, "", { name: "Edit", input: { file_path: path, old_string: "a", new_string: "b\nc" } });

  it("lists three files with the explorer's icons and folds the rest behind Show all", () => {
    const paths = ["src/a.ts", "src/b.ts", "docs/c.md", "lib/d.py", "e.json"];
    show(turn(paths.map((path, i) => edit(`e${i}`, path))));
    const card = screen.getByTestId("thread-changed-files");
    expect(card.textContent).toContain("Edited 5 files+10−5View changes");
    expect(screen.getByText("a.ts")).toBeTruthy();
    // Names stand alone: no folder for a name no other changed file shares.
    expect(screen.queryByText("src")).toBeNull();
    expect([...card.querySelectorAll("[data-file-icon]")].map((icon) => icon.getAttribute("data-file-icon")).length).toBe(3);
    expect(screen.queryByText("d.py")).toBeNull();
    const all = screen.getByTestId("thread-changed-files-all");
    expect(all.textContent).toBe("Show all");
    fireEvent.click(all);
    expect(screen.getByText("d.py")).toBeTruthy();
    expect(all.textContent).toContain("Show less");
    fireEvent.click(all);
    expect(screen.queryByText("e.json")).toBeNull();
  });

  const finished = (payload: Record<string, unknown>, blocks: ToolBlock[] = [tool("c1", "", { name: "RunCommand", input: { command: "python fix.py" } })]) => {
    const item = turn(blocks);
    return reduceEvents({ ...EMPTY_TIMELINE, items: [item] }, [{ seq: 99, ts_ms: 99, kind: "turn_files", payload: { turn_id: item.id, undone: [], partial: false, ...payload } }]).items[0] as typeof item;
  };
  const kept = (path: string, added: number, removed: number, folder = "C:/Repo") => ({ path, folder, added, removed, status: "modified", base: "a", after: "b" });

  it("lists what Git found when the agent wrote its files with commands", () => {
    show(finished({ files: [kept("src/remote.py", 2, 2), kept("tests/test_sync.py", 33, 0)], partial: true }));
    const card = screen.getByTestId("thread-changed-files");
    expect(card.textContent).toContain("Edited 2 files+35−2");
    expect(card.textContent).toContain("Some changes may not be listed.");
    expect(screen.getAllByTestId("thread-change-bar").map((bar) => bar.getAttribute("aria-label"))).toEqual(["+2 −2", "+33 −0"]);
    expect(screen.queryByTestId("thread-changed-files-all")).toBeNull();
  });

  it("counts a file its calls and Git both name once, and drops one whose change is gone", () => {
    show(finished(
      { files: [kept("src/a.ts", 1, 1)], undone: ["C:\\Repo\\src\\scratch.ts"] },
      [edit("e1", "src/a.ts"), edit("e2", "c:\\repo\\src\\a.ts"), edit("e3", "src/scratch.ts"), edit("e4", "D:/other/note.md")],
    ));
    expect(screen.getByTestId("thread-changed-files").textContent).toContain("Edited 2 files");
    expect(screen.getByText("a.ts")).toBeTruthy();
    expect(screen.getByText("note.md")).toBeTruthy();
    expect(screen.queryByText("scratch.ts")).toBeNull();
  });

  it("shows a file an older turn's call only named", () => {
    show(turn([tool("e1", "", { name: "Edit", input: { changes: [{ path: "C:/Repo/src/host.py", kind: "update" }] } })]));
    expect(screen.getByTestId("thread-changed-files").textContent).toContain("Edited 1 file");
    expect(screen.getByText("host.py")).toBeTruthy();
    expect(screen.queryByTestId("thread-change-bar")).toBeNull();
  });

  it("reads a row's lines from the turn's own record", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ path: "src/a.ts", status: "modified", added: 1, removed: 0, hunks: [{ header: "@@ -1 +1 @@", lines: [{ kind: "add", text: "from git", old_no: null, new_no: 1 }] }] }) });
    vi.stubGlobal("fetch", fetchMock);
    const item = finished({ files: [kept("src/a.ts", 1, 0)] });
    render(<ThreadTimeline items={[item]} sessionId="s1" bottomInset={0} folder="C:/Repo" />);
    fireEvent.click(screen.getByText("a.ts"));
    expect(await screen.findByText("from git")).toBeTruthy();
    expect(fetchMock.mock.calls.map(([url]) => url)).toContain(`/api/agent-chat/sessions/s1/turns/${item.id}/file-diff?folder=C%3A%2FRepo&path=src%2Fa.ts`);
    vi.unstubAllGlobals();
  });

  it("offers Undo only for a turn that worked in the thread's own checkout", () => {
    const checkpoint = { ref: "r", commit: "c", filesChanged: 1, paired: true };
    const own = { ...finished({ files: [kept("a.ts", 1, 0)] }), checkpoint };
    const view = render(<ThreadTimeline items={[own]} sessionId="s1" bottomInset={0} folder="C:/Repo" />);
    expect(screen.getByTestId("thread-changed-files-undo").textContent).toBe("Undo");
    view.rerender(<ThreadTimeline items={[{ ...finished({ files: [kept("a.ts", 1, 0, "C:/wt")] }), checkpoint }]} sessionId="s1" bottomInset={0} folder="C:/Repo" />);
    expect(screen.queryByTestId("thread-changed-files-undo")).toBeNull();
  });

  it("names the folder only when two changed files share a name", () => {
    show(turn([edit("e1", "src/index.ts"), edit("e2", "lib/index.ts"), edit("e3", "README.md")]));
    expect(screen.getByText("src")).toBeTruthy();
    expect(screen.getByText("lib")).toBeTruthy();
    expect(screen.getByText("README.md")).toBeTruthy();
  });

  it("opens every diff at once from Show all", () => {
    show(turn(["a.ts", "b.ts", "c.ts", "d.ts"].map((path, i) => edit(`e${i}`, path))));
    fireEvent.click(screen.getByRole("button", { name: /Show all/ }));
    expect(screen.getByText("d.ts")).toBeTruthy();
    expect(screen.getAllByRole("button", { expanded: true }).length).toBeGreaterThanOrEqual(5);
  });
});

describe("a file beside the thread", () => {
  const write = (id: string, path: string): ToolBlock =>
    tool(id, "", { name: "Write", input: { file_path: path, content: "print(1)\nprint(2)" } });

  beforeEach(() => {
    clearChatFileStatsCache();
    useSideFileStore.setState({ file: null, nonce: 0 });
    useIdeSidePanelStore.setState({ open: false, tabs: [], layout: null, focusedPane: null });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    clearChatFileStatsCache();
  });

  it("opens a changed file in the side panel's File tab", () => {
    render(<ThreadTimeline items={[turn([write("w1", "src/app.py")])]} sessionId="s1" bottomInset={0} folder="C:/Repo" />);
    fireEvent.click(screen.getByTestId("thread-changed-file-open"));
    const file = useSideFileStore.getState().file;
    expect(file?.path).toBe("src/app.py");
    expect(file?.folder).toBe("C:/Repo");
    expect(file?.diff?.[0].added).toBe(2);
    expect(useIdeSidePanelStore.getState().open).toBe(true);
    expect(useIdeSidePanelStore.getState().active).toBe("file");
  });

  it("opens the file a step names without opening the step", () => {
    render(<ThreadTimeline items={[turn([write("w1", "C:/demo/scratch/patch.py"), { kind: "text", id: "n1", text: "Done." }])]} sessionId="s1" bottomInset={0} />);
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    // The work line first; the changed-files card under the answer names the file too.
    fireEvent.click(screen.getAllByRole("button", { name: /patch\.py/, expanded: false })[0]);
    const target = screen.getByTestId("thread-file-target");
    const step = target.closest("button");
    fireEvent.click(target);
    expect(useSideFileStore.getState().file?.path).toBe("C:/demo/scratch/patch.py");
    expect(step?.getAttribute("aria-expanded")).toBe("false");
    // The opened step's path is a button too, for the keyboard.
    fireEvent.click(step!);
    fireEvent.click(screen.getByTestId("thread-diff-open"));
    expect(useSideFileStore.getState().nonce).toBe(2);
  });

  it("opens a highlighted file reference in an answer with the turn's matched diff", async () => {
    const edited: ToolBlock = tool("e1", "", {
      name: "Edit",
      input: {
        file_path: "C:/wt/fix/dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx",
        old_string: "const a = 1;",
        new_string: "const a = 2;",
      },
    });
    render(
      <ThreadTimeline
        items={[turn([edited, { kind: "text", id: "n1", text: "Updated `ThreadTimeline.tsx` (Commit `1517ad4449`)." }])]}
        sessionId="s1"
        bottomInset={0}
        folder="C:/Repo"
      />,
    );
    fireEvent.click(screen.getByTestId("chat-path-link"));
    await waitFor(() => expect(useSideFileStore.getState().file?.path).toBe("ThreadTimeline.tsx"));
    const file = useSideFileStore.getState().file;
    expect(file?.fromChat).toBe(true);
    expect(file?.diff?.[0]).toMatchObject({ added: 1, removed: 1 });
    expect(file?.commits).toEqual(["1517ad4449"]);
    expect(useIdeSidePanelStore.getState().active).toBe("file");
  });

  it("passes commit and turn-start context for a path-only runner edit (Antigravity/Codex)", async () => {
    const agyEdit: ToolBlock = tool("e1", "", {
      name: "edit_file",
      input: { TargetFile: "C:/wt/fix/dodaios/agent_runtimes/acp.py" },
      startedMs: 1_700_000_200_000,
    });
    render(
      <ThreadTimeline
        items={[turn([agyEdit, { kind: "text", id: "n1", text: "Landed Commit `1517ad4449` in `acp.py`." }])]}
        sessionId="s1"
        bottomInset={0}
        folder="C:/Repo"
      />,
    );
    fireEvent.click(screen.getByTestId("chat-path-link"));
    await waitFor(() => expect(useSideFileStore.getState().file?.path).toBe("acp.py"));
    const file = useSideFileStore.getState().file;
    expect(file?.diff).toBeNull();
    expect(file?.commits).toEqual(["1517ad4449"]);
    expect(file?.sinceMs).toBeGreaterThan(0);
  });

  it("shows green +N and red −M counts beside changed file links from inline edits without fetching", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const edited: ToolBlock = tool("e1", "", {
      name: "Edit",
      input: {
        file_path: "C:/wt/fix/dodaios/ui/web/frontend/src/components/agentic/threads/ThreadTimeline.tsx",
        old_string: "const a = 1;",
        new_string: "const a = 2;\nconst b = 3;",
      },
    });
    render(
      <ThreadTimeline
        items={[turn([edited, { kind: "text", id: "n1", text: "Updated `ThreadTimeline.tsx`." }])]}
        sessionId="s1"
        bottomInset={0}
        folder="C:/Repo"
      />,
    );
    const link = screen.getByTestId("chat-path-link");
    const stat = link.querySelector("[data-testid=chat-path-stat]");
    expect(stat?.querySelector(".text-success")?.textContent).toBe("+2");
    expect(stat?.querySelector(".text-destructive")?.textContent).toBe("−1");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("fetches git file stats once for path-only edits and landed commits, hiding stats on unchanged files", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        available: true,
        files: [{ path: "dodaios/agent_runtimes/acp.py", added: 9, removed: 2 }],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const agyEdit: ToolBlock = tool("e1", "", {
      name: "edit_file",
      input: { TargetFile: "C:/wt/fix/dodaios/agent_runtimes/acp.py" },
      startedMs: 1_700_000_200_000,
    });
    render(
      <ThreadTimeline
        items={[
          turn([
            agyEdit,
            { kind: "text", id: "n1", text: "Landed Commit `1517ad4449` in `acp.py` (checked `README.md`)." },
          ]),
        ]}
        sessionId="s1"
        bottomInset={0}
        folder="C:/Repo"
      />,
    );

    const [changedLink, unchangedLink] = screen.getAllByTestId("chat-path-link");
    await waitFor(() => {
      const stat = changedLink.querySelector("[data-testid=chat-path-stat]");
      expect(stat?.querySelector(".text-success")?.textContent).toBe("+9");
      expect(stat?.querySelector(".text-destructive")?.textContent).toBe("−2");
    });
    expect(unchangedLink.querySelector("[data-testid=chat-path-stat]")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const url = String(fetchMock.mock.calls[0][0]);
    expect(url).toContain("/api/agentic-ide/git/file-stats?");
    expect(url).toContain("commits=1517ad4449");
    expect(url).toContain("since_ms=");
  });

  it("refreshes cached git file stats when a live turn finishes", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ available: true, files: [{ path: "src/app.py", added: 1, removed: 0 }] }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ available: true, files: [{ path: "src/app.py", added: 5, removed: 2 }] }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const first = { ...turn([{ kind: "text", id: "a1", text: "Checked `src/app.py`." }]), id: "t1" };
    const secondRunning = { ...turn([{ kind: "text", id: "a2", text: "Updating `src/app.py`..." }], "running"), id: "t2" };
    const { rerender } = render(<ThreadTimeline items={[first, secondRunning]} sessionId="s1" bottomInset={0} folder="C:/Repo" />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    const secondDone = { ...turn([{ kind: "text", id: "a2", text: "Updated `src/app.py`." }], "done"), id: "t2" };
    rerender(<ThreadTimeline items={[first, secondDone]} sessionId="s1" bottomInset={0} folder="C:/Repo" />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const links = screen.getAllByTestId("chat-path-link");
    await waitFor(() => {
      const stat = links[1].querySelector("[data-testid=chat-path-stat]");
      expect(stat?.querySelector(".text-success")?.textContent).toBe("+5");
      expect(stat?.querySelector(".text-destructive")?.textContent).toBe("−2");
    });
  });

  it("aligns inline chip counts and side-panel clicks on git diff for landed commits and multi-edit files", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        available: true,
        files: [{ path: "tests/test_git_changes.py", added: 88, removed: 0 }],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const edit1: ToolBlock = tool("e1", "", {
      name: "edit_file",
      input: { Path: "C:/wt/feat/tests/test_git_changes.py", Target: "pass", Replacement: "line1\nline2" },
    });
    const edit2: ToolBlock = tool("e2", "", {
      name: "edit_file",
      input: { Path: "C:/wt/feat/tests/test_git_changes.py", Target: "line2", Replacement: "line2a\nline2b" },
    });
    const workTurn = { ...turn([edit1, edit2, { kind: "text", id: "w", text: "Edited `test_git_changes.py`." }]), id: "t1" };
    const summaryTurn = {
      ...turn([{ kind: "text", id: "s", text: "Landed Commit `ea65985b70` with `test_git_changes.py`." }]),
      id: "t2",
    };
    render(<ThreadTimeline items={[workTurn, summaryTurn]} sessionId="s1" bottomInset={0} folder="C:/Repo" />);

    const links = screen.getAllByTestId("chat-path-link");
    await waitFor(() => {
      for (const link of links) {
        const stat = link.querySelector("[data-testid=chat-path-stat]");
        expect(stat?.querySelector(".text-success")?.textContent).toBe("+88");
        expect(stat?.querySelector(".text-destructive")).toBeNull();
      }
    });

    fireEvent.click(links[1]);
    await waitFor(() => expect(useSideFileStore.getState().file?.path).toBe("test_git_changes.py"));
    const side = useSideFileStore.getState().file;
    expect(side?.preferGitDiff).toBe(true);
    expect(side?.commits).toEqual(["ea65985b70"]);
    expect(side?.diff?.length).toBe(2);
  });
});

describe("line indicators", () => {
  const media = (id: string, url: string): TurnBlock => ({ kind: "text", id: `media-${id}`, text: `![image](<${url}>)` });

  it("reads picture addresses and leaves badges and logos out", () => {
    expect(pictureUrls(["![image](</api/media/a.png>)", "![image](/api/media/b.jpg)"])).toEqual(["/api/media/a.png", "/api/media/b.jpg"]);
    expect(pictureUrls(["![image](<https://github.com/o/r/actions/workflows/ci.yml/badge.svg>)", "![logo](/brand/logo.svg)"])).toEqual([]);
  });

  it("draws only pictures the app holds on a line, never a remote address", () => {
    expect(pictureUrls(["![image](</api/media/a.png>)", "![image](https://x.test/b.jpg)", "![image](<//x.test/c.png>)"])).toEqual(["/api/media/a.png"]);
    const remote = "https://x.test/2.png?d=c2VjcmV0";
    show(turn([
      tool("c1", "shot 1"), media("m1", "/api/media/1.png"),
      tool("c2", "shot 2"), media("m2", remote),
      tool("c3", "shot 3"), media("m3", "https://x.test/3.png"),
      { kind: "text", id: "n1", text: "Looks right." },
    ], "running"));
    // The newest picture the app holds stands under the line; the remote ones are not drawn at all.
    expect(screen.getByTestId("thread-line-picture").querySelector("img")?.getAttribute("src")).toBe("/api/media/1.png");
    expect(screen.queryByTestId("thread-line-pictures")).toBeNull();
    expect(Array.from(document.querySelectorAll("img")).map((image) => image.getAttribute("src"))).toEqual(["/api/media/1.png"]);
    // Opened, the call that brought a remote address back lists it as a link.
    fireEvent.click(screen.getByRole("button", { name: /steps so far/ }));
    expect(screen.getByTestId("thread-steps").querySelector(`a[href="${remote}"]`)).toBeNull();
    for (const step of Array.from(screen.getByTestId("thread-steps").querySelectorAll<HTMLElement>("button[aria-expanded='false']"))) fireEvent.click(step);
    expect(document.querySelector(`a[href="${remote}"]`)).not.toBeNull();
    expect(document.querySelector('img[src^="https://"]')).toBeNull();
  });

  it("shows the newest picture large under the line and the others small at its end", () => {
    const blocks: TurnBlock[] = [];
    for (let i = 1; i <= 5; i++) blocks.push(tool(`c${i}`, `shot ${i}`), media(`m${i}`, `/api/media/${i}.png`));
    show(turn([...blocks, { kind: "text", id: "n1", text: "Looks right." }], "running"));
    expect(screen.getByTestId("thread-line-picture").querySelector("img")?.getAttribute("src")).toBe("/api/media/5.png");
    const pictures = screen.getByTestId("thread-line-pictures");
    expect(pictures.querySelectorAll("img")).toHaveLength(3);
    expect(pictures.textContent).toBe("+1");
    expect(pictures.querySelectorAll("img")[2].getAttribute("src")).toBe("/api/media/4.png");
  });

  it("sets a line's failures apart and says how long it took", () => {
    show(turn([
      tool("c1", "npm test", { startedMs: 1_000, durationMs: 2_000 }),
      tool("c2", "npm run lint", { isError: true, output: "Exit code 1", startedMs: 4_000, durationMs: 8_000 }),
      { kind: "text", id: "n1", text: "Lint fails." },
    ]));
    fireEvent.click(screen.getByTestId("thread-worked-for"));
    const line = screen.getByRole("button", { name: /^Ran 2 commands/ });
    expect(line.querySelector("[class*='text-destructive/80']")?.textContent).toBe("1 failed");
    expect(line.textContent).toContain("· 11s");
  });
});

describe("working line", () => {
  it("shows the pet getting ready before anything arrived, then only its clock", () => {
    const { rerender } = render(<ThreadTimeline items={[turn([], "running")]} sessionId="s1" bottomInset={0} />);
    const line = screen.getByTestId("thread-working");
    expect(line.querySelector("[data-testid=pet-mark]")).toBeTruthy();
    expect(line.textContent).toContain("Getting ready");
    expect(line.textContent).toMatch(/^Working for /);
    rerender(<ThreadTimeline items={[turn([tool("c1", "ls", { output: null, durationMs: null })], "running")]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByTestId("thread-working").textContent).not.toContain("Getting ready");
  });

  it("sizes working, setup, and background-wait pets at or above 32px so motion clips play", () => {
    const motionPet: PetsState = {
      active: "u07be40981c60aef2",
      pets: [{
        id: "u07be40981c60aef2",
        name: "Custom",
        description: "Motion pet.",
        kind: "motion",
        frame_size: 0,
        builtin: false,
        animations: {},
        sheet_url: "",
        motion: {
          poster_url: "/api/pets/u07be40981c60aef2/media/poster.png",
          frame: "circle",
          min_motion_px: 32,
          focal: [0.5, 0.35],
          zoom: 1,
          states: {
            idle: {
              clip: "idle.mp4",
              url: "/api/pets/u07be40981c60aef2/media/idle.mp4",
              loop: true,
              max_ms: null,
              from: "idle",
              focal: [0.5, 0.35],
              zoom: 1,
            },
            working: {
              clip: "work.mp4",
              url: "/api/pets/u07be40981c60aef2/media/work.mp4",
              loop: true,
              max_ms: null,
              from: "working",
              focal: [0.5, 0.35],
              zoom: 1,
            },
          },
        },
      }],
    };
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(petKeys.all, motionPet);
    const wrap = (item: TurnItem) => (
      <QueryClientProvider client={client}>
        <ThreadTimeline items={[item]} sessionId="s1" bottomInset={0} />
      </QueryClientProvider>
    );

    const { rerender } = render(wrap(turn([], "running")));
    const workingPet = screen.getByTestId("thread-working").querySelector("[data-testid=pet-motion]") as HTMLElement;
    expect(workingPet.style.width).toBe("40px");
    expect(workingPet.style.height).toBe("40px");
    expect(workingPet.dataset.plan).toBe("clip");

    const setupTurn: TurnItem = {
      ...turn([], "running"),
      setup: [{ step: "connecting", where: "My VPS", host: "vps", cli: "claude", atMs: Date.now() }],
    };
    rerender(wrap(setupTurn));
    const setupPet = screen.getByTestId("thread-setting-up").querySelector("[data-testid=pet-motion]") as HTMLElement;
    expect(setupPet.style.width).toBe("32px");
    expect(setupPet.dataset.plan).toBe("clip");

    const waitTurn: TurnItem = {
      ...turn([{ kind: "text", id: "m1", text: "Waiting on build." }], "running"),
      waitingOn: ["build"],
    };
    rerender(wrap(waitTurn));
    const waitPet = screen.getByTestId("thread-waiting-background").querySelector("[data-testid=pet-motion]") as HTMLElement;
    expect(waitPet.style.width).toBe("32px");
    expect(waitPet.dataset.plan).toBe("clip");
  });
});

describe("scroll column", () => {
  it("keeps the hidden working status inside its own scroll box", () => {
    render(<ThreadTimeline items={[turn([], "running")]} sessionId="s1" bottomInset={0} />);
    const box = screen.getByTestId("thread-timeline");
    // The status line's screen-reader copy is positioned absolutely; an
    // unpositioned scroll box lets it stretch the page below the thread.
    expect(box.className.split(" ")).toContain("relative");
    expect(box.querySelector(".sr-only")).toBeTruthy();
  });
});

describe("runtime titles", () => {
  it("names a line by the runtime's own title for its calls, failures still counted", () => {
    const item = turn([
      tool("c1", "npm test"),
      tool("c2", "npm run lint", { isError: true, output: "Exit code 1" }),
      { kind: "text", id: "n1", text: "Lint fails." },
    ], "running");
    show({ ...item, toolTitles: { c2: "Ran the tests and the linter" } });
    const line = screen.getByRole("button", { name: /^Ran the tests and the linter/ });
    expect(line.textContent).toContain("1 failed");
    expect(screen.queryByText(/^Ran 2 commands/)).toBeNull();
  });
});

describe("working line tokens", () => {
  it("shows the new input and the output so far, cache reads only in the hint", () => {
    const item = { ...turn([tool("c1", "ls", { output: null, durationMs: null })], "running"), liveUsage: {
      input_tokens: 1_200, cache_creation_input_tokens: 3_000, cache_read_input_tokens: 250_000, output_tokens: 4_800,
    } };
    show(item);
    const tokens = screen.getByTestId("thread-working-tokens");
    expect(tokens.textContent).toBe("· ↑ 4.2k · ↓ 4.8k");
    expect(tokens.getAttribute("title")).toContain("250k");
  });
});


describe("switching threads", () => {
  const user = (id: string, text: string) => ({ type: "user" as const, id, text, attachments: [], tsMs: 1 });

  it("paints a newly opened thread's newest messages first and the older ones right after", async () => {
    const first = [user("a1", "first thread")];
    const second = Array.from({ length: 20 }, (_, index) => user(`b${index}`, `message ${index}`));
    const { rerender } = render(<ThreadTimeline items={first} sessionId="a" bottomInset={0} />);
    rerender(<ThreadTimeline items={second} sessionId="b" bottomInset={0} />);
    // The newest show at once; the oldest wait a frame.
    expect(screen.getByText("message 19")).toBeTruthy();
    expect(screen.queryByText("message 0")).toBeNull();
    expect(await screen.findByText("message 0")).toBeTruthy();
    expect(screen.getByText("message 19")).toBeTruthy();
  });

  it("paints a thread opened from a new thread's page the same way", async () => {
    render(<ThreadTimeline items={Array.from({ length: 20 }, (_, index) => user(`c${index}`, `line ${index}`))} sessionId="c" bottomInset={0} />);
    expect(screen.getByText("line 19")).toBeTruthy();
    expect(screen.queryByText("line 0")).toBeNull();
    expect(await screen.findByText("line 0")).toBeTruthy();
  });

  it("paints a thread whose messages arrive after it opened the same way", async () => {
    const { rerender } = render(<ThreadTimeline items={[user("a1", "first thread")]} sessionId="a" bottomInset={0} />);
    rerender(<ThreadTimeline items={[]} sessionId="b" bottomInset={0} />);
    const loaded = Array.from({ length: 20 }, (_, index) => user(`b${index}`, `message ${index}`));
    rerender(<ThreadTimeline items={loaded} sessionId="b" bottomInset={0} />);
    expect(screen.getByText("message 19")).toBeTruthy();
    expect(screen.queryByText("message 0")).toBeNull();
    expect(await screen.findByText("message 0")).toBeTruthy();
  });

  it("caps very long threads (>80 items) after opening and expands older turns on demand", async () => {
    const huge = Array.from({ length: 100 }, (_, index) => user(`h${index}`, `huge-msg-${index}`));
    render(<ThreadTimeline items={huge} sessionId="huge" bottomInset={0} />);
    expect(screen.getByText("huge-msg-99")).toBeTruthy();
    const more = await screen.findByTestId("thread-timeline-show-earlier");
    expect(more.textContent).toContain("(40)");
    expect(screen.queryByText("huge-msg-0")).toBeNull();
    fireEvent.click(more);
    expect(await screen.findByText("huge-msg-0")).toBeTruthy();
    expect(screen.queryByTestId("thread-timeline-show-earlier")).toBeNull();
  });
});

describe("model fallback line", () => {
  it("draws a thread that switched models at a limit as one quiet line, and a spent chain as an alert", () => {
    const switched: NoticeItem = {
      type: "notice", id: "n1", kind: "model_fallback", text: "Fable limit reached – continued on Opus 5.5.",
      agentName: "", agentId: "", status: "", tsMs: 1, resolved: "",
      data: { kind: "model_fallback", limit: "usage", limit_label: "Fable", to_label: "Opus 5.5", resets_at: null },
    };
    const spent: NoticeItem = {
      ...switched, id: "n2", kind: "model_fallback_exhausted", text: "Every model is at its limit.",
      data: { kind: "model_fallback_exhausted", models: [{ model: "claude-sonnet-5-5", label: "Sonnet 5.5", resets_at: null }] },
    };
    render(<ThreadTimeline items={[turn([{ kind: "text", id: "a", text: "Done." }]), switched, spent]} sessionId="s1" bottomInset={0} />);
    const [first, second] = screen.getAllByTestId("model-fallback-notice");
    expect(first.textContent).toBe("Fable limit reached – continued on Opus 5.5");
    expect(first.getAttribute("role")).toBe("note");
    expect(second.textContent).toContain("Sonnet 5.5");
    expect(second.getAttribute("role")).toBe("alert");
  });
});

describe("network resume notices", () => {
  it("ends a live turn in its wait, goes back to work, and folds the outage with the finished work", () => {
    const live = reduceEvents(EMPTY_TIMELINE, [
      { seq: 1, ts_ms: 1, kind: "turn_started", payload: { turn_id: "t1" } },
      { seq: 2, ts_ms: 2, kind: "reasoning", payload: { turn_id: "t1", text: "Checking files" } },
      { seq: 3, ts_ms: 3, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Changing it now." } },
      { seq: 4, ts_ms: 4, kind: "notice", payload: { turn_id: "t1", kind: "network_waiting" } },
    ]);
    const draw = (items: typeof live.items) => <ThreadTimeline items={items} sessionId="s1" bottomInset={0} />;
    const view = render(draw(live.items));
    const wait = screen.getByTestId("network-waiting-notice");
    expect(screen.getByText("Changing it now.").compareDocumentPosition(wait)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.queryByTestId("thread-working")).toBeNull();
    const back = reduceEvents(live, [
      { seq: 5, ts_ms: 5, kind: "notice", payload: { turn_id: "t1", kind: "network_resumed" } },
    ]);
    view.rerender(draw(back.items));
    expect(screen.getByTestId("thread-working")).toBeTruthy();
    expect(screen.queryByTestId("network-waiting-notice")).toBeNull();
    const done = reduceEvents(back, [
      { seq: 6, ts_ms: 6, kind: "turn_finished", payload: { turn_id: "t1", status: "done" } },
    ]);
    view.rerender(draw(done.items));
    expect(screen.queryByTestId("network-resumed-notice")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Worked for/ }));
    expect(screen.getByTestId("network-resumed-notice")).toBeTruthy();
  });

  it("renders waiting and resumed notices as quiet status lines", () => {
    const waiting: NoticeItem = {
      type: "notice", id: "net-1", kind: "network_waiting", text: "Connection lost — waiting for internet to return before continuing…",
      agentName: "", agentId: "", status: "", tsMs: 1, resolved: "",
      data: { kind: "network_waiting", runner: "claude-cli", attempt: 1 },
    };
    const resumed: NoticeItem = {
      ...waiting, id: "net-2", kind: "network_resumed", text: "Internet connection is back — continuing automatically.",
      data: { kind: "network_resumed", runner: "claude-cli", offline_seconds: 12 },
    };
    render(<ThreadTimeline items={[turn([{ kind: "text", id: "a", text: "Working..." }]), waiting, resumed]} sessionId="s1" bottomInset={0} />);
    const waitEl = screen.getByTestId("network-waiting-notice");
    const resumeEl = screen.getByTestId("network-resumed-notice");
    expect(waitEl.getAttribute("role")).toBe("status");
    expect(resumeEl.getAttribute("role")).toBe("status");
    expect(waitEl.textContent).toContain("waiting for network");
    expect(resumeEl.textContent).toContain("Reconnected");
  });
});

describe("a picture sent with a message", () => {
  it("opens in full on a click", () => {
    const sent = { type: "user" as const, id: "u1", text: "look at this", tsMs: 1,
      attachments: [{ name: "shot.png", kind: "image" as const, url: "/api/outputs/shot.png", describedBy: "" }] };
    render(<ThreadTimeline items={[sent]} sessionId="s1" bottomInset={0} />);
    expect(screen.queryByTestId("chat-media-viewer")).toBeNull();
    fireEvent.click(screen.getByTestId("thread-sent-picture"));
    const viewer = screen.getByTestId("chat-media-viewer");
    expect(viewer.querySelector("img")?.getAttribute("src")).toBe("/api/outputs/shot.png");
  });

  it("renders forwarded Dodaios image_refs as visual thumbnails without raw reference text", () => {
    const url1 = "/api/outputs/chat-media-111/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
    const url2 = "/api/outputs/chat-media-222/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
    const timeline = reduceEvents(EMPTY_TIMELINE, [
      {
        seq: 1,
        ts_ms: 1_700_000_000_000,
        kind: "user_message",
        payload: {
          author: { agent_id: "jarvis", name: "Dodaios" },
          typed: "Fix the header spacing shown in the screenshots",
          text: "Fix the header spacing shown in the screenshots\n\nVisual references for THIS work order (actual image files):\n- img_aaa: \".jarvis/visual-references/img_aaa.png\"",
          attachments: [
            { name: "screenshot.png", kind: "image", described_by: "none", image_ref: "img_aaa", url: url1 },
            { name: "screenshot.png", kind: "image", described_by: "none", image_ref: "img_bbb", url: url2 },
          ],
        },
      },
    ]);
    render(<ThreadTimeline items={timeline.items} sessionId="s1" bottomInset={0} />);

    // Author label and clean prompt show; raw visual-references path text is hidden.
    expect(screen.getByTestId("thread-message-author").textContent).toContain("Dodaios");
    expect(screen.getByText("Fix the header spacing shown in the screenshots")).toBeTruthy();
    expect(screen.queryByText(/Visual references for THIS work order/)).toBeNull();

    // Both forwarded images (even with the same filename) render as preview thumbnails.
    const strip = screen.getByTestId("thread-sent-files");
    const thumbs = strip.querySelectorAll("[data-testid='thread-sent-picture'] img");
    expect(thumbs).toHaveLength(2);
    expect(thumbs[0].getAttribute("src")).toBe(url1);
    expect(thumbs[1].getAttribute("src")).toBe(url2);

    // Clicking opens the lightbox with gallery navigation across both forwarded images.
    fireEvent.click(screen.getAllByTestId("thread-sent-picture")[0]);
    const viewer = screen.getByTestId("chat-media-viewer");
    expect(viewer.querySelector("img")?.getAttribute("src")).toBe(url1);
    expect(screen.getByTestId("chat-media-gallery-count").textContent).toContain("1 of 2");
  });

  it("falls back to a clean image chip when a forwarded image URL fails to load", () => {
    const sent = {
      type: "user" as const,
      id: "u-broken",
      text: "inspect this",
      tsMs: 1,
      attachments: [{ name: "broken.png", kind: "image" as const, url: "/api/outputs/broken.png", describedBy: "none" }],
    };
    render(<ThreadTimeline items={[sent]} sessionId="s1" bottomInset={0} />);
    fireEvent.error(screen.getByRole("img", { name: "broken.png" }));
    expect(screen.getByTestId("thread-sent-picture-fallback").textContent).toContain("broken.png");
  });
});

describe("runner switched divider", () => {
  it("renders an inline divider pill for a runner_switched event", () => {
    const switched: NoticeItem = {
      type: "notice",
      id: "n-switch-1",
      kind: "runner_switched",
      text: "",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 10,
      resolved: "",
      data: {
        from_runner: "codex-cli",
        to_runner: "agy-cli",
        from_model: "gpt-5-codex",
        to_model: "gemini-3-pro",
        carried_messages: 4,
      },
    };
    render(<ThreadTimeline items={[turn([{ kind: "text", id: "a", text: "Done." }]), switched]} sessionId="s1" bottomInset={0} />);
    const pill = screen.getByTestId("thread-runner-switched");
    expect(pill.getAttribute("role")).toBe("note");
    expect(pill.textContent).toBe("Switched from codex-cli · gpt-5-codex to agy-cli · gemini-3-pro");
  });

  it("says that the new agent gives more access than was picked", () => {
    const raised: NoticeItem = {
      type: "notice", id: "n-raised", kind: "access_raised", text: "backend sentence",
      agentName: "", agentId: "", status: "", tsMs: 11, resolved: "", data: {},
    };
    render(<ThreadTimeline items={[raised]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByRole("alert").textContent).toContain("no access mode like the one you picked");
  });

  it("names the mode a thread runs in when its agent does not start in its default one", () => {
    const lowered: NoticeItem = {
      type: "notice", id: "n-lowered", kind: "access_lowered", text: "backend sentence",
      agentName: "", agentId: "", status: "", tsMs: 11, resolved: "",
      data: { refused: "Auto", mode: "Ask before edits" },
    };
    render(<ThreadTimeline items={[lowered]} sessionId="s1" bottomInset={0} />);
    expect(screen.getByTestId("thread-access-lowered").textContent).toBe(
      "This agent's default mode is Auto, but it does not start in it here. The thread runs in Ask before edits.",
    );
  });
});

describe("turn checkpoint diff viewer", () => {
  it("opens the turn-scoped diff dialog with changed files and unified patch", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          turn_id: "turn-diff-1",
          ref: "refs/dodaios/checkpoints/s1/turn-turn-diff-1",
          base_ref: "refs/dodaios/checkpoints/s1/turn-turn-0",
          files: [{ path: "src/feature.ts", added: 2, removed: 1 }],
          patch: [
            "diff --git a/src/feature.ts b/src/feature.ts",
            "@@ -1,2 +1,3 @@",
            "-const oldVal = 1;",
            "+const newVal = 2;",
            "+export { newVal };",
          ].join("\n"),
          truncated: false,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    const checkpointedTurn: TurnItem = {
      ...turn([{ kind: "text", id: "a", text: "Updated feature.ts." }]),
      id: "turn-diff-1",
      checkpoint: {
        ref: "refs/dodaios/checkpoints/s1/turn-turn-diff-1",
        commit: "abc1234",
        filesChanged: 1,
      },
    };
    try {
      render(<ThreadTimeline items={[checkpointedTurn]} sessionId="s1" bottomInset={0} />);
      const diffBtn = screen.getByTestId("thread-turn-diff-btn");
      expect(screen.getByTestId("thread-revert-turn")).toBeTruthy();

      fireEvent.click(diffBtn);

      const dialog = await screen.findByTestId("thread-turn-diff-dialog");
      expect(dialog).toBeTruthy();
      const filesList = await screen.findByTestId("thread-turn-diff-files");
      expect(filesList.textContent).toContain("src/feature.ts");
      expect(filesList.textContent).toContain("+2");
      expect(filesList.textContent).toContain("-1");

      const patchView = screen.getByTestId("thread-turn-diff-patch");
      expect(patchView.textContent).toContain("+const newVal = 2;");
      expect(patchView.textContent).toContain("-const oldVal = 1;");
      expect(screen.getByTestId("thread-turn-diff-copy")).toBeTruthy();
      expect(fetchSpy).toHaveBeenCalledWith(
        "/api/agent-chat/sessions/s1/checkpoints/turn-diff-1/diff",
        { cache: "no-store" },
      );
    } finally {
      fetchSpy.mockRestore();
    }
  });
});

describe("failed queued prompt rendering", () => {
  it("renders a failed message_dequeued notice as a right-aligned user bubble instead of muted text", () => {
    const timeline = reduceEvents(EMPTY_TIMELINE, [
      {
        seq: 1,
        ts_ms: 1_700_000_000_000,
        kind: "notice",
        payload: {
          kind: "message_queued",
          queue_id: "q-failed-1",
          text: "Verification addendum to the current work.",
        },
      },
      {
        seq: 2,
        ts_ms: 1_700_000_005_000,
        kind: "notice",
        payload: {
          kind: "message_dequeued",
          queue_id: "q-failed-1",
          status: "failed",
          text: "Verification addendum to the current work.",
        },
      },
    ]);
    render(<ThreadTimeline items={timeline.items} sessionId="s1" bottomInset={0} />);
    const row = screen.getByTestId("thread-dequeued-message");
    expect(row.className).toContain("items-end");
    expect(row.textContent).toContain("Verification addendum to the current work.");
    expect(screen.getByRole("alert").textContent).toBe("Failed");
  });
});

describe("a turn spoken in a voice call", () => {
  const spoken = (id: string, blocks: TurnBlock[], status: TurnStatus = "running") => ({ ...turn(blocks, status), id });

  it("names the step under way with its glyph and clock, and folds into the summary", () => {
    const steps = [tool("c1", "npm run build"), tool("c2", "npm test", { output: null, durationMs: null })];
    const { container, rerender } = show(spoken("call-1", steps));
    expect(screen.getByRole("button", { name: /steps so far/ }).textContent).toMatch(/^Ran tests\d+s/);
    expect(container.querySelector(".call-glyph-slot")?.hasAttribute("data-live")).toBe(true);
    expect(screen.queryByTestId("thread-working")).toBeNull();
    rerender(<ThreadTimeline items={[spoken("call-1", [steps[0], tool("c2", "npm test"), { kind: "text", id: "n1", text: "Done." }])]} sessionId="s1" bottomInset={0} />);
    expect(container.querySelector(".call-label")?.textContent).toBe("Ran 2 commands");
    expect(container.querySelector(".call-glyph-slot")?.hasAttribute("data-live")).toBe(false);
    expect(screen.getByTestId("thread-call-thinking")).toBeTruthy();
  });

  it("marks what the agent said aloud, not what it wrote", () => {
    const said: TurnBlock[] = [{ kind: "text", id: "n1", text: "All green." }];
    const { rerender } = show(spoken("call-1", said, "done"));
    expect(screen.getAllByTestId("thread-spoken")).toHaveLength(1);
    rerender(<ThreadTimeline items={[spoken("voice-1", said, "done")]} sessionId="s1" bottomInset={0} />);
    expect(screen.queryByTestId("thread-spoken")).toBeNull();
  });
});
