import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AntigravityVoiceHandoff } from "./AntigravityVoiceHandoff";

const mint = vi.hoisted(() => vi.fn());
vi.mock("@/lib/ws", () => ({ mintWsTicket: mint }));
vi.mock("@/i18n", () => ({ useT: () => (key: string) => key }));

class TestSocket {
  static instances: TestSocket[] = [];
  onopen?: () => void;
  onmessage?: (event: { data: string }) => void;
  onclose?: (event: { code: number }) => void;
  send = vi.fn();
  close = vi.fn();
  constructor(readonly url: URL) { TestSocket.instances.push(this); }
}

beforeEach(() => {
  TestSocket.instances = [];
  mint.mockReset().mockResolvedValue("one-use-ticket");
  vi.stubGlobal("WebSocket", TestSocket);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function open() {
  const view = render(<AntigravityVoiceHandoff />);
  fireEvent.click(screen.getByText("antigravity_voice.start"));
  await waitFor(() => expect(TestSocket.instances).toHaveLength(1));
  const socket = TestSocket.instances[0];
  act(() => socket.onopen?.());
  expect(socket.url.pathname).toBe("/api/voice/antigravity/call");
  expect(mint).not.toHaveBeenCalled();
  expect(socket.send).toHaveBeenCalledWith("start");
  return { view, socket };
}

describe("official voice handoff", () => {
  it("reports active only after confirmation and hangs up when leaving the tab", async () => {
    const { view, socket } = await open();
    expect(screen.getByRole("status").textContent).toBe("antigravity_voice.checking");
    act(() => socket.onmessage?.({ data: "active" }));
    expect(screen.getByRole("status").textContent).toBe("antigravity_voice.active");
    view.unmount();
    expect(socket.close).toHaveBeenCalledOnce();
  });

  it.each(["plan_required", "sign_in", "quota_exhausted"])(
    "keeps the rejection %s visible without starting another connection",
    async (reason) => {
      const { socket } = await open();
      act(() => { socket.onmessage?.({ data: reason }); socket.onclose?.({ code: 1000 }); });
      expect(screen.getByRole("status").textContent).toBe(`antigravity_voice.${reason}`);
      expect(TestSocket.instances).toHaveLength(1);
      expect(socket.send).toHaveBeenCalledTimes(1);
    },
  );
  it("cancels a rejected handshake before a delayed ticket can open the microphone", async () => {
    let resolve!: (value: string) => void;
    mint.mockImplementation(() => new Promise<string>((done) => { resolve = done; }));
    render(<AntigravityVoiceHandoff />);
    fireEvent.click(screen.getByText("antigravity_voice.start"));
    act(() => { void TestSocket.instances[0].onclose?.({ code: 4401 }); });
    fireEvent.click(screen.getByText("antigravity_voice.stop"));
    await act(async () => { resolve("late"); });
    expect(TestSocket.instances).toHaveLength(1);
  });
  it("uses a ticket once for a browser that omitted its cookie", async () => {
    const { socket } = await open();
    await act(async () => { await socket.onclose?.({ code: 4401 }); });
    expect(TestSocket.instances).toHaveLength(2);
    const retried = TestSocket.instances[1];
    expect(retried.url.searchParams.get("ticket")).toBe("one-use-ticket");
    act(() => { retried.onopen?.(); retried.onmessage?.({ data: "checking" }); });
    await act(async () => { await retried.onclose?.({ code: 4401 }); });
    expect(TestSocket.instances).toHaveLength(2);
    expect(mint).toHaveBeenCalledOnce();
  });
});
