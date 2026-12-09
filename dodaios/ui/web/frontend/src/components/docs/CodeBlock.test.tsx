import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const shiki = vi.hoisted(() => ({
  codeToHtml: vi.fn((code: string, opts: { lang: string }) => `<pre class="shiki" data-lang="${opts.lang}"><code>${code}</code></pre>`),
  createHighlighter: vi.fn(),
}));

vi.mock("shiki", () => ({
  createHighlighter: shiki.createHighlighter,
}));

import { CodeBlock } from "./CodeBlock";

beforeEach(() => {
  shiki.codeToHtml.mockClear();
  shiki.createHighlighter.mockReset().mockResolvedValue({
    codeToHtml: shiki.codeToHtml,
  });
});

afterEach(cleanup);

describe("CodeBlock highlight cache", () => {
  it("reuses cached Shiki HTML synchronously on remount without re-highlighting", async () => {
    const code = "const smooth = true;";
    const first = render(<CodeBlock language="ts" code={code} dense />);
    await waitFor(() => expect(first.container.querySelector("pre.shiki")).not.toBeNull());
    expect(shiki.codeToHtml).toHaveBeenCalledTimes(1);
    first.unmount();

    const second = render(<CodeBlock language="ts" code={code} dense />);
    // Cached output is available on the initial render frame with no async flash.
    expect(second.container.querySelector("pre.shiki")?.textContent).toBe(code);
    expect(screen.getByText(code)).toBeTruthy();
    expect(shiki.codeToHtml).toHaveBeenCalledTimes(1);
  });
});
