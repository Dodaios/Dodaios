import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { CallAurora } from "@/components/home/CallAurora";

describe("CallAurora (fluid docked voice call light)", () => {
  afterEach(() => {
    cleanup();
  });

  it("falls back to four cool-spectrum CSS light lobes where WebGL is unavailable", () => {
    render(<CallAurora active state="speaking" />);
    const aurora = screen.getByTestId("call-aurora");
    expect(aurora.getAttribute("data-renderer")).toBe("css");
    expect(aurora.getAttribute("data-state")).toBe("speaking");
    expect(aurora.hasAttribute("aria-hidden")).toBe(true);
    expect(aurora.children).toHaveLength(4);
    const backgrounds = Array.from(aurora.children).map((el) => (el as HTMLElement).style.background);
    expect(backgrounds.some((bg) => bg.includes("--call-aurora-sapphire-rgb"))).toBe(true);
    expect(backgrounds.some((bg) => bg.includes("--call-aurora-mint-rgb"))).toBe(true);
  });

  it("hides the light lobes cleanly once no call is active", () => {
    render(<CallAurora active={false} state="idle" />);
    for (const lobe of Array.from(screen.getByTestId("call-aurora").children) as HTMLElement[]) {
      expect(lobe.style.opacity).toBe("0");
    }
  });
});
