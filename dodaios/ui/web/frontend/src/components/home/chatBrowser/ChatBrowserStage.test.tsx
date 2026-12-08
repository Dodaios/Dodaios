import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, describe, expect, test, vi } from "vitest";

const { control, view, browser, state } = {
  control: vi.fn(),
  view: vi.fn(),
  browser: { open: true, running: true, mode: "own" },
  state: {
    connected: true, ready: true, fullWindow: false, extendedInput: false, previewPaused: false,
    loginAvailable: false, loginMode: false, loginReady: false, manual: false, running: true,
    controlPending: false, url: "https://www.example.com/flights", tabs: [], target: "", error: "",
    takeoverRequest: undefined as undefined | { id: string; reason: string },
    pointer: undefined as undefined | Record<string, number>,
  },
};

let ChatWithBrowser: typeof import("./ChatBrowserStage").ChatWithBrowser;
let LINGER_MS: typeof import("./ChatBrowserStage").LINGER_MS;
let requestAgentBrowserStage: typeof import("./openEvent").requestAgentBrowserStage;
let setAgentBrowserSlot: typeof import("./slot").setAgentBrowserSlot;
let useAgentBrowserStaged: typeof import("./slot").useAgentBrowserStaged;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({
    fill: (template: string, vars: Record<string, string>) =>
      template.replace(/\{(\w+)\}/g, (_, key: string) => vars[key] ?? ""),
    useT: () => (key: string) => ({
      "sidebar.conversation": "Dodaios",
      "agent_browser.driving": "{assistant} has control",
      "agent_browser.you_drive": "You have control",
      "agent_browser.take_over": "Take over",
      "agent_browser.hand_back": "Hand back",
      "agent_browser.needs_you": "{assistant} needs you here",
      "agent_browser.ready": "Ready",
      "agent_browser.working": "Working",
      "agent_browser.connecting": "Connecting…",
      "agent_browser.private_hint": "Not recorded, not shown to {assistant}.",
    } as Record<string, string>)[key] ?? key,
  }));
  vi.doMock("@/components/society/cardData", () => ({
    useAgentBrowserOpen: () => ({ data: browser }),
  }));
  vi.doMock("@/components/society/card/useBrowserView", () => ({
    useBrowserView: (agentId: string, enabled: boolean) => {
      view(agentId, enabled);
      return { canvas: { current: null }, state, control, approve: vi.fn() };
    },
  }));
  ({ ChatWithBrowser, LINGER_MS } = await import("./ChatBrowserStage"));
  ({ requestAgentBrowserStage } = await import("./openEvent"));
  ({ setAgentBrowserSlot, useAgentBrowserStaged } = await import("./slot"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.doUnmock("@/components/society/cardData");
  vi.doUnmock("@/components/society/card/useBrowserView");
  vi.resetModules();
});

function mount() {
  return render(<ChatWithBrowser><div data-testid="the-chat">chat</div></ChatWithBrowser>);
}

afterEach(() => {
  cleanup();
  act(() => setAgentBrowserSlot(null));
  control.mockClear();
  view.mockClear();
  browser.open = true; browser.running = true; browser.mode = "own";
  state.manual = false; state.running = true; state.ready = true; state.takeoverRequest = undefined;
});

