import { describe, expect, it } from "vitest";
import { projectPath, splitPath } from "./threadPaths";

describe("projectPath", () => {
  it("reads a file relative to the thread folder on every OS", () => {
    expect(projectPath("C:\\Repo\\src\\a.ts", "c:\\repo")).toBe("src/a.ts");
    expect(projectPath("/home/me/repo/src/a.ts", "/home/me/repo/")).toBe("src/a.ts");
    expect(projectPath("src/a.ts", "/home/me/repo")).toBe("src/a.ts");
    expect(projectPath("/etc/x/y/z/a.conf", "/home/me/repo")).toBe("…/y/z/a.conf");
  });
});

describe("splitPath", () => {
  it("parts a path into its folder and its file name", () => {
    expect(splitPath("src/app/a.ts")).toEqual({ folder: "src/app/", name: "a.ts" });
    expect(splitPath("src\\a.ts")).toEqual({ folder: "src/", name: "a.ts" });
    expect(splitPath("a.ts")).toEqual({ folder: "", name: "a.ts" });
  });
});
