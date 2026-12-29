import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEventStore } from "@/store/events";
const openExternalUrl = vi.fn().mockResolvedValue(true);
vi.mock("@/lib/openExternal", () => ({ openExternalUrl: (url: string) => openExternalUrl(url) }));

import { CloudMark, ForkedBadge, StartedByBadge } from "./StartedByBadge";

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

  it("tells a thread another coding agent opened from one of Dodaios' own", () => {
    render(<StartedByBadge startedBy="thread:41dd6eaef5e647f8" testId="badge" />);
    expect(screen.getByTestId("badge").getAttribute("aria-label")).toBe("Started by another coding agent");
  });
});

describe("the forked mark on a thread's logo", () => {
  it("names the source thread when known and falls back cleanly otherwise", () => {
    const { rerender } = render(<ForkedBadge sourceTitle="Fix login" testId="fork" />);
    const named = screen.getByTestId("fork");
    expect(named.getAttribute("aria-label")).toBe("Forked from Fix login");
    expect(named.getAttribute("title")).toBe("Forked from Fix login");
    expect(named.className).toContain("-bottom-1");
    expect(named.querySelector("svg")).not.toBeNull();

    rerender(<ForkedBadge secondary testId="fork" />);
    const plain = screen.getByTestId("fork");
    expect(plain.getAttribute("aria-label")).toBe("Forked chat");
    expect(plain.className).toContain("-top-1");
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
    expect(badge.tagName).toBe("SPAN");
  });

  it("opens the session in its cloud's web app, in the real browser, and not the thread", () => {
    const rowClick = vi.fn();
    render(<div onClick={rowClick}>
      <CloudMark testId="cloud" href="https://claude.ai/code/session_01ABC" cloudLabel="Claude Cloud" />
    </div>);
    const link = screen.getByTestId("cloud");
    expect(link.tagName).toBe("A");
    expect(link.getAttribute("href")).toBe("https://claude.ai/code/session_01ABC");
    expect(link.getAttribute("title")).toBe("Open in Claude Cloud");
    fireEvent.click(link);
    expect(openExternalUrl).toHaveBeenCalledWith("https://claude.ai/code/session_01ABC");
    expect(rowClick).not.toHaveBeenCalled();
  });
});
