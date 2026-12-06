import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { WinterComposerHat } from "@/components/designs/WinterComposerHat";
import type { Design } from "@/lib/designs/designsApi";
import { useDesignsStore } from "@/store/designs";

function makeDesign(id: string): Design {
  return {
    id,
    name: id,
    description: "",
    builtin: true,
    dark: { background: "#08111c", foreground: "#edf5fc", accent: "#7cc7ff" },
    light: { background: "#f2f7fc", foreground: "#0f2236", accent: "#1868b8" },
    background: { style: "snow", colors: ["#eef7ff"], speed: "slow", strength: 0.65 },
    created_at: 0,
    updated_at: 0,
  };
}

beforeEach(() => {
  useDesignsStore.setState({ loaded: true, active: "standard", designs: [], current: null });
});

afterEach(() => {
  cleanup();
});

describe("WinterComposerHat", () => {
  it("renders only when the Winter design is active unless forced", () => {
    const { container, rerender } = render(<WinterComposerHat />);
    expect(container.firstChild).toBeNull();

    act(() => {
      useDesignsStore.setState({ active: "deep-sea", current: makeDesign("deep-sea") });
    });
    expect(container.firstChild).toBeNull();

    act(() => {
      useDesignsStore.setState({ active: "winter", current: makeDesign("winter") });
    });
    const hat = screen.getByTestId("winter-composer-hat");
    expect(hat.getAttribute("aria-hidden")).toBe("true");
    expect(hat.getAttribute("data-size")).toBe("md");
    expect(hat.querySelector("svg")).not.toBeNull();
    const ice = screen.getByTestId("winter-composer-ice");
    expect(ice.getAttribute("aria-hidden")).toBe("true");

    act(() => {
      useDesignsStore.setState({ active: "standard", current: null });
    });
    rerender(<WinterComposerHat size="xs" force />);
    expect(screen.getByTestId("winter-composer-hat").getAttribute("data-size")).toBe("xs");
    expect(screen.queryByTestId("winter-composer-ice")).toBeNull();
  });

  it("assigns distinct SVG gradient ids across multiple simultaneous instances", () => {
    useDesignsStore.setState({ active: "winter", current: makeDesign("winter") });
    render(
      <div>
        <WinterComposerHat />
        <WinterComposerHat size="sm" />
      </div>,
    );
    const hats = screen.getAllByTestId("winter-composer-hat");
    const ices = screen.getAllByTestId("winter-composer-ice");
    expect(hats).toHaveLength(2);
    expect(ices).toHaveLength(2);
    const idsA = [...hats[0].querySelectorAll("[id]"), ...ices[0].querySelectorAll("[id]")].map((el) => el.id);
    const idsB = [...hats[1].querySelectorAll("[id]"), ...ices[1].querySelectorAll("[id]")].map((el) => el.id);
    expect(idsA.length).toBeGreaterThan(0);
    expect(idsA.some((id) => idsB.includes(id))).toBe(false);
  });
});
