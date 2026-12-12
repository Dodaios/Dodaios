import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { loadLocaleChunk } from "@/i18n";
import { RemoteCopy } from "./RemoteCopy";

beforeEach(async () => { await loadLocaleChunk("computers", "en"); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("keeps every preview and diff bound to its thread", async () => {
  const owner = { session_id: "t", computer_id: "host" };
  const calls: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
    expect(url).toBe("/api/agentic-ide/remote-copy");
    const request = JSON.parse(String(init?.body));
    calls.push(request);
    if (request.mode === "list") return Response.json({ entries: [{ name: "work.txt", directory: false }] });
    return Response.json({ text: request.mode === "file" ? "on the server" : "+change" });
  });
  render(<RemoteCopy owner={owner} onClose={vi.fn()} />);
  fireEvent.click(await screen.findByText("work.txt"));
  expect(await screen.findByText("on the server")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Changes since upload" }));
  expect(await screen.findByText("+change")).toBeTruthy();
  expect(calls).toEqual([
    { ...owner, mode: "list", path: "" },
    { ...owner, mode: "file", path: "work.txt" },
    { ...owner, mode: "changes", path: "" },
  ]);
});

it("recovers after a failed read without falling back to a local file", async () => {
  const api = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response(null, { status: 409 }))
    .mockResolvedValue(Response.json({ entries: [{ name: "online", directory: true }] }));
  render(<RemoteCopy owner={{ workspace_id: "ws", pane: "pane:h", computer_id: "c" }} onClose={vi.fn()} />);
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: /check again/i }));
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(await screen.findByText("online")).toBeTruthy();
});
