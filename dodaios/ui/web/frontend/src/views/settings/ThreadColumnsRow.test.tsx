import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { DEFAULT_THREAD_COLUMNS, THREAD_COLUMN_LIMITS, useIdeThreadsStore } from "@/store/ideThreads";
import { ThreadColumnsRow } from "./ThreadColumnsRow";

beforeEach(() => {
  localStorage.clear();
  useIdeThreadsStore.setState({ maxColumns: DEFAULT_THREAD_COLUMNS });
});
afterEach(cleanup);

describe("the split thread columns setting", () => {
  it("offers every limit, marks the current one and applies another at once", () => {
    render(<ThreadColumnsRow />);
    const marked = () => screen.getAllByRole("radio").filter((radio) => radio.getAttribute("aria-checked") === "true").map((radio) => radio.textContent);
    expect(screen.getAllByRole("radio").map((radio) => Number(radio.textContent))).toEqual([...THREAD_COLUMN_LIMITS]);
    expect(marked()).toEqual(["4"]);
    fireEvent.click(screen.getByRole("radio", { name: "6" }));
    expect(marked()).toEqual(["6"]);
    expect(useIdeThreadsStore.getState().maxColumns).toBe(6);
  });
});
