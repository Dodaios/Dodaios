import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GitRepoInfo } from "@/lib/gitApi";
import { resetFileLaunchersForTests } from "@/lib/openLocalPath";
import { folderViewId } from "@/store/panelWorkspace";
import { useThreadTerminalsStore } from "@/store/threadTerminals";
import { scmApi, type ScmStatus } from "../sidePanel/git/scm/scmApi";
import { ThreadActions } from "./ThreadActions";

const folder = "/work/feature";
const props = {
  folder, projectPath: "/work/main", refresh: vi.fn(), locked: false,
  info: { is_repo: true, local_only: false, git_available: true, branch: "feature", dirty: true, remotes: ["origin"] } as GitRepoInfo,
};
const status: ScmStatus = {
  available: true, local_only: false, push_remote: "origin", reason: "", root: folder, prefix: "", branch: "feature", head: "abc", head_message: "",
  detached: false, unborn: false, truncated: false, operation: "", stashes: 0,
  staged: [{ path: "one", letter: "M", status: "index_modified", original: "" }],
  changes: [{ path: "two", letter: "M", status: "modified", original: "" }],
  merge: [], remotes: ["origin"], upstream: "origin/feature", ahead: 0, behind: 0,
};
const button = (name: string) => screen.getByRole("button", { name });

