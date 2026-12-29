import { expect, it } from "vitest";
import { drawGlow, GLOW_H, GLOW_W } from "./glow";

const COLOURS = { person: [0, 0, 255], agent: [255, 128, 0], agentEdge: [255, 0, 0] } as const;

function draw(glow: number, agent: number): Uint8ClampedArray {
  const data = new Uint8ClampedArray(4 * GLOW_W * GLOW_H);
  drawGlow({ data, width: GLOW_W, height: GLOW_H, colorSpace: "srgb" }, { glow, agent, bars: [0, 0, 0] }, COLOURS, 0, 30);
  return data;
}
const pixel = (data: Uint8ClampedArray, x: number, y: number) => [...data.slice(4 * (y * GLOW_W + x), 4 * (y * GLOW_W + x) + 4)];

it("lights the middle in the speaker's colour and leaves the picture's edges dark", () => {
  const person = draw(0.33, 0);
  const lit = pixel(person, GLOW_W / 2 - 80, GLOW_H - 30);
  expect(lit.slice(0, 3)).toEqual([0, 0, 255]);
  expect(lit[3]).toBeGreaterThan(50);
  for (const [x, y] of [[0, GLOW_H - 30], [GLOW_W - 1, GLOW_H - 30], [GLOW_W / 2, 0]]) expect(pixel(person, x, y)[3]).toBeLessThan(4);
  const agent = pixel(draw(0.33, 1), GLOW_W / 2 - 80, GLOW_H - 30);
  expect(agent[0]).toBe(255);
  expect(agent[2]).toBe(0);
});

it("draws nothing without light", () => {
  expect(draw(0, 0).some((value, i) => i % 4 === 3 && value > 0)).toBe(false);
});
