import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/pets/PetMark", () => ({
  PetMark: ({ size, reactive }: { size: number; reactive?: boolean }) => (
    <span data-testid="pet-mark" data-size={size} data-reactive={String(Boolean(reactive))} />
  ),
}));

import { AssistantPetBadge } from "@/components/home/AssistantPetBadge";
import { useI18nStore } from "@/i18n";
import { ASSISTANT_PANEL_KEY, useAssistantPanelStore } from "@/store/assistantPanel";
import { useEventStore } from "@/store/events";

beforeEach(() => {
  localStorage.clear();
  useI18nStore.getState().setUi("en", { push: false });
  useAssistantPanelStore.setState({ open: false });
  useEventStore.setState({ assistantName: "George" });
});

afterEach(cleanup);

describe("AssistantPetBadge", () => {
  it("renders the active pet with the assistant name pill and toggles the side tab", () => {
    render(<AssistantPetBadge />);
    const toggle = screen.getByTestId("assistant-pet-toggle");
    expect(screen.getByTestId("pet-mark").getAttribute("data-size")).toBe("48");
    expect(screen.getByTestId("pet-mark").getAttribute("data-reactive")).toBe("true");
    expect(screen.getByTestId("assistant-pet-name").textContent).toBe("George");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.getAttribute("aria-controls")).toBe("assistant-panel");

    fireEvent.click(toggle);
    expect(useAssistantPanelStore.getState().open).toBe(true);
    expect(localStorage.getItem(ASSISTANT_PANEL_KEY)).toBe("true");
    expect(toggle.getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(toggle);
    expect(useAssistantPanelStore.getState().open).toBe(false);
    expect(localStorage.getItem(ASSISTANT_PANEL_KEY)).toBe("false");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("falls back to the product name when the assistant has no custom name", () => {
    useEventStore.setState({ assistantName: "Assistant" });
    render(<AssistantPetBadge />);
    expect(screen.getByTestId("assistant-pet-name").textContent).toBe("Dodaios");
  });
});