beforeEach(() => {
  localStorage.clear();
  resetFileLaunchersForTests();
  useThreadTerminalsStore.setState({ folder, shells: [], active: {}, open: false });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.includes("project-scripts") ?
    { actions: [] } : { editors: [], file_manager: true, files: [] })));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("thread caption", () => {
  it("saves per project, runs once in the active worktree and never on mount", async () => {
    const view = render(<ThreadActions {...props} />);
    fireEvent.click(button("Add action"));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Build" } });
    fireEvent.change(screen.getByLabelText("Command"), { target: { value: "npm run build" } });
    fireEvent.click(button("Save"));
    view.unmount();
    render(<ThreadActions {...props} />);
    const store = useThreadTerminalsStore;
    expect(store.getState().shells).toEqual([]);
    fireEvent.click(button("Project actions"));
    expect(button("Edit Build")).toBeTruthy();
    fireEvent.click(button("Project actions"));
    fireEvent.click(button("Build"));
    const [shell] = store.getState().shells;
    expect(shell.folder).toBe(folder);
    expect(store.getState().takeInput(shell.id)).toBe("npm run build\r");
    expect(store.getState().takeInput(shell.id)).toBeUndefined();
    await waitFor(() => expect(button("Open").title).not.toBe("Open in…"));
  });

  it("offers newly declared actions for review without executing them", async () => {
    render(<ThreadActions {...props} />);
    vi.mocked(fetch).mockImplementation(async () => Response.json({
      source: "dodaios.json", actions: [{ id: "check", label: "Check", command: "npm test" }],
    }));
    fireEvent.click(button("Add action"));
    fireEvent.click(await screen.findByRole("combobox"));
    fireEvent.click(await screen.findByRole("option", { name: "Check" }));
    expect((screen.getByLabelText("Command") as HTMLTextAreaElement).value).toBe("npm test");
    expect(useThreadTerminalsStore.getState().shells).toEqual([]);
  });

  it("edits the selection without including installed packages, then generates a message from the index", async () => {
    const file = (path: string) => ({ path, letter: "U" as const, status: "untracked", original: "" });
    const files = [file("src/a.ts"), file("src/b.ts"), file("Lib/site-packages/pkg.py"), file("scripts/app.exe")];
    const before = { ...status, changes: files, staged: [] };
    vi.spyOn(scmApi, "status").mockResolvedValueOnce(before).mockResolvedValueOnce(before)
      .mockResolvedValue({ ...status, staged: [files[1]] });
    const stage = vi.spyOn(scmApi, "stage").mockResolvedValue({ ok: true });
    const generate = vi.spyOn(scmApi, "generateCommitMessage").mockResolvedValue({
      ok: true, message: "Add B", used_ai: false, files_considered: 1,
    });
    const commit = vi.spyOn(scmApi, "commitChanges").mockResolvedValue({ ok: true, commit: "abc" });
    const push = vi.spyOn(scmApi, "push").mockResolvedValue({ ok: true, upstream: "origin/feature" });
    render(<ThreadActions {...props} />);
    fireEvent.click(button("Commit & push"));
    const review = within(screen.getByRole("dialog"));
    fireEvent.click(await review.findByText("Edit"));
    const all = review.getByRole("checkbox", { name: "Select all visible files" });
    fireEvent.click(all);
    expect((review.getByRole("button", { name: "Commit & push" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(review.getByLabelText("src/b.ts"));
    fireEvent.click(review.getByText("Done"));
    fireEvent.click(review.getByRole("button", { name: "Commit & push" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(folderViewId(folder), { remote: "origin", reviewed_branch: "feature" }));
    expect(stage).toHaveBeenCalledWith(folderViewId(folder), ["src/b.ts"]);
    expect(stage.mock.invocationCallOrder[0]).toBeLessThan(generate.mock.invocationCallOrder[0]);
    expect(commit).toHaveBeenCalledWith(folderViewId(folder), "Add B");
  });

  it("stops if another tool stages a file during message generation", async () => {
    vi.spyOn(scmApi, "status").mockResolvedValueOnce(status).mockResolvedValueOnce(status)
      .mockResolvedValue({ ...status, staged: [...status.staged, ...status.changes] });
    vi.spyOn(scmApi, "generateCommitMessage").mockResolvedValue({
      ok: true, message: "Only one", used_ai: false, files_considered: 1,
    });
    const commit = vi.spyOn(scmApi, "commitChanges");
    render(<ThreadActions {...props} />);
    fireEvent.click(button("Commit & push"));
    const review = within(screen.getByRole("dialog"));
    await review.findByLabelText("Commit message");
    fireEvent.click(review.getByRole("button", { name: "Commit & push" }));
    expect((await review.findByRole("alert")).textContent).toContain("checkout changed");
    expect(commit).not.toHaveBeenCalled();
  });

  it("offers only local commits when remote access is paused", async () => {
    render(<ThreadActions {...props} info={{ ...props.info, local_only: true }} />);
    expect(button("Commit")).toBeTruthy();
    fireEvent.click(button("Git options"));
    for (const name of ["Commit & push", "Push", "Pull"]) {
      expect((screen.getByRole("menuitem", { name }) as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it("asks again before writing to the default branch and lets the user back out", async () => {
    vi.spyOn(scmApi, "status").mockResolvedValue({ ...status, branch: "main", ahead: 3, push_remote: "public" });
    const commit = vi.spyOn(scmApi, "commitChanges");
    render(<ThreadActions {...props} info={{ ...props.info, branch: "main", default_branch: "main" }} />);
    fireEvent.click(button("Commit & push"));
    const review = within(screen.getByRole("dialog"));
    await review.findByLabelText("Commit message");
    fireEvent.click(review.getByRole("button", { name: "Commit & push" }));
    expect(screen.getByText(/This will push to public\/main/)).toBeTruthy();
    fireEvent.click(button("Cancel"));
    expect(screen.getByLabelText("Commit message")).toBeTruthy();
    expect(commit).not.toHaveBeenCalled();
  });

  it("keeps the existing index and stops before pushing on commit failure", async () => {
    const read = vi.spyOn(scmApi, "status").mockResolvedValue(status);
    const stage = vi.spyOn(scmApi, "stage");
    const commit = vi.spyOn(scmApi, "commitChanges").mockRejectedValue(new Error("Hook refused"));
    const push = vi.spyOn(scmApi, "push");
    render(<ThreadActions {...props} />);
    fireEvent.click(button("Commit & push"));
    const review = within(screen.getByRole("dialog"));
    fireEvent.change(await review.findByLabelText("Commit message"), { target: { value: "One" } });
    fireEvent.click(review.getByRole("button", { name: "Commit & push" }));
    expect((await review.findByRole("alert")).textContent).toContain("Hook refused");
    expect(read).toHaveBeenCalledTimes(2);
    expect(stage).not.toHaveBeenCalled();
    expect(commit).toHaveBeenCalledWith(folderViewId(folder), "One");
    expect(push).not.toHaveBeenCalled();
  });

  it("blocks writes when the branch changes during review", async () => {
    vi.spyOn(scmApi, "status").mockResolvedValueOnce(status).mockResolvedValue({ ...status, branch: "another" });
    const commit = vi.spyOn(scmApi, "commitChanges");
    render(<ThreadActions {...props} />);
    fireEvent.click(button("Commit & push"));
    const review = within(screen.getByRole("dialog"));
    fireEvent.change(await review.findByLabelText("Commit message"), { target: { value: "One" } });
    fireEvent.click(review.getByRole("button", { name: "Commit & push" }));
    expect((await review.findByRole("alert")).textContent).toContain("checkout changed");
    expect(commit).not.toHaveBeenCalled();
  });
});
