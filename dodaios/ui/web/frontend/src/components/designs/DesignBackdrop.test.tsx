import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { DesignBackdrop } from "@/components/designs/DesignBackdrop";
import type { DesignBackground } from "@/lib/designs/designsApi";

const SNOW_BG: DesignBackground = {
  style: "snow",
  colors: ["#eef7ff", "#c5e4ff", "#9cd0ff"],
  speed: "slow",
  strength: 0.65,
};

afterEach(() => {
  cleanup();
});

describe("DesignBackdrop", () => {
  it("renders three parallax snow layers with radial-gradient flakes in dark and light modes", () => {
    const { rerender } = render(<DesignBackdrop background={SNOW_BG} dark />);
    const root = screen.getByTestId("design-backdrop");
    expect(root.getAttribute("data-style")).toBe("snow");
    expect(root.style.mixBlendMode).toBe("screen");
    expect(root.style.opacity).toBe("0.65");
    expect(root.style.getPropertyValue("--design-speed")).toBe("1");

    const layers = root.querySelectorAll("span.design-snow");
    expect(layers).toHaveLength(3);
    for (const layer of layers) {
      const image = (layer as HTMLElement).style.backgroundImage;
      expect(image).toContain("radial-gradient(");
      // Dark snow stays luminous (>= 78% lightness).
      const lightnessMatches = [...image.matchAll(/hsl\([\d.]+ [\d.]+% ([\d.]+)%/g)];
      expect(lightnessMatches.length).toBeGreaterThan(0);
      for (const match of lightnessMatches) {
        expect(Number(match[1])).toBeGreaterThanOrEqual(78);
      }
    }

    rerender(<DesignBackdrop background={{ ...SNOW_BG, speed: "fast" }} dark={false} contained still />);
    const lightRoot = screen.getByTestId("design-backdrop");
    expect(lightRoot.classList.contains("design-backdrop--contained")).toBe(true);
    expect(lightRoot.getAttribute("data-still")).toBe("true");
    expect(lightRoot.style.mixBlendMode).toBe("multiply");
    expect(lightRoot.style.getPropertyValue("--design-speed")).toBe("0.35");

    const lightLayers = lightRoot.querySelectorAll("span.design-snow");
    expect(lightLayers).toHaveLength(3);
    for (const layer of lightLayers) {
      const image = (layer as HTMLElement).style.backgroundImage;
      const lightnessMatches = [...image.matchAll(/hsl\([\d.]+ [\d.]+% ([\d.]+)%/g)];
      expect(lightnessMatches.length).toBeGreaterThan(0);
      for (const match of lightnessMatches) {
        expect(Number(match[1])).toBeGreaterThanOrEqual(52);
        expect(Number(match[1])).toBeLessThanOrEqual(72);
      }
    }
  });

  it("renders nothing when snow has zero strength or no colours", () => {
    const { container, rerender } = render(
      <DesignBackdrop background={{ ...SNOW_BG, strength: 0 }} dark />,
    );
    expect(container.firstChild).toBeNull();

    rerender(<DesignBackdrop background={{ ...SNOW_BG, colors: [] }} dark />);
    expect(container.firstChild).toBeNull();
  });
});
