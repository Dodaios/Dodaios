import { describe, expect, it, vi } from "vitest";

// The margin logic needs none of the editor itself.
vi.mock("./monacoRuntime", () => ({ monaco: {} }));
vi.mock("./editorModels", () => ({ modelOf: () => null }));

import { replacesWholeText } from "./debugGutter";

const model = (length: number) => ({ getValueLength: () => length });
const change = (line: number, column: number, text: string) => ({ range: { startLineNumber: line, startColumn: column }, text });

describe("replacesWholeText", () => {
  it("recognises a reload from disk: one change from the first character that is the whole new text", () => {
    const text = "a = 1\nb = 2\n";
    expect(replacesWholeText(change(1, 1, text), model(text.length))).toBe(true);
  });

  it("takes typing, also at the very start of the file, for an edit that moves the lines below", () => {
    expect(replacesWholeText(change(1, 1, "# note\n"), model(40))).toBe(false);
    expect(replacesWholeText(change(3, 1, "x = 0\n"), model(6))).toBe(false);
    // Emptying the file is an edit as well: nothing was loaded.
    expect(replacesWholeText(change(1, 1, ""), model(0))).toBe(false);
  });
});
