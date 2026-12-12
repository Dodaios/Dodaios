import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { SectionNavButtons } from "./SectionNavButtons";
import { resetSectionHistory } from "@/hooks/useSectionHistory";
import { useEventStore } from "@/store/events";
import { useNavSidebarStore } from "@/store/navSidebar";

function backButton(): HTMLButtonElement {
  return screen.getByTestId("section-nav-back") as HTMLButtonElement;
}

function forwardButton(): HTMLButtonElement {
  return screen.getByTestId("section-nav-forward") as HTMLButtonElement;
}

beforeEach(() => {
  resetSectionHistory();
  useEventStore.setState({ activeSection: "chats", solo: false });
});

afterEach(() => cleanup());

describe("SectionNavButtons", () => {
  it("renders the sidebar's button, back and forward, and no house: that stands on the rail", () => {
    render(<SectionNavButtons />);

    expect(screen.getByTestId("section-nav-buttons")).toBeTruthy();
    expect(backButton()).toBeTruthy();
    expect(forwardButton()).toBeTruthy();
    expect(screen.getByTestId("section-nav-sidebar")).toBeTruthy();
    expect(screen.queryByTestId("section-nav-home")).toBeNull();
  });

  it("folds the sidebar's list away and brings it back, however it was folded", () => {
    useNavSidebarStore.setState({ collapsed: false, narrow: false, widenNonce: 0 });
    useEventStore.setState({ activeSection: "agentic-ide" });
    render(<SectionNavButtons />);
    const button = () => screen.getByTestId("section-nav-sidebar");
    expect(button().getAttribute("aria-label")).toBe("Hide sidebar");
    fireEvent.click(button());
    expect(useNavSidebarStore.getState().collapsed).toBe(true);
    expect(button().getAttribute("aria-label")).toBe("Show sidebar");
    fireEvent.click(button());
    expect(useNavSidebarStore.getState()).toMatchObject({ collapsed: false, widenNonce: 0 });

    // Dragged shut, the stored width is too small to show a list: the designed one is asked for.
    act(() => useNavSidebarStore.setState({ narrow: true }));
    expect(button().getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(button());
    expect(useNavSidebarStore.getState()).toMatchObject({ collapsed: false, widenNonce: 1 });
    act(() => useNavSidebarStore.setState({ collapsed: false, narrow: false, widenNonce: 0 }));
  });

  it("starts with both directions disabled and honest tooltips", () => {
    render(<SectionNavButtons />);

    expect(backButton().disabled).toBe(true);
    expect(forwardButton().disabled).toBe(true);
    // WHAT the tooltip says is the locale's business; that each button names
    // itself is not — a forward button that cannot explain itself (including
    // while disabled) teaches nothing.
    for (const button of [backButton(), forwardButton()]) {
      expect(button.getAttribute("aria-label")).toBeTruthy();
      expect(button.getAttribute("title")).toBe(button.getAttribute("aria-label"));
    }
  });

  it.each(["memory", "agentic-ide", "profile"] as const)("leaves a freshly opened %s section for the front page", (section) => {
    useEventStore.setState({ activeSection: section });
    render(<SectionNavButtons />);

    expect(backButton().disabled).toBe(false);
    fireEvent.click(backButton());
    expect(useEventStore.getState().activeSection).toBe("chats");
  });

  it("is Home in a section that fills the window, which has no sidebar", () => {
    useNavSidebarStore.setState({ collapsed: true, narrow: false, widenNonce: 0 });
    useEventStore.setState({ activeSection: "docs" });
    render(<SectionNavButtons />);
    expect(screen.queryByTestId("section-nav-sidebar")).toBeNull();

    const home = screen.getByTestId("section-nav-home") as HTMLButtonElement;
    expect(home.disabled).toBe(false);
    expect(home.getAttribute("title")).toBe(home.getAttribute("aria-label"));
    fireEvent.click(home);
    expect(useEventStore.getState().activeSection).toBe("chats");
    expect(useNavSidebarStore.getState().collapsed).toBe(false);
  });

  it.each(["settings", "profile"] as const)(
    "is Home in full-window overlay section %s so the sidebar cannot be collapsed behind it",
    (section) => {
      useNavSidebarStore.setState({ collapsed: false, narrow: false, widenNonce: 0 });
      useEventStore.setState({ activeSection: section });
      render(<SectionNavButtons />);
      expect(screen.queryByTestId("section-nav-sidebar")).toBeNull();
      const home = screen.getByTestId("section-nav-home") as HTMLButtonElement;
      expect(home.disabled).toBe(false);
      fireEvent.click(home);
      expect(useEventStore.getState().activeSection).toBe("chats");
      expect(useNavSidebarStore.getState().collapsed).toBe(false);
    },
  );

  it.each(["plugins", "mcps", "skills"] as const)(
    "keeps the sidebar toggle on %s and toggles the Extensions sidebar without touching the chat sidebar",
    (section) => {
      useNavSidebarStore.setState({
        collapsed: false,
        narrow: false,
        widenNonce: 0,
        extensionsCollapsed: false,
      });
      useEventStore.setState({ activeSection: section });
      render(<SectionNavButtons />);
      expect(screen.queryByTestId("section-nav-home")).toBeNull();
      const button = screen.getByTestId("section-nav-sidebar");
      expect(button.getAttribute("aria-expanded")).toBe("true");
      fireEvent.click(button);
      expect(useNavSidebarStore.getState().extensionsCollapsed).toBe(true);
      expect(useNavSidebarStore.getState().collapsed).toBe(false);
      expect(button.getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(button);
      expect(useNavSidebarStore.getState().extensionsCollapsed).toBe(false);
    },
  );

  it("walks back to the last visited section on every section", () => {
    render(<SectionNavButtons />);

    // The history is section-driven, not view-driven: whatever put the voice
    // section on screen (sidebar, voice command, deck jump) lands here too.
    act(() => useEventStore.getState().setActiveSection("profile"));
    act(() => useEventStore.getState().setActiveSection("dictation"));

    expect(backButton().disabled).toBe(false);
    fireEvent.click(backButton());
    expect(useEventStore.getState().activeSection).toBe("profile");
  });

  it("leaves Settings in one click after switching tabs and reopens the last tab on forward", () => {
    useEventStore.setState({ activeSection: "dictation" });
    render(<SectionNavButtons />);

    act(() => useEventStore.getState().setActiveSection("profile"));
    act(() => useEventStore.getState().setActiveSection("languages"));
    act(() => useEventStore.getState().setActiveSection("costs"));

    fireEvent.click(backButton());
    expect(useEventStore.getState().activeSection).toBe("dictation");

    fireEvent.click(forwardButton());
    expect(useEventStore.getState().activeSection).toBe("costs");
  });

  it("leaves Extensions in one click after switching tabs and reopens the last tab on forward", () => {
    useEventStore.setState({ activeSection: "dictation" });
    render(<SectionNavButtons />);

    act(() => useEventStore.getState().setActiveSection("plugins"));
    act(() => useEventStore.getState().setActiveSection("mcps"));
    act(() => useEventStore.getState().setActiveSection("skills"));

    fireEvent.click(backButton());
    expect(useEventStore.getState().activeSection).toBe("dictation");

    fireEvent.click(forwardButton());
    expect(useEventStore.getState().activeSection).toBe("skills");
  });

  it("enables forward only after going back, and only for visited sections", () => {
    render(<SectionNavButtons />);

    act(() => useEventStore.getState().setActiveSection("profile"));
    act(() => useEventStore.getState().setActiveSection("dictation"));

    expect(forwardButton().disabled).toBe(true);

    fireEvent.click(backButton());
    expect(forwardButton().disabled).toBe(false);

    fireEvent.click(forwardButton());
    expect(useEventStore.getState().activeSection).toBe("dictation");
    expect(forwardButton().disabled).toBe(true);
  });

  it("stays out of a detached solo window", () => {
    useEventStore.setState({ solo: true });
    render(<SectionNavButtons />);

    // A solo window is pinned to its one view: back/forward would walk an
    // audience of one, and there is no sidebar to toggle.
    expect(screen.queryByTestId("section-nav-buttons")).toBeNull();
  });
});
