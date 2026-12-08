import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { IdeLayoutSwitch } from "./IdeLayoutSwitch";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

beforeEach(() => {
  useEventStore.setState({ activeSection: "agentic-ide" });
  useIdeThreadsStore.setState({ layout: "threads" });
});
afterEach(cleanup);

describe("IdeLayoutSwitch", () => {
  it("shows Chat and Grid and switches both layout and section", () => {
    render(<IdeLayoutSwitch />);
    const chat = screen.getByTestId("ide-layout-threads");
    const grid = screen.getByTestId("ide-layout-grid");

    expect(chat.getAttribute("aria-checked")).toBe("true");
    expect(grid.getAttribute("aria-checked")).toBe("false");

    fireEvent.click(grid);
    expect(useIdeThreadsStore.getState().layout).toBe("grid");
    expect(useEventStore.getState().activeSection).toBe("agentic-ide-classic");
    expect(grid.getAttribute("aria-checked")).toBe("true");

    fireEvent.click(chat);
    expect(useIdeThreadsStore.getState().layout).toBe("threads");
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    expect(chat.getAttribute("aria-checked")).toBe("true");
  });
});
