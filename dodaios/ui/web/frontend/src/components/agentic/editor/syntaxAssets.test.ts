import type { IGrammar } from "shiki/textmate";
import { afterEach, expect, it, vi } from "vitest";
import { warmScanners } from "./syntaxAssets";

afterEach(() => vi.unstubAllGlobals());

it("yields between lines and stops warming when the hover changes", () => {
  const idle: VoidFunction[] = [];
  vi.stubGlobal("requestIdleCallback", (fn: VoidFunction) => idle.push(fn));
  const scan = vi.fn().mockReturnValue({ ruleStack: {} });
  const grammar = { tokenizeLine2: scan } as unknown as IGrammar;
  let active = true;
  warmScanners(grammar, "/* hello\nworld */", () => active);
  expect(scan).not.toHaveBeenCalled();
  idle.shift()!();
  expect(scan).toHaveBeenCalledExactlyOnceWith("/* hello", null, 50);
  active = false;
  idle.shift()!();
  expect(scan).toHaveBeenCalledOnce();
  expect(idle).toHaveLength(0);
});

it("bounds a hover prefix and never warms generated long lines", () => {
  const idle: VoidFunction[] = [];
  vi.stubGlobal("requestIdleCallback", (fn: VoidFunction) => idle.push(fn));
  const scan = vi.fn().mockReturnValue({ ruleStack: {} });
  const grammar = { tokenizeLine2: scan } as unknown as IGrammar;
  warmScanners(grammar, "x".repeat(10000), () => true);
  idle.shift()!();
  expect(scan).not.toHaveBeenCalled();
  warmScanners(grammar, "int x;\n".repeat(1000), () => true);
  while (idle.length) idle.shift()!();
  expect(scan).toHaveBeenCalledTimes(12);
  warmScanners(grammar, "int y;", () => true);
  expect(idle).toHaveLength(0);
});
