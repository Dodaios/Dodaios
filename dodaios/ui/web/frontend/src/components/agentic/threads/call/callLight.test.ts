import { describe, expect, it } from "vitest";
import { DARK, stepLight, type Light } from "./callLight";
import { wordMs } from "./SpokenCaption";

const run = (phase: Parameters<typeof stepLight>[1], mic: number, seconds: number, from: Light = DARK) => {
  let light = from;
  for (let s = 0; s < seconds; s += 0.04) light = stepLight(light, phase, mic, s, 0.04);
  return light;
};

describe("the light of a call", () => {
  it("is faint while nobody speaks and grows with the person's voice", () => {
    const quiet = run("listening", 0, 2);
    const loud = run("listening", 0.8, 2);
    expect(quiet.glow).toBeGreaterThan(0);
    expect(loud.glow).toBeGreaterThan(4 * quiet.glow);
    expect(loud.agent).toBe(0);
    expect(loud.bars[0]).toBeGreaterThan(loud.bars[2]);
  });

  it("passes to the agent slowly while the bars, which show the microphone, rest", () => {
    const person = run("listening", 0.8, 2);
    const between = run("speaking", 0.8, 0.3, person);
    expect(between.agent).toBeGreaterThan(0.2);
    expect(between.agent).toBeLessThan(0.7);
    const agent = run("speaking", 0.8, 3, person);
    expect(agent.agent).toBeGreaterThan(0.95);
    expect(Math.max(...agent.bars)).toBeLessThan(0.01);
  });

  it("goes out when the microphone is muted", () => {
    expect(run("muted", 0.8, 3, run("listening", 0.8, 2)).glow).toBeLessThan(0.001);
  });
});

it("gives a sentence's end the pause that speech makes", () => {
  expect(wordMs("page.")).toBeGreaterThan(wordMs("pages") + 300);
  expect(wordMs("it")).toBeLessThan(wordMs("password"));
});
