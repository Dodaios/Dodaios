import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useEventStore } from "@/store/events";
import { CloudMark, StartedByBadge } from "./StartedByBadge";

afterEach(cleanup);

describe("the started-by mark on a thread's logo", () => {
  it("names Dodaios by the assistant's own name", () => {
    useEventStore.setState({ assistantName: "Nova" });
    render(<StartedByBadge startedBy="jarvis" testId="badge" />);
    const badge = screen.getByTestId("badge");
    expect(badge.getAttribute("aria-label")).toBe("Started by Nova");
    expect(badge.getAttribute("title")).toBe("Started by Nova");
    expect(badge.querySelector("path")?.getAttribute("d")).toBeTruthy();
  });

  it("says another Dodaios agent opened it when the lead did not", () => {
    render(<StartedByBadge startedBy="scout" testId="badge" />);
    expect(screen.getByTestId("badge").getAttribute("aria-label")).toBe("Started by a Dodaios agent");
  });
});

describe("the cloud mark at the right of a thread row", () => {
  it("says the thread runs in its provider's cloud, as a plain outline beside the row's other marks", () => {
    render(<CloudMark testId="cloud" />);
    const badge = screen.getByTestId("cloud");
    expect(badge.getAttribute("aria-label")).toBe("Runs in the provider's cloud");
    expect(badge.getAttribute("title")).toBe("Runs in the provider's cloud");
    // Not a badge pinned to the logo's corner any more.
    expect(badge.className).not.toContain("absolute");
    expect(badge.querySelector("svg")).not.toBeNull();
  });
});
