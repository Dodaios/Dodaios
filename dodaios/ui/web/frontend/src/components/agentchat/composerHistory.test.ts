import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  ComposerHistoryNavigator,
  canNavigateHistoryDown,
  canNavigateHistoryUp,
  clearSentHistory,
  getSentHistory,
  recordSentMessage,
} from "./composerHistory";

describe("composerHistory Up/Down navigation", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it("navigates up through sent messages and restores the in-progress draft when returning down", () => {
    const nav = new ComposerHistoryNavigator(["first prompt", "second prompt", "third prompt"]);

    expect(nav.navigateUp("draft in progress")).toBe("third prompt");
    expect(nav.isNavigating).toBe(true);
    expect(nav.navigateUp("ignored while navigating")).toBe("second prompt");
    expect(nav.navigateUp("ignored")).toBe("first prompt");
    // Clamps at oldest entry
    expect(nav.navigateUp("ignored")).toBe("first prompt");

    expect(nav.navigateDown()).toBe("second prompt");
    expect(nav.navigateDown()).toBe("third prompt");
    // Restores the exact in-progress draft when stepping past newest
    expect(nav.navigateDown()).toBe("draft in progress");
    expect(nav.isNavigating).toBe(false);
    expect(nav.navigateDown()).toBeNull();
  });

  it("returns null when history is empty", () => {
    const nav = new ComposerHistoryNavigator();
    expect(nav.navigateUp("typing")).toBeNull();
    expect(nav.navigateDown()).toBeNull();
  });

  it("persists per-thread history and deduplicates consecutive identical entries", () => {
    recordSentMessage("thread-a", "run tests");
    recordSentMessage("thread-a", "run tests");
    recordSentMessage("thread-a", "build bundle");

    expect(getSentHistory("thread-a")).toEqual(["run tests", "build bundle"]);

    const nav = new ComposerHistoryNavigator([], "thread-a");
    expect(nav.size).toBe(2);
    expect(nav.navigateUp("")).toBe("build bundle");

    clearSentHistory("thread-a");
    expect(getSentHistory("thread-a")).toEqual([]);
  });

  it("only allows Up on the first line and Down on the last line of multiline text", () => {
    const multi = "line one\nline two\nline three";
    expect(canNavigateHistoryUp(multi, 0)).toBe(true);
    expect(canNavigateHistoryUp(multi, 8)).toBe(true);
    expect(canNavigateHistoryUp(multi, 10)).toBe(false);

    expect(canNavigateHistoryDown(multi, 0)).toBe(false);
    expect(canNavigateHistoryDown(multi, multi.length - 3)).toBe(true);
    expect(canNavigateHistoryDown(multi, multi.length)).toBe(true);
  });
});
