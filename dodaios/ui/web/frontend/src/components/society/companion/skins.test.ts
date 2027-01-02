import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { createElement } from "react";
import { AgentSymbol } from "../AgentSymbol";
import { angleVector, skinEffect, type CompanionSkin } from "./skins";

const GALAXY: CompanionSkin = { colors: ["#e05cc5", "#6a2fc2", "#160f3d"], pattern: "radial", angle: 135, effect: "stars", name: "Galaxy" };

describe("companion designs", () => {
  it("points the gradient the CSS way", () => {
    expect(angleVector(90)).toEqual([0, 0.5, 1, 0.5]);
    expect(angleVector(180)).toEqual([0.5, 0, 0.5, 1]);
    expect(skinEffect({ ...GALAXY, effect: "futureeffect" })).toBe("none");
  });

  it("paints the symbol with the design and its effect", () => {
    const { container } = render(createElement(AgentSymbol, { shape: "circle", color: "#7a3fb8", size: 40, skin: GALAXY }));
    expect(container.querySelector("radialGradient stop")?.getAttribute("stop-color")).toBe("#e05cc5");
    expect(container.querySelector("[data-agent-body]")?.getAttribute("data-skin")).toBe("stars");
    expect(container.querySelectorAll("[data-skin-effect='stars'] circle").length).toBeGreaterThan(5);
    const plain = render(createElement(AgentSymbol, { shape: "circle", color: "#7a3fb8", size: 40 }));
    expect(plain.container.querySelector("[data-skin-effect]")).toBeNull();
  });
});
