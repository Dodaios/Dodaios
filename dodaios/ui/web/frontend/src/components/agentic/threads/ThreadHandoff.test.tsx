import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ThreadHandoff } from "./ThreadHandoff";

const choice = { target: "pc", label: "Workshop", mode: "computer", user: "tester" };
const id = "e".repeat(32);
function fixture() {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    const data = JSON.parse(String(init.body ?? "{}"));
    if (data.action) calls.push(data.action);
    const replies: Record<string, unknown> = {
      options: { choices: [choice, { ...choice, label: "Away", available: false, target: "off" }], text: "Existing task" },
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

describe("Continue elsewhere", () => {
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
    render(<ThreadHandoff sid="sample" running={false}>Local composer</ThreadHandoff>);
    fireEvent.click(screen.getByTestId("thread-handoff"));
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
    render(<ThreadHandoff sid="other" running>Local composer</ThreadHandoff>);
    fireEvent.click(screen.getByTestId("thread-handoff"));
    await screen.findByText("Workshop");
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
