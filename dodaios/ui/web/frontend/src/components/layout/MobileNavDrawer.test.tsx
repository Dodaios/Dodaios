import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/layout/Sidebar", () => ({
  Sidebar: ({ mobile }: { mobile?: boolean }) => (
    <aside data-testid="mock-sidebar" data-mobile={mobile ? "true" : "false"}>
      <button type="button" aria-expanded="false">Toggle group</button>
      <button type="button">Open Chats</button>
    </aside>
  ),
}));

import { MobileNavDrawer } from "./MobileNavDrawer";
import { TopBar } from "./TopBar";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("MobileNavDrawer", () => {
  it("renders nothing when closed and opens a modal drawer with mobile Sidebar when open", () => {
    const { rerender } = render(<MobileNavDrawer open={false} onClose={vi.fn()} />);
    expect(screen.queryByTestId("mobile-navigation-overlay")).toBeNull();

    rerender(<MobileNavDrawer open onClose={vi.fn()} />);
    expect(screen.getByTestId("mobile-navigation-overlay")).toBeTruthy();
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByTestId("mock-sidebar").dataset.mobile).toBe("true");
  });

  it("closes on Escape, scrim click, close button, and nav button (but not aria-expanded toggles)", () => {
    const onClose = vi.fn();
    render(<MobileNavDrawer open onClose={onClose} />);

    fireEvent.click(screen.getByText("Toggle group"));
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText("Open Chats"));
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId("mobile-navigation-scrim"));
    expect(onClose).toHaveBeenCalledTimes(2);

    fireEvent.click(screen.getByTestId("mobile-navigation-close"));
    expect(onClose).toHaveBeenCalledTimes(3);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(4);
  });

  it("renders a mobile menu button in TopBar when onOpenNavigation is provided", () => {
    const onOpen = vi.fn();
    const { rerender } = render(<TopBar />);
    expect(screen.queryByTestId("topbar-mobile-menu")).toBeNull();

    rerender(<TopBar onOpenNavigation={onOpen} />);
    const button = screen.getByTestId("topbar-mobile-menu");
    expect(button.getAttribute("aria-haspopup")).toBe("dialog");
    fireEvent.click(button);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("guards restart in the mobile drawer behind a two-tap confirmation without closing the drawer", async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }) as Response);
    vi.stubGlobal("fetch", fetchMock);
    try {
      const onClose = vi.fn();
      render(<MobileNavDrawer open onClose={onClose} />);
      const restartBtn = screen.getByTestId("mobile-navigation-restart");

      expect(restartBtn.dataset.armed).toBe("false");
      fireEvent.click(restartBtn);
      expect(restartBtn.dataset.armed).toBe("true");
      expect(onClose).not.toHaveBeenCalled();
      expect(fetchMock).not.toHaveBeenCalled();

      fireEvent.click(restartBtn);
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock).toHaveBeenCalledWith("/api/settings/restart-app", { method: "POST" });
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
