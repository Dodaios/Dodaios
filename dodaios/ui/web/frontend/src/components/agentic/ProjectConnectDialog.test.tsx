import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectConnectDialog } from "./ProjectConnectDialog";

const git = vi.hoisted(() => ({ startProject: vi.fn(), cloneGitHubRepo: vi.fn() }));
vi.mock("@/lib/gitApi", async (original) => ({ ...await original<typeof import("@/lib/gitApi")>(), ...git }));

const fetchRepos = vi.hoisted(() => vi.fn());
vi.mock("./sidePanel/git/gitOverviewApi", () => ({ fetchGitHubRepos: fetchRepos }));

const api = vi.hoisted(() => ({
  fetchFolders: vi.fn(),
  fetchRecents: vi.fn(),
  fetchNativePickerSupport: vi.fn(),
  searchFolders: vi.fn(),
  createFolder: vi.fn(),
  forgetRecent: vi.fn(),
  openNativePicker: vi.fn(),
  resolveDroppedFolder: vi.fn(),
}));
vi.mock("@/lib/agenticIdeApi", () => api);

const folder = { name: "notes", path: "/code/notes", is_project: false, is_repo: false };
const listing = (path: string | null = null) => ({
  path,
  parent: path ? "/code" : null,
  entries: path ? [] : [folder],
  error: null,
});

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView = vi.fn();
  vi.resetAllMocks();
  fetchRepos.mockResolvedValue({ connected: false, repos: [] });
  api.fetchFolders.mockImplementation(async (path: string | null = null) => listing(path));
  api.fetchRecents.mockResolvedValue({ recents: [] });
  api.fetchNativePickerSupport.mockResolvedValue({ available: false });
  api.searchFolders.mockResolvedValue({ entries: [], truncated: false });
});
afterEach(cleanup);

async function selectNotesFolder() {
  fireEvent.click(await screen.findByText("notes", { exact: true }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Connect project" }).hasAttribute("disabled")).toBe(
      false,
    ),
  );
}

