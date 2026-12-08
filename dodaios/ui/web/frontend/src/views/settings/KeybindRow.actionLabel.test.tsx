import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const labels: Record<string, string> = {
  "settings_view.keybinds.validation.collision": "{combo} is already used by {action}",
  "settings_view.keybinds.hangup_label": "End call",
};

let KeybindRow: typeof import("./KeybindRow").KeybindRow;
let validationText: typeof import("./KeybindRow").validationText;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => labels[key] ?? key }));
  ({ KeybindRow, validationText } = await import("./KeybindRow"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ available: false })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("client-side shortcut labels", () => {
  it("uses the caller label for collisions and occupied keys on the keyboard", () => {
    const onSave = vi.fn();
    const keybinds = { call: "ctrl+space", quick_switch: "ctrl+space" };
    render(<KeybindRow action="call" label="Start call" loading={false} onSave={onSave}
      actionLabel={(action) => action === "quick_switch" ? "Quick switch" : undefined}
      config={{ keybinds, defaults: {}, suggestions: [], restart_required: false }} />);
    const msg = screen.getByTestId("keybind-validation-call").textContent ?? "";
    expect(msg).toContain("Quick switch");
    expect(msg).not.toContain("quick_switch");
    fireEvent.click(screen.getByTestId("combo-field-call"));
    expect(screen.getByLabelText("Space").getAttribute("title")).toContain("Quick switch");
    expect(onSave).not.toHaveBeenCalled();
  });

  it("keeps translated backend labels and unknown action IDs when the callback has no label", () => {
    const t = (key: string) => labels[key] ?? key;
    const actionLabel = () => undefined;
    expect(validationText({ status: "error", reason: "collision", cautions: [], conflict: { action: "hangup", combo: "f8" } }, t, actionLabel))
      .toBe("F8 is already used by End call");
    expect(validationText({ status: "error", reason: "collision", cautions: [], conflict: { action: "future_action", combo: "f9" } }, t, actionLabel))
      .toBe("F9 is already used by future_action");
  });
});
