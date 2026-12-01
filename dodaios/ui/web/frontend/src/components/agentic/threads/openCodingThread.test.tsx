import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { useEventStore, type SectionId } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { GRID_SECTION, openCodingThread, showCodingGrid, showCodingThreads, useGridSectionLayout } from "./openCodingThread";

function Shell() {
  useGridSectionLayout();
  return null;
}

beforeEach(() => {
  localStorage.clear();
  useEventStore.setState({ activeSection: "chats" });
  useIdeThreadsStore.setState({ layout: "threads", selection: { projectId: "", sessionId: null }, split: [], mainAt: 0 });
});

afterEach(() => {
  cleanup();
  useEventStore.setState({ activeSection: "chats" });
});

describe("what the sidebar opens shows in the main area", () => {
  it("brings the thread view on screen from any page, and leaves it alone when it is there", () => {
    for (const from of ["chats", "visualization", "marketplace"] as SectionId[]) {
      useEventStore.setState({ activeSection: from });
      useIdeThreadsStore.setState({ layout: "grid" });
      showCodingThreads();
      expect(useEventStore.getState().activeSection, from).toBe("agentic-ide");
      expect(useIdeThreadsStore.getState().layout, from).toBe("threads");
    }
    // An older id of the same view is as good: nothing moves.
    useEventStore.setState({ activeSection: "chat-workspace" });
    showCodingThreads();
    expect(useEventStore.getState().activeSection).toBe("chat-workspace");
  });

  it("opens a named thread: a card in the assistant's conversation leads to the thread without leaving the shell", () => {
    openCodingThread("s9");
    expect(useIdeThreadsStore.getState().selection).toEqual({ projectId: "", sessionId: "s9" });
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    // Nothing to open, nothing moves.
    useEventStore.setState({ activeSection: "chats" });
    openCodingThread("");
    expect(useEventStore.getState().activeSection).toBe("chats");
  });

  it("shows the terminal grid under its own id, so a reload comes back to the grid", () => {
    showCodingGrid();
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
    expect(useEventStore.getState().activeSection).toBe(GRID_SECTION);
    // A thread opened from there leaves the grid's id, so a reload comes back to the thread.
    showCodingThreads();
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  });
});

describe("a window that lands on the grid's own id", () => {
  it("shows the grid: an older link, a reload on the grid, the voice command", () => {
    useEventStore.setState({ activeSection: GRID_SECTION });
    render(<Shell />);
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
  });

  it("follows the id when it arrives later, and reads nothing into the plain coding id", () => {
    render(<Shell />);
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    act(() => useEventStore.setState({ activeSection: GRID_SECTION }));
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
    // A jump to a pane sets the grid while the plain id is on screen; the id changes none of it.
    act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
  });
});
