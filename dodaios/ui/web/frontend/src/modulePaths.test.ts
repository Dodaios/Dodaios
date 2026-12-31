import { readdirSync } from "node:fs";
import { expect, it } from "vitest";

it("keeps extensionless TypeScript imports unambiguous on case-insensitive drives", () => {
  // A .ts helper shadows a .tsx component when only the case of their stems differs.
  const modules = new Map<string, string>();
  const collisions: string[][] = [];
  for (const path of readdirSync("src", { encoding: "utf8", recursive: true })) {
    if (!/\.tsx?$/.test(path)) continue;
    const key = path.replace(/\.tsx?$/, "").toLowerCase();
    const previous = modules.get(key);
    if (previous) collisions.push([previous, path]);
    modules.set(key, path);
  }
  expect(collisions).toEqual([]);
});
