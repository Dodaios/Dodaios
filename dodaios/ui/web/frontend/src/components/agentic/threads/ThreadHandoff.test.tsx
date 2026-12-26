import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ThreadCloudShortcut, ThreadHandoff } from "./ThreadHandoff";
import { ThreadMachineChip } from "./ThreadMachineChip";

vi.mock("@/hooks/useComputers", () => ({ useComputerChoiceList: () => ({ computers: [], loaded: true }) }));

const choice = { target: "pc", computer: "pc", runner: "task", label: "Workshop", mode: "computer", user: "tester" };
const id = "e".repeat(32);
function fixture() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    const data = JSON.parse(String(init.body ?? "{}"));
    if (data.action) calls.push(data.action);
    const replies: Record<string, unknown> = {
      options: { runner: "session", seq: 10, excluded: [], messages: 47, choices: [
        { target: "session", runner: "session", label: "Cloud session", mode: "bundle" },
        { target: "task", runner: "task", label: "Cloud task", mode: "environment" },
        choice, { ...choice, label: "Away", available: false, target: "off" },
      ], text: "Existing task" },
      brief: { seq: 13, excluded: [], messages: 47, text: "Existing task", brief: "Latest correction" },
      environments: { environments: [{ id: "sample", label: "Test environment", detail: "repo" }] },
      preview: { ...choice, id, digest: "a".repeat(64), prompt: data.text, files: ["work.txt"], omitted: [".env"], bytes: 42 },
      start: { ...choice, id, phase: "unknown" },
      check: { ...choice, id, phase: "running", verified: calls.filter((v) => v === "check").length > 1 },
      read: { phase: "done", answer: "Offline report" },
    };
    return { ok: true, json: async () => replies[data.action] ?? {} };
  }));
  return calls;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Continue in Cloud", () => {
  it("opens the cloud review from the machine picker without moving the thread or sending", async () => {
    const calls = fixture();
    const change = vi.fn();
    render(<ThreadHandoff sid="sample" running={false}>
      <ThreadCloudShortcut />
      <ThreadMachineChip computerId="" onChange={change} locked={false} draft={false} className="" />
    </ThreadHandoff>);
    const machine = screen.getByTestId("thread-machine");
    fireEvent.click(machine);
    fireEvent.click(screen.getByRole("menuitem", { name: "Continue in Cloud" }));
    await screen.findByText("Cloud session");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.queryByText("Workshop")).toBeNull();
    expect(screen.queryByText("Cloud task")).toBeNull();
    expect(screen.getByText("Review transfer").closest("button")?.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(document.activeElement).toBe(machine));
    expect(change).not.toHaveBeenCalled();
    expect(calls).toEqual(["options"]);
  });

  it("offers a shortcut for saved local threads only and keeps the draft on cancel", async () => {
    const calls = fixture();
    const controls = <><textarea aria-label="Local draft" /><ThreadCloudShortcut /></>;
    const { rerender } = render(<ThreadHandoff sid="" running={false}>{controls}</ThreadHandoff>);
    expect(screen.queryByTestId("thread-handoff")).toBeNull();
    rerender(<ThreadHandoff sid="task" running={false}>{controls}</ThreadHandoff>);
    const input = screen.getByLabelText("Local draft");
    fireEvent.change(input, { target: { value: "Only in the local draft" } });
    const trigger = screen.getByRole("button", { name: "Continue in Cloud" });
    fireEvent.click(trigger);
    await screen.findByText("Cloud session");
    expect(screen.getByDisplayValue("Existing task")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(document.activeElement).toBe(trigger));
    expect(screen.getByDisplayValue("Only in the local draft")).toBe(input);
    expect(calls).toEqual(["options"]);
  });

  it("keeps the existing composer and its unsent draft when placement arrives", () => {
    fixture();
    const composer = <textarea aria-label="Draft" />;
    const { rerender } = render(<ThreadHandoff sid="" running={false}>{composer}</ThreadHandoff>);
    const input = screen.getByLabelText("Draft");
    fireEvent.change(input, { target: { value: "Not sent" } });
    rerender(<ThreadHandoff sid="sample" running={false}>{composer}</ThreadHandoff>);
    expect(screen.getByLabelText("Draft")).toBe(input);
    expect(screen.getByDisplayValue("Not sent")).toBe(input);
  });

  it("requires review and waits for a verified acknowledgement", async () => {
    const calls = fixture();
    render(<ThreadHandoff sid="sample" running={false}><ThreadCloudShortcut />Local composer</ThreadHandoff>);
    fireEvent.click(screen.getByTestId("thread-handoff"));
    await screen.findByText("Cloud session");
    fireEvent.click(screen.getByRole("button", { name: "Computers" }));
    fireEvent.click(await screen.findByText("Workshop"));
    expect(screen.getByText("Away").closest("button")?.disabled).toBe(true);
    await waitFor(() => expect(screen.getByText("Ask the current agent").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Ask the current agent"));
    expect(await screen.findByDisplayValue("Latest correction")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("Review transfer").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Review transfer"));
    const send = await screen.findByText("Send and start");
    expect((send as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(".env")).toBeTruthy();
    expect(calls).toEqual(["options", "brief", "preview"]);
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(send);
    await screen.findAllByText(/Do not send again/);
    expect(screen.queryByText("Local composer")).toBeNull();
    expect(screen.queryByText(/can close the lid/)).toBeNull();
    fireEvent.click(screen.getByText("Check status"));
    await screen.findAllByText(/Workspace unverified/);
    expect(screen.queryByText(/can close the lid/)).toBeNull();
    fireEvent.click(screen.getByText("Check status"));
    await waitFor(() => expect(screen.getAllByText(/can close the lid/).length).toBeGreaterThan(0));
    expect(screen.queryByText("Resume here")).toBeNull();
    expect(calls.filter((action) => action === "start")).toHaveLength(1);
  });

  it("can read a result on another computer without posting a prompt", async () => {
    const calls = fixture();
    render(<ThreadHandoff sid="other" running><ThreadCloudShortcut />Local composer</ThreadHandoff>);
    fireEvent.click(screen.getByTestId("thread-handoff"));
    await screen.findByText("Cloud session");
    expect(screen.queryByText("Review transfer")).toBeNull();
    fireEvent.click(screen.getByText("Reconnect to computer"));
    fireEvent.click(screen.getByText("Workshop"));
    fireEvent.change(screen.getByLabelText("Recovery code"), { target: { value: id } });
    await waitFor(() => expect(screen.getByText("Check status").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Check status"));
    await screen.findByText("Offline report");
    expect(calls).toEqual(["options", "read"]);
  });
  it("asks for a restart when the window is newer than the running backend", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      if (url === "/api/settings/restart-app") return { ok: true, status: 200, json: async () => ({}) };
      return { ok: false, status: 404, json: async () => ({ detail: "Not Found" }) };
    }));
    render(<ThreadHandoff sid="sample" running={false}><ThreadCloudShortcut /></ThreadHandoff>);
    fireEvent.click(screen.getByTestId("thread-handoff"));
    expect(await screen.findByText(/still talks to the previous version/)).toBeTruthy();
    expect(screen.queryByText(/Check the connection/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Restart Dodaios" }));
    await waitFor(() => expect(urls).toContain("/api/settings/restart-app"));
  });

  it("names the files that block a transfer and the folder and source it reviews", async () => {
    fixture();
    const base = fetch as unknown as (url: string, init: RequestInit) => Promise<unknown>;
    let refuse = true;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      const data = JSON.parse(String(init.body ?? "{}"));
      if (data.action === "preview" && refuse) {
        return { ok: false, status: 409, json: async () => ({ detail: "untracked", files: ["Lib/one.py", "notes.md"] }) };
      }
      if (data.action === "preview") {
        return { ok: true, json: async () => ({
          target: "session", runner: "session", label: "Cloud session", mode: "bundle", source: "github", folder: "C:/work/feature",
          repo: "example/app", branch: "feature", id, digest: "a".repeat(64), prompt: "Go", files: [], omitted: [], bytes: 0,
        }) };
      }
      return base(url, init);
    }));
    render(<ThreadHandoff sid="sample" running={false}><ThreadCloudShortcut /></ThreadHandoff>);
    fireEvent.click(screen.getByTestId("thread-handoff"));
    fireEvent.click(await screen.findByText("Cloud session"));
    await waitFor(() => expect(screen.getByText("Ask the current agent").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Ask the current agent"));
    expect(await screen.findByDisplayValue("Latest correction")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("Review transfer").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Review transfer"));
    expect(await screen.findByText(/Too many new files/)).toBeTruthy();
    expect(screen.getByTestId("thread-handoff-files").textContent).toBe("Lib/one.py\nnotes.md");
    refuse = false;
    fireEvent.click(screen.getByText("Review transfer"));
    expect((await screen.findByTestId("thread-handoff-source")).textContent).toContain("C:/work/feature");
    expect(screen.getByTestId("thread-handoff-source").textContent).toContain("example/app feature");
    expect(screen.getByText(/already published on GitHub/)).toBeTruthy();
    expect(screen.queryByTestId("thread-handoff-files")).toBeNull();
  });
  it("reviews again without new files when they block the transfer", async () => {
    fixture();
    const base = fetch as unknown as (url: string, init: RequestInit) => Promise<unknown>;
    const previews: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      const data = JSON.parse(String(init.body ?? "{}"));
      if (data.action === "preview") {
        previews.push(data.new_files);
        if (data.new_files) return { ok: false, status: 409, json: async () => ({ detail: "untracked", files: ["Lib/ (569 files)"] }) };
        return { ok: true, json: async () => ({
          target: "session", runner: "session", label: "Cloud session", mode: "bundle", source: "github", folder: "C:/work",
          repo: "example/app", branch: "main", id, digest: "a".repeat(64), prompt: "Go", files: [], omitted: [], bytes: 0,
        }) };
      }
      return base(url, init);
    }));
    render(<ThreadHandoff sid="sample" running={false}><ThreadCloudShortcut /></ThreadHandoff>);
    fireEvent.click(screen.getByTestId("thread-handoff"));
    fireEvent.click(await screen.findByText("Cloud session"));
    expect((screen.getByTestId("thread-handoff-new-files") as HTMLInputElement).checked).toBe(true);
    await waitFor(() => expect(screen.getByText("Ask the current agent").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Ask the current agent"));
    expect(await screen.findByDisplayValue("Latest correction")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("Review transfer").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Review transfer"));
    fireEvent.click(await screen.findByRole("button", { name: "Leave new files here and review again" }));
    expect(await screen.findByTestId("thread-handoff-source")).toBeTruthy();
    expect(previews).toEqual([true, false]);
  });
});
