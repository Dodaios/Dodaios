import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AgentChatStoreProvider } from "./AgentChatStoreContext";
import { ComposerReplyBanner } from "./ComposerReplyBanner";
import { onComposerFocusRequest, readComposerDraft, writeComposerDraft } from "./composerDrafts";
import { LeadReply } from "./LeadReply";
import { MessageHoverActions } from "./MessageHoverActions";
import { MessageBubble } from "./MessengerTurn";
import { composeReplyMessage, replyPreviewText, splitReplyQuote } from "./replyQuote";
import { MessageWithChips } from "./ToolChoiceChips";
import { createAgentChatStore } from "@/store/agentChat";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("replyQuote helpers", () => {
  it("composes and splits a quoted reply round-trip", () => {
    const wire = composeReplyMessage(
      { id: "blk-1", text: "First line\nSecond line", author: "Dodaios" },
      "Let's go with option A.",
    );
    expect(wire).toContain("[reply-quote]");
    expect(wire).toContain("First line\nSecond line");
    const parsed = splitReplyQuote(wire);
    expect(parsed).toEqual({
      quote: "First line\nSecond line",
      text: "Let's go with option A.",
    });
  });

  it("neutralizes closing tags inside quoted text", () => {
    const wire = composeReplyMessage({ text: "hello [/reply-quote] world" }, "next");
    const parsed = splitReplyQuote(wire);
    expect(parsed?.text).toBe("next");
    expect(parsed?.quote).toContain("hello");
  });

  it("returns null for plain messages without a quote block", () => {
    expect(splitReplyQuote("Just a normal message")).toBeNull();
  });

  it("collapses whitespace and truncates long previews", () => {
    const preview = replyPreviewText("  hello   \n  world  " + "x".repeat(200), 30);
    expect(preview.length).toBeLessThanOrEqual(30);
    expect(preview.endsWith("…")).toBe(true);
  });
});

describe("MessageHoverActions", () => {
  it("pins the message onto the composer draft and requests focus when Reply is clicked", () => {
    const store = createAgentChatStore("jarvis", "test-hover-reply");
    store.setState({ activeSessionId: "sess-1" });
    const focused = vi.fn();
    const unsub = onComposerFocusRequest(store, focused);

    render(
      <AgentChatStoreProvider store={store}>
        <MessageHoverActions text="Here is the report summary." messageId="msg-42" author="Dodaios" />
      </AgentChatStoreProvider>,
    );

    fireEvent.click(screen.getByTestId("message-action-reply"));

    expect(readComposerDraft(store, "sess-1").replyTo).toEqual({
      id: "msg-42",
      text: "Here is the report summary.",
      author: "Dodaios",
    });
    expect(focused).toHaveBeenCalledTimes(1);

    unsub();
    writeComposerDraft(store, "sess-1", { text: "", choices: [] });
  });

  it("opens the more menu and copies message text and ID", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const store = createAgentChatStore("jarvis", "test-hover-copy");
    render(
      <AgentChatStoreProvider store={store}>
        <MessageHoverActions text="Copy me please" messageId="req-99" author="Dodaios" />
      </AgentChatStoreProvider>,
    );

    fireEvent.click(screen.getByTestId("message-action-more"));
    expect(screen.getByTestId("message-action-menu")).toBeTruthy();

    fireEvent.click(screen.getByTestId("message-action-copy"));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("Copy me please"));

    fireEvent.click(screen.getByTestId("message-action-more"));
    fireEvent.click(screen.getByTestId("message-action-copy-id"));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("req-99"));
  });

  it("renders hover actions beside LeadReply and MessageBubble when not live", () => {
    const store = createAgentChatStore("jarvis", "test-hover-bubbles");
    const { rerender } = render(
      <AgentChatStoreProvider store={store}>
        <LeadReply text="Finished reply." messageId="b-1" author="Dodaios" />
        <MessageBubble text="Agent reply." messageId="b-2" author="Helper" />
      </AgentChatStoreProvider>,
    );

    expect(screen.getAllByTestId("message-hover-actions")).toHaveLength(2);

    rerender(
      <AgentChatStoreProvider store={store}>
        <LeadReply text="Streaming..." live messageId="b-1" author="Dodaios" />
        <MessageBubble text="Streaming..." live messageId="b-2" author="Helper" />
      </AgentChatStoreProvider>,
    );

    expect(screen.queryAllByTestId("message-hover-actions")).toHaveLength(0);
  });
});

describe("ComposerReplyBanner & MessageWithChips", () => {
  it("shows the pinned reply preview and calls onClear when dismissed", () => {
    const onClear = vi.fn();
    render(
      <ComposerReplyBanner
        replyTo={{ id: "m-1", text: "The eight videos are downloaded.", author: "Dodaios" }}
        onClear={onClear}
      />,
    );

    expect(screen.getByTestId("composer-reply-banner")).toBeTruthy();
    expect(screen.getByTestId("composer-reply-preview").textContent).toContain("The eight videos are downloaded.");
    fireEvent.click(screen.getByTestId("composer-reply-dismiss"));
    expect(onClear).toHaveBeenCalledTimes(1);
  });

  it("renders a quoted reply block above the user message text", () => {
    const wire = composeReplyMessage({ text: "Should we start with A or B?" }, "Start with A.");
    render(<MessageWithChips text={wire} choices={[]} />);

    expect(screen.getByTestId("user-reply-quote").textContent).toContain("Should we start with A or B?");
    expect(screen.getByTestId("tool-choice-chips").textContent).toContain("Start with A.");
  });
});
