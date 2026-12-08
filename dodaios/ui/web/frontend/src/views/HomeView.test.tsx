import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const homeState = { agentChatId: null as string | null };
/** Whether the conversation was in the page when it first laid itself out. */
const placedAtMount: boolean[] = [];

let useAgentChatStore: typeof import("@/store/agentChat").useAgentChatStore;
let ASSISTANT_PANEL_KEY: typeof import("@/store/assistantPanel").ASSISTANT_PANEL_KEY;
let useAssistantPanelStore: typeof import("@/store/assistantPanel").useAssistantPanelStore;
let useEventStore: typeof import("@/store/events").useEventStore;
let useNodePeek: typeof import("@/store/nodePeek").useNodePeek;
let HomeView: typeof import("@/views/HomeView").HomeView;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key }));
  vi.doMock("@/store/home", () => ({
    useHomeStore: (selector: (s: { agentChatId: string | null }) => unknown) => selector(homeState),
  }));
  vi.doMock("@/components/pets/PetMark", () => ({
    PetMark: () => <span data-testid="pet-mark" />,
  }));
  vi.doMock("@/components/home/AssistantChat", async () => {
    const { useLayoutEffect, useRef } = await import("react");
    return {
      AssistantChat: () => {
        const ref = useRef<HTMLDivElement>(null);
        useLayoutEffect(() => {
          placedAtMount.push(document.body.contains(ref.current));
        }, []);
        return <div ref={ref} data-testid="assistant-chat" />;
      },
    };
  });
  vi.doMock("@/components/home/AssistantPanel", () => ({
    default: ({ onClose }: { onClose?: () => void }) => (
      <aside data-testid="assistant-panel">
        {onClose && (
          <button type="button" data-testid="assistant-panel-close" onClick={onClose}>
            close
          </button>
        )}
      </aside>
    ),
  }));
  vi.doMock("@/lib/newChat", () => ({ startNewTextChat: vi.fn() }));
  ({ useAgentChatStore } = await import("@/store/agentChat"));
  ({ ASSISTANT_PANEL_KEY, useAssistantPanelStore } = await import("@/store/assistantPanel"));
  ({ useEventStore } = await import("@/store/events"));
  ({ useNodePeek } = await import("@/store/nodePeek"));
  ({ HomeView } = await import("@/views/HomeView"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.doUnmock("@/store/home");
  vi.doUnmock("@/components/pets/PetMark");
  vi.doUnmock("@/components/home/AssistantChat");
  vi.doUnmock("@/components/home/AssistantPanel");
  vi.doUnmock("@/lib/newChat");
  vi.resetModules();
});

beforeEach(() => {
  localStorage.clear();
  homeState.agentChatId = null;
  useAssistantPanelStore.setState({ open: false });
  useEventStore.setState({ assistantName: "George" });
});

afterEach(cleanup);

describe("HomeView's conversation and the node window", () => {
  it("offers its conversation to the window: the element it is drawn in, and the way home", () => {
    render(<HomeView />);
    const chat = screen.getByTestId("assistant-chat");
    const column = screen.getByTestId("home-conversation-column");
    expect(column.contains(chat)).toBe(true);
    // The window can have this conversation: it is the one with the assistant.
    const lent = useNodePeek.getState().lender;
    expect(lent?.chat).toBe(useAgentChatStore);
    expect(lent?.home).toBe(column);
    expect(lent?.element.contains(chat)).toBe(true);

    // The window moves the element beside the node: the same drawing, elsewhere.
    const beside = document.body.appendChild(document.createElement("div"));
    act(() => void beside.appendChild(lent!.element));
    expect(screen.getAllByTestId("assistant-chat")).toEqual([chat]);
    expect(column.contains(chat)).toBe(false);
    beside.remove();
  });

  it("draws the conversation only once it is in the page, so it can open at its end", () => {
    placedAtMount.length = 0;
    render(<HomeView />);
    // Laid out in an element outside the page, the conversation has no height:
    // its move to the end goes nowhere and it opens at the first message.
    expect(placedAtMount).toEqual([true]);
  });

  it("has the conversation back and stops offering it once the page is gone", () => {
    const view = render(<HomeView />);
    const lent = useNodePeek.getState().lender!;
    const beside = document.body.appendChild(document.createElement("div"));
    beside.appendChild(lent.element);
    view.unmount();
    expect(useNodePeek.getState().lender).toBeNull();
    // Nothing of it is left standing in a window that no longer has a page behind it.
    expect(beside.childElementCount).toBe(0);
    expect(document.querySelector('[data-testid="home-conversation"]')).toBeNull();
    beside.remove();
  });
});

describe("HomeView assistant panel", () => {
  it("starts closed with the top-center pet badge, opens on click, and closes from the panel or badge", async () => {
    render(<HomeView />);
    expect(screen.queryByTestId("assistant-panel")).toBeNull();
    expect(screen.queryByTestId("assistant-panel-frame")).toBeNull();

    const badge = screen.getByTestId("assistant-pet-toggle");
    expect(badge.getAttribute("aria-expanded")).toBe("false");
    expect(badge.getAttribute("aria-controls")).toBe("assistant-panel");

    fireEvent.click(badge);
    expect(await screen.findByTestId("assistant-panel")).toBeTruthy();
    expect(screen.getByTestId("assistant-panel-frame").id).toBe("assistant-panel");
    expect(badge.getAttribute("aria-expanded")).toBe("true");
    expect(localStorage.getItem(ASSISTANT_PANEL_KEY)).toBe("true");
    expect(screen.getByTestId("assistant-chat")).toBeTruthy();
    expect(useNodePeek.getState().lender?.element).toBe(screen.getByTestId("home-conversation"));

    fireEvent.click(screen.getByTestId("assistant-panel-close"));
    expect(screen.queryByTestId("assistant-panel")).toBeNull();
    expect(screen.queryByTestId("assistant-panel-frame")).toBeNull();
    expect(badge.getAttribute("aria-expanded")).toBe("false");
    expect(localStorage.getItem(ASSISTANT_PANEL_KEY)).toBe("false");
  });

  it("hides both the pet badge and side panel outside the Dodaios conversation", () => {
    homeState.agentChatId = "agent-1";
    useAssistantPanelStore.setState({ open: true });
    render(<HomeView />);
    expect(screen.queryByTestId("assistant-pet-toggle")).toBeNull();
    expect(screen.queryByTestId("assistant-panel")).toBeNull();
    expect(screen.queryByTestId("assistant-panel-frame")).toBeNull();
  });

  it("has no activity panel and no button to open one", async () => {
    useAssistantPanelStore.setState({ open: true });
    render(<HomeView />);
    await screen.findByTestId("assistant-panel");
    expect(screen.queryByTestId("lead-activity-open")).toBeNull();
    expect(screen.queryByTestId("lead-activity")).toBeNull();
  });
});
