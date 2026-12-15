import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ThreadCloudShortcut, ThreadHandoff } from "./ThreadHandoff";
import { ThreadMachineChip } from "./ThreadMachineChip";

vi.mock("@/hooks/useComputers", () => ({ useComputerChoiceList: () => ({ computers: [], loaded: true }) }));

const choice = { target: "pc", label: "Workshop", mode: "computer", user: "tester" };
const id = "e".repeat(32);
function fixture() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    const data = JSON.parse(String(init.body ?? "{}"));
    if (data.action) calls.push(data.action);
    const replies: Record<string, unknown> = {
      options: { choices: [
        { target: "session", label: "Cloud session", mode: "bundle" },
        { target: "task", label: "Cloud task", mode: "environment" },
        choice, { ...choice, label: "Away", available: false, target: "off" },
      ], text: "Existing task" },
      environments: { environments: [{ id: "sample", label: "Test environment", detail: "repo" }] },
      preview: { ...choice, id, digest: "a".repeat(64), prompt: data.text, files: ["work.txt"], omitted: [".env"], bytes: 42 },
      start: { ...choice, id, phase: "unknown" },
      check: { ...choice, id, phase: "running" },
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
    fireEvent.click(screen.getByText("Cloud task"));
    await waitFor(() => expect(calls).toEqual(["options", "environments"]));
    expect(screen.getByText("Review transfer").closest("button")?.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(document.activeElement).toBe(machine));
    expect(change).not.toHaveBeenCalled();
    expect(calls).toEqual(["options", "environments"]);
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
    await waitFor(() => expect(screen.getByText("Review transfer").closest("button")?.disabled).toBe(false));
    fireEvent.click(screen.getByText("Review transfer"));
    const send = await screen.findByText("Send and start");
    expect((send as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(".env")).toBeTruthy();
    expect(calls).toEqual(["options", "preview"]);
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(send);
    await screen.findAllByText(/Do not send again/);
    expect(screen.queryByText("Local composer")).toBeNull();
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
});
