import { beforeEach, describe, expect, it } from "vitest";

import {
  ASSISTANT_PANEL_KEY,
  readAssistantPanelOpen,
  useAssistantPanelStore,
} from "./assistantPanel";

beforeEach(() => {
  localStorage.clear();
  useAssistantPanelStore.setState({ open: readAssistantPanelOpen() });
});

describe("useAssistantPanelStore", () => {
  it("defaults to open when no preference is stored", () => {
    expect(readAssistantPanelOpen()).toBe(true);
    expect(useAssistantPanelStore.getState().open).toBe(true);
  });

  it("toggles closed and open again while persisting the choice", () => {
    useAssistantPanelStore.getState().toggle();
    expect(useAssistantPanelStore.getState().open).toBe(false);
    expect(localStorage.getItem(ASSISTANT_PANEL_KEY)).toBe("false");
    expect(readAssistantPanelOpen()).toBe(false);

    useAssistantPanelStore.getState().toggle();
    expect(useAssistantPanelStore.getState().open).toBe(true);
    expect(localStorage.getItem(ASSISTANT_PANEL_KEY)).toBe("true");
    expect(readAssistantPanelOpen()).toBe(true);
  });
});
