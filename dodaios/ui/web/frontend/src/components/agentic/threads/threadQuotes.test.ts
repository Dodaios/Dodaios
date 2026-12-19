import { afterEach, describe, expect, it } from "vitest";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import {
  formatQuotedMessage,
  normalizeQuoteText,
  openSideChatWithQuote,
  quotePreview,
  SIDE_CHAT_QUOTE_KEY,
  splitLeadingQuotes,
  useComposerQuotesStore,
} from "./threadQuotes";

afterEach(() => {
  useComposerQuotesStore.setState({ byTarget: {}, focusNonce: {} });
  useIdeSidePanelStore.setState({ open: false, tabs: [], active: "agents", layout: null, focusedPane: null });
});

describe("threadQuotes helpers", () => {
  it("normalizes single-line selections and preserves indentation on multi-line code", () => {
    expect(normalizeQuoteText("   hello world   ")).toBe("hello world");
    expect(normalizeQuoteText("   \n\t\n   ")).toBe("");
    expect(normalizeQuoteText("\n\n  if (ok) {\n    run();\n  }   \n\n")).toBe("  if (ok) {\n    run();\n  }");
  });

  it("truncates long passages by word count and char limit for compact composer chips", () => {
    const short = quotePreview("Hook blocked the turn");
    expect(short).toEqual({
      preview: "Hook blocked the turn",
      truncated: false,
      expandable: false,
      lineCount: 1,
      wordCount: 4,
    });

    const longWords = quotePreview(
      "A hook blocked the turn from ending nine consecutive times overriding and ending turn for hooks",
    );
    expect(longWords.truncated).toBe(true);
    expect(longWords.expandable).toBe(true);
    expect(longWords.preview.endsWith("…")).toBe(true);
    expect(longWords.preview.split(" ").length).toBeLessThanOrEqual(12);

    const longToken = quotePreview("a".repeat(120));
    expect(longToken.truncated).toBe(true);
    expect(longToken.preview.length).toBeLessThanOrEqual(85);
    expect(longToken.preview.endsWith("…")).toBe(true);

    const multiShort = quotePreview("line one\nline two");
    expect(multiShort.truncated).toBe(false);
    expect(multiShort.expandable).toBe(true);
    expect(multiShort.preview).toBe("line one line two");
  });

  it("formats quotes as Markdown blockquotes and round-trips them for display", () => {
    const quotes = [
      { id: "q1", text: "first line\n\nsecond line" },
      { id: "q2", text: "const x = 1;" },
    ];
    const formatted = formatQuotedMessage(quotes, "Why did this happen?");
    expect(formatted).toBe("> first line\n>\n> second line\n\n> const x = 1;\n\nWhy did this happen?");

    expect(splitLeadingQuotes(formatted)).toEqual({
      quotes: ["first line\n\nsecond line", "const x = 1;"],
      body: "Why did this happen?",
    });

    expect(formatQuotedMessage([], "  plain question  ")).toBe("plain question");
    expect(splitLeadingQuotes("plain question")).toEqual({ quotes: [], body: "plain question" });
    expect(formatQuotedMessage([{ id: "q1", text: "only quote" }], "")).toBe("> only quote");
    expect(splitLeadingQuotes("> only quote")).toEqual({ quotes: ["only quote"], body: "" });
  });
});

describe("useComposerQuotesStore", () => {
  it("isolates quotes per target, deduplicates exact matches, and supports take/restore", () => {
    const store = useComposerQuotesStore.getState();
    expect(store.addQuote("s1", "  first trace  ")).toBe(true);
    expect(store.addQuote("s1", "first trace")).toBe(true);
    expect(store.addQuote("s2", "other thread")).toBe(true);
    expect(store.addQuote("s1", "   ")).toBe(false);

    expect(useComposerQuotesStore.getState().byTarget.s1).toHaveLength(1);
    expect(useComposerQuotesStore.getState().byTarget.s2).toHaveLength(1);
    expect(useComposerQuotesStore.getState().focusNonce.s1).toBe(2);

    const taken = useComposerQuotesStore.getState().takeQuotes("s1");
    expect(taken).toHaveLength(1);
    expect(useComposerQuotesStore.getState().byTarget.s1).toBeUndefined();

    useComposerQuotesStore.getState().restoreQuotes("s1", taken);
    expect(useComposerQuotesStore.getState().byTarget.s1).toEqual(taken);

    useComposerQuotesStore.getState().removeQuote("s1", taken[0].id);
    expect(useComposerQuotesStore.getState().byTarget.s1).toBeUndefined();
  });

  it("opens the IDE side panel Chat tab with the quoted passage staged", () => {
    expect(openSideChatWithQuote("  Stop hook blocked turn  ")).toBe(true);

    const sidePanel = useIdeSidePanelStore.getState();
    expect(sidePanel.open).toBe(true);
    expect(sidePanel.active).toBe("chat");
    expect(sidePanel.tabs).toContain("chat");

    const staged = useComposerQuotesStore.getState().byTarget[SIDE_CHAT_QUOTE_KEY];
    expect(staged).toHaveLength(1);
    expect(staged[0].text).toBe("Stop hook blocked turn");
    expect(useComposerQuotesStore.getState().focusNonce[SIDE_CHAT_QUOTE_KEY]).toBe(1);
  });
});
