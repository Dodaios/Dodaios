import { describe, expect, it } from "vitest";
import { contrast, designCss, hexToRgb, paletteTokens, rgbToHsl } from "@/lib/designs/tokens";

function rgbOf(triple: string): [number, number, number] {
  const [h, s, l] = triple.replace(/%/g, "").split(" ").map(Number);
  // Back through the browser's own formula, small enough to inline here.
  const sn = s / 100;
  const ln = l / 100;
  const k = (n: number) => (n + h / 30) % 12;
  const a = sn * Math.min(ln, 1 - ln);
  const f = (n: number) => ln - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  return [Math.round(f(0) * 255), Math.round(f(8) * 255), Math.round(f(4) * 255)];
}

const DARK = { background: "#0b1020", foreground: "#e8ecf8", accent: "#7c9cff" };
const LIGHT = { background: "#f6f7fb", foreground: "#141a2e", accent: "#3a5bd9" };

describe("paletteTokens", () => {
  it("turns hex into the h s% l% triples index.css uses", () => {
    expect(rgbToHsl(hexToRgb("#ffffff"))).toEqual([0, 0, 100]);
    expect(paletteTokens(DARK)["--background"]).toMatch(/^\d+(\.\d)? \d+(\.\d)?% \d+(\.\d)?%$/);
  });

  it("builds the dark ladder upward from the room, in order", () => {
    const t = paletteTokens(DARK);
    const light = (name: string) => Number(t[name].split(" ")[2].replace("%", ""));
    expect(light("--background")).toBeLessThan(light("--sidebar"));
    expect(light("--sidebar")).toBeLessThan(light("--card"));
    expect(light("--card")).toBeLessThan(light("--secondary"));
    expect(light("--secondary")).toBeLessThan(light("--border-strong"));
  });

  it("builds the light ladder downward from the room", () => {
    const t = paletteTokens(LIGHT);
    const light = (name: string) => Number(t[name].split(" ")[2].replace("%", ""));
    expect(light("--secondary")).toBeLessThan(light("--background"));
    expect(light("--border")).toBeLessThan(light("--secondary"));
  });

  it("keeps the person's bubble in the assistant's conversation grey unless the design names a colour", () => {
    for (const palette of [DARK, LIGHT]) {
      const t = paletteTokens(palette);
      // A quiet lift off the room, not the accent the other chats wear.
      expect(t["--lead-bubble-out"]).not.toBe(t["--chat-bubble-out"]);
      expect(contrast(rgbOf(t["--lead-bubble-out-foreground"]), rgbOf(t["--lead-bubble-out"]))).toBeGreaterThan(4.5);
    }
    const named = paletteTokens({ ...DARK, bubble_out: "#ff5500" });
    expect(named["--lead-bubble-out"]).toBe(named["--chat-bubble-out"]);
  });

  it("keeps every ink readable on the room", () => {
    for (const palette of [DARK, LIGHT]) {
      const t = paletteTokens(palette);
      const room = rgbOf(t["--background"]);
      expect(contrast(rgbOf(t["--foreground"]), room)).toBeGreaterThan(7);
      expect(contrast(rgbOf(t["--muted-foreground"]), room)).toBeGreaterThan(4.5);
      expect(contrast(rgbOf(t["--faint-foreground"]), room)).toBeGreaterThan(3);
    }
  });

  it("puts a readable ink on every fill", () => {
    const yellow = paletteTokens({ ...DARK, accent: "#ffd400" });
    expect(yellow["--accent-foreground"]).toBe("0 0% 9%");
    const navy = paletteTokens({ ...LIGHT, accent: "#1b2a6b" });
    expect(navy["--accent-foreground"]).toBe("0 0% 100%");
  });

  it("lets a colour the design names win over the ladder", () => {
    const t = paletteTokens({ ...LIGHT, card: "#fffdf8", success: "#2e7d32" });
    expect(t["--card"]).toBe(paletteTokens({ ...LIGHT, background: "#fffdf8" })["--background"]);
    expect(t["--success"]).toBeDefined();
    expect(paletteTokens(LIGHT)["--success"]).toBeUndefined();
  });

  it("keeps the Winter preset surfaces monotonic and high contrast in both appearances", () => {
    const winterDark = {
      background: "#08111c",
      foreground: "#edf5fc",
      accent: "#7cc7ff",
      sidebar: "#0c1726",
      card: "#112033",
      popover: "#16273d",
      surface: "#192c44",
      border: "#233b57",
      muted: "#9cb6cf",
      primary: "#eef6fd",
      success: "#4fd1a5",
      warning: "#f4b961",
      destructive: "#f06578",
    };
    const winterLight = {
      background: "#f2f7fc",
      foreground: "#0f2236",
      accent: "#1868b8",
      sidebar: "#e7f0f8",
      card: "#fafdff",
      popover: "#ffffff",
      surface: "#e1ecf6",
      border: "#c5d8ea",
      muted: "#415d7a",
      primary: "#132a42",
      success: "#167c5c",
      warning: "#a86008",
      destructive: "#c22d44",
    };

    const darkTokens = paletteTokens(winterDark);
    const lightOf = (t: Record<string, string>, name: string) => Number(t[name].split(" ")[2].replace("%", ""));
    expect(lightOf(darkTokens, "--background")).toBeLessThan(lightOf(darkTokens, "--sidebar"));
    expect(lightOf(darkTokens, "--sidebar")).toBeLessThan(lightOf(darkTokens, "--card"));
    expect(lightOf(darkTokens, "--card")).toBeLessThan(lightOf(darkTokens, "--popover"));
    expect(lightOf(darkTokens, "--popover")).toBeLessThan(lightOf(darkTokens, "--secondary"));

    for (const palette of [winterDark, winterLight]) {
      const t = paletteTokens(palette);
      const room = rgbOf(t["--background"]);
      const card = rgbOf(t["--card"]);
      expect(contrast(rgbOf(t["--foreground"]), room)).toBeGreaterThan(14);
      expect(contrast(rgbOf(t["--foreground"]), card)).toBeGreaterThan(14);
      expect(contrast(rgbOf(t["--muted-foreground"]), room)).toBeGreaterThan(6);
      expect(contrast(rgbOf(t["--muted-foreground"]), card)).toBeGreaterThan(6);
      expect(contrast(rgbOf(t["--accent-foreground"]), rgbOf(t["--accent"]))).toBeGreaterThan(5);
      expect(contrast(rgbOf(t["--primary-foreground"]), rgbOf(t["--primary"]))).toBeGreaterThan(14);
    }
  });
});

describe("designCss", () => {
  it("writes one block per appearance the design sets", () => {
    const both = designCss({ dark: DARK, light: LIGHT });
    expect(both).toContain(":root.dodaios-design.dark {");
    expect(both).toContain(":root.dodaios-design:not(.dark) {");
    const darkOnly = designCss({ dark: DARK, light: null });
    expect(darkOnly).toContain(".dark {");
    expect(darkOnly).not.toContain(":not(.dark)");
  });
});
