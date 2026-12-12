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
  info: { is_repo: true, git_available: true, branch: "feature", dirty: true, remotes: ["origin"] } as GitRepoInfo,
};
const status: ScmStatus = {
  available: true, reason: "", root: folder, prefix: "", branch: "feature", head: "abc", head_message: "",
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
    { actions: [] } : { editors: [], file_manager: true })));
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
    fireEvent.change(await screen.findByRole("combobox"), { target: { value: "check" } });
    expect((screen.getByLabelText("Command") as HTMLTextAreaElement).value).toBe("npm test");
    expect(useThreadTerminalsStore.getState().shells).toEqual([]);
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