describe("the chat's browser stage", () => {
  test("shows a live tile over the chat while the assistant browses", () => {
    mount();
    expect(screen.getByTestId("the-chat")).toBeTruthy();
    const surface = screen.getByTestId("chat-browser");
    expect(surface.dataset.layout).toBe("tile");
    expect(surface.dataset.driver).toBe("agent");
    expect(screen.getByTestId("chat-browser-status").textContent).toBe("Dodaios has control · example.com");
    expect(view).toHaveBeenLastCalledWith("jarvis", true);
  });

  test("never attaches to a browser that is not open, so watching launches nothing", () => {
    browser.open = false; browser.running = false;
    mount();
    expect(screen.queryByTestId("chat-browser")).toBeNull();
    expect(view).toHaveBeenLastCalledWith("jarvis", false);
  });

  test("an open browser with no task stays out of the way", () => {
    browser.running = false;
    mount();
    expect(screen.queryByTestId("chat-browser")).toBeNull();
  });

  test("a click on the tile opens the stage and never takes control", () => {
    mount();
    fireEvent.click(screen.getByTestId("chat-browser-open-stage"));
    expect(screen.getByTestId("chat-browser").dataset.layout).toBe("stage");
    expect(control).not.toHaveBeenCalled();
    expect(screen.getByTestId("chat-browser-control").textContent).toContain("Dodaios has control");
  });

  test("take over and hand back go through the browser's control lease", () => {
    mount();
    fireEvent.click(screen.getByTestId("chat-browser-open-stage"));
    fireEvent.click(screen.getByTestId("chat-browser-take-over"));
    expect(control).toHaveBeenLastCalledWith("takeover", { enabled: true });
    state.manual = true;
    cleanup();
    mount();
    fireEvent.click(screen.getByTestId("chat-browser-open-stage"));
    expect(screen.getByTestId("chat-browser").dataset.driver).toBe("person");
    fireEvent.click(screen.getByTestId("chat-browser-hand-back"));
    expect(control).toHaveBeenLastCalledWith("takeover", { enabled: false });
  });

  test("a request for a hand brings the stage up by itself", () => {
    state.takeoverRequest = { id: "r1", reason: "Please solve the CAPTCHA." };
    mount();
    expect(screen.getByTestId("chat-browser").dataset.layout).toBe("stage");
    expect(screen.getByRole("alert").textContent).toBe("Please solve the CAPTCHA.");
  });

  test("hiding the tile keeps it away while the same task runs", () => {
    mount();
    fireEvent.click(screen.getByTestId("chat-browser-hide"));
    expect(screen.queryByTestId("chat-browser")).toBeNull();
  });

  test("the takeover card in this chat opens the stage here", () => {
    browser.running = false;
    mount();
    expect(screen.queryByTestId("chat-browser")).toBeNull();
    let taken = false;
    act(() => { taken = requestAgentBrowserStage("jarvis"); });
    expect(taken).toBe(true);
    expect(screen.getByTestId("chat-browser").dataset.layout).toBe("stage");
    expect(requestAgentBrowserStage("scout")).toBe(false);
  });

  test("with the assistant's panel open it is one row among its computers, with a small live picture", () => {
    const slot = document.createElement("div");
    document.body.appendChild(slot);
    act(() => setAgentBrowserSlot(slot));
    const { container } = mount();
    const row = screen.getByTestId("chat-browser");
    expect(row.dataset.layout).toBe("row");
    expect(slot.contains(row)).toBe(true);
    expect(container.contains(row)).toBe(false);
    expect(row.textContent).toContain("Working · example.com");
    // Opened large, the stage comes back beside the chat and takes the panel's place.
    let staged = false;
    function Probe() { staged = useAgentBrowserStaged(); return null; }
    render(<Probe />);
    expect(staged).toBe(false);
    // A click on the small picture opens the stage and never takes control.
    fireEvent.click(row.querySelector("canvas")!);
    expect(control).not.toHaveBeenCalled();
    const stage = screen.getByTestId("chat-browser");
    expect(stage.dataset.layout).toBe("stage");
    expect(container.contains(stage)).toBe(true);
    expect(staged).toBe(true);
    fireEvent.click(screen.getByTestId("chat-browser-resize"));
    expect(staged).toBe(false);
    slot.remove();
  });

  test("a pause between two browser calls keeps the view, and the open stage stays open", () => {
    vi.useFakeTimers();
    try {
      const { rerender } = mount();
      fireEvent.click(screen.getByTestId("chat-browser-open-stage"));
      browser.running = false;
      rerender(<ChatWithBrowser><div data-testid="the-chat">chat</div></ChatWithBrowser>);
      act(() => { vi.advanceTimersByTime(60_000); });
      expect(screen.getByTestId("chat-browser").dataset.layout).toBe("stage");
      browser.running = true;
      rerender(<ChatWithBrowser><div data-testid="the-chat">chat</div></ChatWithBrowser>);
      expect(screen.getByTestId("chat-browser").dataset.layout).toBe("stage");
    } finally {
      vi.useRealTimers();
    }
  });

  test("the small tile lingers for minutes after a task, not seconds", () => {
    vi.useFakeTimers();
    try {
      const { rerender } = mount();
      browser.running = false;
      rerender(<ChatWithBrowser><div data-testid="the-chat">chat</div></ChatWithBrowser>);
      act(() => { vi.advanceTimersByTime(60_000); });
      expect(screen.getByTestId("chat-browser")).toBeTruthy();
      act(() => { vi.advanceTimersByTime(LINGER_MS); });
      expect(screen.queryByTestId("chat-browser")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
