import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

let AssistantPetBadge: typeof import("@/components/home/AssistantPetBadge").AssistantPetBadge;
let useI18nStore: typeof import("@/i18n").useI18nStore;
let ASSISTANT_PANEL_KEY: typeof import("@/store/assistantPanel").ASSISTANT_PANEL_KEY;
let useAssistantPanelStore: typeof import("@/store/assistantPanel").useAssistantPanelStore;
let useEventStore: typeof import("@/store/events").useEventStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/components/pets/PetMark", () => ({
    PetMark: ({ size, reactive }: { size: number; reactive?: boolean }) => (
      <span data-testid="pet-mark" data-size={size} data-reactive={String(Boolean(reactive))} />
    ),
  }));
  ({ AssistantPetBadge } = await import("@/components/home/AssistantPetBadge"));
  ({ useI18nStore } = await import("@/i18n"));
  ({ ASSISTANT_PANEL_KEY, useAssistantPanelStore } = await import("@/store/assistantPanel"));
  ({ useEventStore } = await import("@/store/events"));
});

afterAll(() => {
  vi.doUnmock("@/components/pets/PetMark");
  vi.resetModules();
});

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
