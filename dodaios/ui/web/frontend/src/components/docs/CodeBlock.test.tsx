import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const shiki = vi.hoisted(() => ({
  codeToHtml: vi.fn((code: string, opts: { lang: string }) => `<pre class="shiki" data-lang="${opts.lang}"><code>${code}</code></pre>`),
  loadLanguage: vi.fn(async () => undefined),
  createHighlighter: vi.fn(),
}));

vi.mock("shiki", () => ({
  createHighlighter: shiki.createHighlighter,
}));

import { CodeBlock, resetCodeBlockHighlighterForTests } from "./CodeBlock";

beforeEach(() => {
  resetCodeBlockHighlighterForTests();
  shiki.codeToHtml.mockClear();
  shiki.loadLanguage.mockClear();
  shiki.createHighlighter.mockReset().mockResolvedValue({
    codeToHtml: shiki.codeToHtml,
    loadLanguage: shiki.loadLanguage,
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

  it("shares ONE singleton Shiki highlighter across multiple languages via loadLanguage", async () => {
    const first = render(<CodeBlock language="ts" code="const a = 1;" dense />);
    await waitFor(() => expect(first.container.querySelector("pre.shiki")).not.toBeNull());

    const second = render(<CodeBlock language="python" code="x = 1" dense />);
    await waitFor(() => expect(second.container.querySelector('pre.shiki[data-lang="python"]')).not.toBeNull());

    const third = render(<CodeBlock language="rust" code="let x = 1;" dense />);
    await waitFor(() => expect(third.container.querySelector('pre.shiki[data-lang="rust"]')).not.toBeNull());

    expect(shiki.createHighlighter).toHaveBeenCalledTimes(1);
    expect(shiki.loadLanguage).toHaveBeenCalledTimes(2);
    expect(shiki.loadLanguage).toHaveBeenNthCalledWith(1, "python");
    expect(shiki.loadLanguage).toHaveBeenNthCalledWith(2, "rust");
  });
});
