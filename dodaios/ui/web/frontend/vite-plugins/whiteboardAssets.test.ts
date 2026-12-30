import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { whiteboardAssets } from "./whiteboardAssets";

const EDITOR = path.resolve(__dirname, "../node_modules/@excalidraw/excalidraw/dist/prod/index.js");

describe("whiteboardAssets", () => {
  it("leaves the installed editor no frame to draw a web page in", () => {
    const { transform } = whiteboardAssets(path.resolve(__dirname, "..")) as unknown as {
      transform: (code: string, id: string) => { code: string } | null;
    };
    const code = fs.readFileSync(EDITOR, "utf8");
    // Every way to make the element: the JSX runtime, React and the document.
    const frame = /createElement\(\s*["'`]iframe|\w\(\s*["'`]iframe["'`]\s*,/g;
    expect(code.match(frame)).toHaveLength(1);
    expect(transform(code, EDITOR)!.code.match(frame)).toBeNull();
  });
});
