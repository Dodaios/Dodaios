import { expect, it } from "vitest";
import { drawEdge, measureEdge, REACH, type Moment } from "./edgeLight";

const COLOURS = { person: [0, 0, 255], agent: [255, 128, 0], agentEnd: [255, 0, 0] } as const;
const W = 300, H = 60, ACROSS = W + 2 * REACH;

function draw(past: Moment[]) {
  const pixels = new Uint32Array(ACROSS * (H + 2 * REACH));
  drawEdge(pixels, measureEdge(W, H, 1), past, COLOURS);
  /** Red, green, blue and opacity at a point of the box. */
  return (x: number, y: number) => {
    const px = pixels[(y + REACH) * ACROSS + x + REACH];
    return [px & 255, (px >> 8) & 255, (px >> 16) & 255, px >>> 24];
  };
}
const person = (glow: number): Moment => ({ glow, agent: 0 });

it("lights the outline of the box, evenly on both sides, and nothing away from it", () => {
  const at = draw([person(0.3)]);
  expect(at(W / 2, 0)[3]).toBeGreaterThan(150);
  expect(at(W / 2, 0).slice(0, 3)).toEqual([0, 0, 255]);
  for (const y of [0, H / 2, H - 1]) expect(Math.abs(at(3, y)[3] - at(W - 4, y)[3])).toBeLessThanOrEqual(1);
  // Outside it fades with the distance; the middle of the box and the picture's corner stay dark.
  expect(at(W / 2, -4)[3]).toBeGreaterThan(at(W / 2, -14)[3]);
  expect(at(W / 2, H / 2)[3]).toBe(0);
  expect(at(-REACH, -REACH)[3]).toBe(0);
  // The corner is round: its square tip is outside the box and darker than the edge.
  expect(at(0, 0)[3]).toBeLessThan(at(W / 2, 0)[3]);
});

it("runs from the middle of the top edge around the box, in the colour of who spoke", () => {
  const at = draw([{ glow: 0.3, agent: 1 }, person(0), person(0.3)]);
  expect(at(W / 2, 0)[0]).toBe(255);
  expect(at(W / 2, H - 1)[2]).toBe(255);
  expect(at(0, H / 2)[3]).toBeLessThan(at(W / 2, 0)[3] / 2);
});
