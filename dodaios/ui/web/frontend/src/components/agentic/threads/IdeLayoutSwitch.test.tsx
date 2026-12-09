import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IdeLayoutSwitch } from "./IdeLayoutSwitch";
import { GRID_SECTION } from "./openCodingThread";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

const reportIdeView = vi.hoisted(() => vi.fn(() => Promise.resolve()));
vi.mock("@/lib/ideViewApi", () => ({ reportIdeView }));

beforeEach(() => {
  reportIdeView.mockClear();
  useIdeThreadsStore.setState({ layout: "threads" });
  useEventStore.setState({ activeSection: "agentic-ide" });
});

afterEach(cleanup);

describe("IdeLayoutSwitch", () => {
  it("shows Chat selected by default and switches to Grid on click", () => {
    render(<IdeLayoutSwitch />);
    const chat = screen.getByTestId("ide-layout-threads");
    const grid = screen.getByTestId("ide-layout-grid");

    expect(chat.getAttribute("aria-checked")).toBe("true");
    expect(grid.getAttribute("aria-checked")).toBe("false");

    fireEvent.click(grid);
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
    expect(useEventStore.getState().activeSection).toBe(GRID_SECTION);
    expect(grid.getAttribute("aria-checked")).toBe("true");
    expect(chat.getAttribute("aria-checked")).toBe("false");
    expect(reportIdeView).toHaveBeenCalledWith("grid", true);

    fireEvent.click(chat);
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    expect(chat.getAttribute("aria-checked")).toBe("true");
    expect(reportIdeView).toHaveBeenCalledWith("chat", true);
  });

  it("navigates into the IDE from another page when switching to Grid", () => {
    useEventStore.setState({ activeSection: "chats" });
    render(<IdeLayoutSwitch />);
    fireEvent.click(screen.getByTestId("ide-layout-grid"));
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
    expect(useEventStore.getState().activeSection).toBe(GRID_SECTION);
    expect(reportIdeView).toHaveBeenCalledWith("grid", true);
  });
});