describe("ProjectConnectDialog", () => {
  it("filters sources, selects with Enter and returns with Backspace", async () => {
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={vi.fn()} />);
    const search = screen.getByRole("combobox");
    expect(document.activeElement).toBe(search);
    expect(screen.getAllByRole("option")).toHaveLength(4);
    fireEvent.change(search, { target: { value: "GitHub" } });
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(1));
    fireEvent.keyDown(search, { key: "Enter" });
    const input = await screen.findByRole("textbox", { name: "GitHub repository" });
    fireEvent.keyDown(input, { key: "Backspace" });
    expect(screen.getAllByRole("option")).toHaveLength(4);
  });

  it("loads the full list on demand and confirms a private repository before cloning", async () => {
    const onConnect = vi.fn();
    fetchRepos.mockResolvedValue({
      connected: true, login: "octo",
      repos: [{ name: "team/notes", private: true, description: "My notes" }, { name: "octo/site" }],
    });
    git.cloneGitHubRepo.mockResolvedValue({ folder: "/projects/notes" });
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={onConnect} />);
    expect(fetchRepos).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("GitHub repository"));
    expect(await screen.findByText(/@octo/)).toBeTruthy();
    expect(fetchRepos).toHaveBeenCalledWith(false, true);
    expect(screen.getAllByRole("option")).toHaveLength(2);
    fireEvent.click(screen.getByText("team/notes"));
    expect(screen.getByRole("textbox")).toHaveProperty("value", "team/notes");
    expect(git.cloneGitHubRepo).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Clone" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledWith("/projects/notes"));
    expect(git.cloneGitHubRepo).toHaveBeenCalledWith("team/notes");
  });

  it("searches beyond the visible batch and picks by keyboard", async () => {
    const repos = Array.from({ length: 321 }, (_, i) => ({ name: `team/site-${i}` }));
    fetchRepos.mockResolvedValue({ connected: true, repos });
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={vi.fn()} />);
    fireEvent.click(screen.getByText("GitHub repository"));
    await screen.findByText("team/site-0");
    fireEvent.click(screen.getByText(/See more/));
    expect(screen.getByText("team/site-99")).toBeTruthy();
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "SITE-320" } });
    expect(screen.getAllByRole("option")).toHaveLength(1);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(input).toHaveProperty("value", "team/site-320");
    expect(fetchRepos).toHaveBeenCalledTimes(1);
    expect(git.cloneGitHubRepo).not.toHaveBeenCalled();
  });

  it("refreshes after failure and keeps manual entry available without an account", async () => {
    fetchRepos.mockRejectedValueOnce(new Error("offline"));
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={vi.fn()} />);
    fireEvent.click(screen.getByText("GitHub repository"));
    await screen.findByText(/Could not load repositories/);
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByText(/GitHub is not connected/);
    expect(fetchRepos).toHaveBeenLastCalledWith(true, true);
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "https://github.com/team/demo.git" } });
    expect(input).toHaveProperty("value", "team/demo");
  });

  it.each([
    ["New project", "demo", "new"],
    ["Git URL", "https://example.org/team/demo.git", "url"],
    ["GitHub repository", "team/demo", "github"],
  ])("connects %s and retries without repeating preparation", async (title, value, source) => {
    const onConnect = vi.fn().mockRejectedValueOnce(new Error("Retry")).mockResolvedValue(undefined);
    const prepare = source === "github" ? git.cloneGitHubRepo : git.startProject;
    prepare.mockResolvedValue({ folder: "/projects/demo" });
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={onConnect} />);
    fireEvent.click(screen.getByText(title));
    const input = screen.getByRole("textbox", { name: title });
    fireEvent.change(input, { target: { value } });
    fireEvent.submit(input);
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Retry");
    if (source === "github") expect(prepare).toHaveBeenCalledWith(value);
    else expect(prepare).toHaveBeenCalledWith(source, value);
    fireEvent.click(screen.getByText("Connect project", { selector: "button" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledTimes(2));
    expect(onConnect).toHaveBeenCalledWith("/projects/demo");
    expect(prepare).toHaveBeenCalledTimes(1);
  });

  it("opens the local folder picker, focuses search, and connects in one step", async () => {
    const onConnect = vi.fn().mockResolvedValue(undefined);
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={onConnect} />);
    fireEvent.click(screen.getByText("Local folder"));
    expect(screen.getByRole("button", { name: "Connect project" }).hasAttribute("disabled")).toBe(
      true,
    );
    expect(document.activeElement).toBe(screen.getByTestId("folder-search"));
    await selectNotesFolder();
    expect(onConnect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledWith("/code/notes", undefined));
  });

  it("supports setting an optional custom project name inline in the footer", async () => {
    const onConnect = vi.fn().mockResolvedValue(undefined);
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={onConnect} />);
    fireEvent.click(screen.getByText("Local folder"));
    await selectNotesFolder();
    fireEvent.click(screen.getByRole("button", { name: "Project name" }));
    const nameInput = screen.getByRole("textbox", { name: "Project name" });
    expect(nameInput.getAttribute("placeholder")).toBe("notes");
    fireEvent.change(nameInput, { target: { value: "  Research  " } });
    fireEvent.keyDown(nameInput, { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledWith("/code/notes", "Research"));
  });

  it("refuses a stale folder and allows another selection", async () => {
    const onConnect = vi.fn().mockResolvedValue(undefined);
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={onConnect} />);
    fireEvent.click(screen.getByText("Local folder"));
    await selectNotesFolder();
    await waitFor(() => expect(api.fetchFolders).toHaveBeenCalledWith("/code/notes", false));
    api.fetchFolders.mockResolvedValueOnce({ ...listing(), error: "Folder no longer exists." });
    fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Folder no longer exists.");
    expect(onConnect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledWith("/code/notes", undefined));
  });

  it("prevents duplicate submissions and dismissal while saving, then shows retryable errors", async () => {
    let reject!: (reason: Error) => void;
    const onClose = vi.fn();
    const onConnect = vi.fn(() => new Promise<void>((_, fail) => { reject = fail; }));
    render(<ProjectConnectDialog onClose={onClose} onConnect={onConnect} />);
    fireEvent.click(screen.getByText("Local folder"));
    await selectNotesFolder();
    const connectBtn = screen.getByRole("button", { name: "Connect project" });
    fireEvent.click(connectBtn);
    fireEvent.click(connectBtn);
    await waitFor(() => expect(onConnect).toHaveBeenCalledTimes(1));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Close" }).hasAttribute("disabled")).toBe(true);
    await act(async () => reject(new Error("Connection failed. Try again.")));
    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Connection failed. Try again.",
    );
    expect(screen.getByRole("button", { name: "Connect project" }).hasAttribute("disabled")).toBe(
      false,
    );
    onConnect.mockResolvedValueOnce(undefined);
    fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledTimes(2));
  });

  it("uses Escape to close inline rename before dismissing the dialog", async () => {
    const onClose = vi.fn();
    render(<ProjectConnectDialog onClose={onClose} onConnect={vi.fn()} />);
    fireEvent.click(screen.getByText("Local folder"));
    await selectNotesFolder();
    fireEvent.click(screen.getByRole("button", { name: "Project name" }));
    const nameInput = screen.getByRole("textbox", { name: "Project name" });
    fireEvent.keyDown(nameInput, { key: "Escape" });
    expect(screen.queryByRole("textbox", { name: "Project name" })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(screen.getByText("Local folder")).toBeTruthy();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("creates a new folder directly and connects it on confirmation", async () => {
    const onConnect = vi.fn().mockResolvedValue(undefined);
    api.createFolder.mockResolvedValue({
      folder: { ...folder, name: "research", path: "/code/research" },
      error: null,
    });
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={onConnect} />);
    fireEvent.click(screen.getByText("Local folder"));
    await screen.findByText("notes", { exact: true });
    fireEvent.click(screen.getByRole("button", { name: "New folder" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Name of the new folder" }), {
      target: { value: "research" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() =>
      expect(api.createFolder).toHaveBeenCalledWith({ parent: null, name: "research" }),
    );
    await waitFor(() => expect(api.fetchFolders).toHaveBeenCalledWith("/code/research", false));
    expect(onConnect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledWith("/code/research", undefined));
  });

  it("keeps the folder selection when the native picker is cancelled", async () => {
    api.fetchNativePickerSupport.mockResolvedValue({ available: true });
    api.openNativePicker.mockResolvedValue({ cancelled: true });
    const onConnect = vi.fn().mockResolvedValue(undefined);
    render(<ProjectConnectDialog onClose={vi.fn()} onConnect={onConnect} />);
    fireEvent.click(screen.getByText("Local folder"));
    await selectNotesFolder();
    fireEvent.click(await screen.findByTestId("native-browse"));
    await waitFor(() => expect(api.openNativePicker).toHaveBeenCalledWith("/code/notes"));
    await waitFor(() =>
      expect(screen.getByTestId("native-browse").hasAttribute("disabled")).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "Connect project" }));
    await waitFor(() => expect(onConnect).toHaveBeenCalledWith("/code/notes", undefined));
  });
});
