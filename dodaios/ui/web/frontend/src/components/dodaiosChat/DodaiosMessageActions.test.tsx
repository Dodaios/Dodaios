import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  EMPTY_TIMELINE,
  SIDE_THREAD_STARTED,
  reduceEvent,
  type NoticeItem,
  type TimelineItem,
} from "@/components/agentchat/reduce";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { DodaiosChatView } from "./DodaiosChatView";
import { DodaiosComposer } from "./DodaiosComposer";
import {
  DodaiosMessageActionsProvider,
  buildReplyReference,
  formatAsMarkdownQuote,
  makeReplyExcerpt,
  type ReplyReference,
} from "./DodaiosMessageActions";
import { DodaiosMessageRow, DodaiosSideMessageRow } from "./DodaiosMessageRow";

const originalSend = useAgentChatStore.getState().send;
const originalLoadCatalog = useAgentChatStore.getState().loadCatalog;
const originalLoadSessions = useAgentChatStore.getState().loadSessions;

beforeEach(() => {
  window.localStorage.clear();
  useEventStore.setState({ connected: true, activeKind: "text", activeThreadId: null });
  useAgentChatStore.setState({
    activeSessionId: "s-dodaios-reply",
    surface: "jarvis",
    catalog: {
      providers: [],
      default_provider: "google",
      default_model: "gemini-4-neon",
      default_effort: "medium",
      default_permission_mode: "ask",
    } as never,
    catalogStale: false,
    catalogError: null,
    connections: [],
    liveModels: {},
    timeline: EMPTY_TIMELINE,
    outbox: [],
    busy: false,
    lastError: null,
    locks: undefined,
    loadCatalog: vi.fn().mockResolvedValue(undefined),
    loadSessions: vi.fn().mockResolvedValue(undefined),
    send: vi.fn().mockResolvedValue("sent"),
  });
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useAgentChatStore.setState({
    timeline: EMPTY_TIMELINE,
    outbox: [],
    busy: false,
    lastError: null,
    send: originalSend,
    loadCatalog: originalLoadCatalog,
    loadSessions: originalLoadSessions,
  });
});

describe("DodaiosMessageActions helpers", () => {
  it("strips markdown syntax when generating compact reply excerpts", () => {
    expect(makeReplyExcerpt("**Good news:** `github.com/Dodaios/Dodaios` is [back](https://dodaios.ai)!")).toBe(
      "Good news: github.com/Dodaios/Dodaios is back!",
    );
  });

  it("formats multiline text as markdown blockquotes", () => {
    expect(formatAsMarkdownQuote("Line one\n\nLine two")).toBe("> Line one\n>\n> Line two");
  });
});

describe("Dodaios message hover actions & inline reply flow", () => {
  it("places hover actions on the right of assistant bubbles and left of user bubbles", () => {
    const userItem: TimelineItem = {
      type: "user",
      id: "u-1",
      text: "Check if the site is back up.",
      attachments: [],
      tsMs: 1_000,
    };
    const turnItem: TimelineItem = {
      type: "turn",
      id: "t-1",
      provider: "google",
      model: "gemini-4-neon",
      effort: "medium",
      runner: "api",
      status: "done",
      startedMs: 1_500,
      durationMs: 900,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [{ kind: "text", id: "b-1", text: "Good news: dodaios.ai is reachable again." }],
    };

    render(
      <>
        <DodaiosMessageRow item={userItem} onDecide={vi.fn()} />
        <DodaiosMessageRow item={turnItem} onDecide={vi.fn()} />
      </>,
    );

    const userRow = screen.getByTestId("dodaios-user-message");
    const assistantRow = screen.getByTestId("dodaios-assistant-message");

    expect(within(userRow).getByTestId("dodaios-message-actions").getAttribute("data-side")).toBe("left");
    expect(within(assistantRow).getByTestId("dodaios-message-actions").getAttribute("data-side")).toBe("right");
    expect(within(assistantRow).getByTestId("dodaios-action-react")).toBeTruthy();
    expect(within(assistantRow).getByTestId("dodaios-action-reply")).toBeTruthy();
    expect(within(assistantRow).getByTestId("dodaios-action-more")).toBeTruthy();
  });

  it("attaches a clicked reply target to DodaiosComposer and sends reply_to payload with the prompt", async () => {
    const sendSpy = vi.fn().mockResolvedValue("sent");
    useAgentChatStore.setState({
      send: sendSpy,
      timeline: {
        ...EMPTY_TIMELINE,
        items: [
          {
            type: "user",
            id: "u-10",
            text: "How are the scheduled posts?",
            attachments: [],
            tsMs: 1_000,
          },
          {
            type: "turn",
            id: "t-10",
            provider: "google",
            model: "gemini-4-neon",
            effort: "medium",
            runner: "api",
            status: "done",
            startedMs: 1_200,
            durationMs: 1_000,
            usage: null,
            liveUsage: null,
            costUsd: null,
            error: null,
            blocks: [
              {
                kind: "text",
                id: "x-10",
                text: "Your plugins video is scheduled for tomorrow at 15:00. Want me to release the deferred posts?",
              },
            ],
          },
        ],
      },
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <DodaiosChatView />
      </QueryClientProvider>,
    );

    const assistantRow = screen.getByTestId("dodaios-assistant-message");
    fireEvent.click(within(assistantRow).getByTestId("dodaios-action-reply"));

    const preview = screen.getByTestId("dodaios-composer-reply");
    expect(preview.textContent).toContain("Replying to Dodaios");
    expect(screen.getByTestId("dodaios-composer-reply-excerpt").textContent).toContain(
      "Your plugins video is scheduled for tomorrow at 15:00.",
    );

    const input = screen.getByTestId("dodaios-composer-input") as HTMLTextAreaElement;
    expect(document.activeElement).toBe(input);

    fireEvent.change(input, { target: { value: "Yes, release them now." } });
    await act(async () => {
      fireEvent.click(screen.getByTestId("dodaios-composer-send"));
    });

    expect(sendSpy).toHaveBeenCalledWith(
      "Yes, release them now.",
      [],
      [],
      undefined,
      undefined,
      {
        message_id: "t-10-x-10",
        author: "assistant",
        text: "Your plugins video is scheduled for tomorrow at 15:00. Want me to release the deferred posts?",
        excerpt:
          "Your plugins video is scheduled for tomorrow at 15:00. Want me to release the deferred posts?",
      },
    );
    expect(screen.queryByTestId("dodaios-composer-reply")).toBeNull();
  });

  it("supports dismissing the reply preview via button or Escape and restores it if send fails", async () => {
    const sendSpy = vi.fn().mockResolvedValue("failed");
    useAgentChatStore.setState({ send: sendSpy });

    const replyRef: ReplyReference = buildReplyReference(
      "u-2",
      "user",
      "Earlier user message to revisit.",
    );
    const onClear = vi.fn();
    const onRestore = vi.fn();

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <DodaiosComposer replyTo={replyRef} onClearReply={onClear} onRestoreReply={onRestore} />
      </QueryClientProvider>,
    );

    expect(screen.getByTestId("dodaios-composer-reply").textContent).toContain("Replying to yourself");

    fireEvent.click(screen.getByTestId("dodaios-composer-reply-dismiss"));
    expect(onClear).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(screen.getByTestId("dodaios-composer-input"), { key: "Escape" });
    expect(onClear).toHaveBeenCalledTimes(2);

    rerender(
      <QueryClientProvider client={qc}>
        <DodaiosComposer replyTo={replyRef} onClearReply={onClear} onRestoreReply={onRestore} />
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByTestId("dodaios-composer-input"), { target: { value: "Try sending" } });
    await act(async () => {
      fireEvent.click(screen.getByTestId("dodaios-composer-send"));
    });

    expect(onRestore).toHaveBeenCalledWith(replyRef);
  });

  it("copies message text and markdown quote reliably from the three-dots menu", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const onReply = vi.fn();
    const turnItem: TimelineItem = {
      type: "turn",
      id: "t-copy",
      provider: "google",
      model: "gemini-4-neon",
      effort: "medium",
      runner: "api",
      status: "done",
      startedMs: 1_000,
      durationMs: 400,
      usage: null,
      liveUsage: null,
      costUsd: null,
      error: null,
      blocks: [{ kind: "text", id: "b-copy", text: "First line\nSecond line" }],
    };

    render(
      <DodaiosMessageActionsProvider
        value={{
          onReply,
          reactions: {},
          onToggleReaction: vi.fn(),
          onJumpToMessage: vi.fn(),
        }}
      >
        <DodaiosMessageRow item={turnItem} onDecide={vi.fn()} />
      </DodaiosMessageActionsProvider>,
    );

    fireEvent.click(screen.getByTestId("dodaios-action-more"));
    expect(screen.getByTestId("dodaios-message-more-menu")).toBeTruthy();

    await act(async () => {
      fireEvent.click(screen.getByTestId("dodaios-more-copy"));
    });
    expect(writeText).toHaveBeenCalledWith("First line\nSecond line");
    expect(screen.queryByTestId("dodaios-message-more-menu")).toBeNull();

    fireEvent.click(screen.getByTestId("dodaios-action-more"));
    await act(async () => {
      fireEvent.click(screen.getByTestId("dodaios-more-copy-quote"));
    });
    expect(writeText).toHaveBeenCalledWith("> First line\n> Second line");

    fireEvent.click(screen.getByTestId("dodaios-action-more"));
    fireEvent.click(screen.getByTestId("dodaios-more-reply"));
    expect(onReply).toHaveBeenCalledWith(
      expect.objectContaining({
        messageId: "t-copy-b-copy",
        author: "assistant",
        text: "First line\nSecond line",
      }),
    );
  });

  it("toggles emoji reactions from the smiley picker and persists them per session", () => {
    useAgentChatStore.setState({
      timeline: {
        ...EMPTY_TIMELINE,
        items: [
          {
            type: "turn",
            id: "t-react",
            provider: "google",
            model: "gemini-4-neon",
            effort: "medium",
            runner: "api",
            status: "done",
            startedMs: 1_000,
            durationMs: 300,
            usage: null,
            liveUsage: null,
            costUsd: null,
            error: null,
            blocks: [{ kind: "text", id: "b-react", text: "Done and verified." }],
          },
        ],
      },
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <DodaiosChatView />
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByTestId("dodaios-action-react"));
    expect(screen.getByTestId("dodaios-reaction-picker")).toBeTruthy();

    fireEvent.click(screen.getByTestId("dodaios-reaction-option-👍"));
    expect(screen.queryByTestId("dodaios-reaction-picker")).toBeNull();
    expect(screen.getByTestId("dodaios-reaction-chip-👍")).toBeTruthy();

    const stored = window.localStorage.getItem("dodaios-chat-reactions:s-dodaios-reply");
    expect(stored).toContain("👍");

    fireEvent.click(screen.getByTestId("dodaios-reaction-chip-👍"));
    expect(screen.queryByTestId("dodaios-reaction-chip-👍")).toBeNull();
  });

  it("parses reply_to in reduceEvent and renders clickable reply quote chips on user and side messages", () => {
    const tl = reduceEvent(EMPTY_TIMELINE, {
      seq: 7,
      ts_ms: 2_000,
      kind: "user_message",
      payload: {
        text: "[Replying to Dodaios's message:\n> Release the posts?]\n\nYes, go ahead.",
        typed: "Yes, go ahead.",
        reply_to: {
          message_id: "t-1-x-1",
          author: "assistant",
          excerpt: "Release the posts?",
        },
      },
    });

    expect(tl.items).toHaveLength(1);
    const userItem = tl.items[0];
    expect(userItem.type).toBe("user");
    if (userItem.type === "user") {
      expect(userItem.text).toBe("Yes, go ahead.");
      expect(userItem.replyTo).toEqual({
        messageId: "t-1-x-1",
        author: "assistant",
        excerpt: "Release the posts?",
      });
    }

    const onJump = vi.fn();
    const sideNotice: NoticeItem = {
      type: "notice",
      id: "side-reply-1",
      kind: SIDE_THREAD_STARTED,
      text: "Check that branch too.",
      agentName: "",
      agentId: "",
      status: "",
      tsMs: 3_000,
      data: {
        side_id: "s-reply-1",
        reply_to: {
          message_id: "u-earlier",
          author: "user",
          excerpt: "Earlier request excerpt",
        },
      },
      resolved: "",
    };

    render(
      <DodaiosMessageActionsProvider
        value={{
          onReply: vi.fn(),
          reactions: {},
          onToggleReaction: vi.fn(),
          onJumpToMessage: onJump,
        }}
      >
        <DodaiosMessageRow item={userItem} onDecide={vi.fn()} />
        <DodaiosSideMessageRow item={sideNotice} />
      </DodaiosMessageActionsProvider>,
    );

    const quotes = screen.getAllByTestId("dodaios-reply-quote");
    expect(quotes).toHaveLength(2);
    expect(quotes[0].textContent).toContain("Dodaios");
    expect(quotes[0].textContent).toContain("Release the posts?");
    expect(quotes[1].textContent).toContain("You");
    expect(quotes[1].textContent).toContain("Earlier request excerpt");

    fireEvent.click(quotes[0]);
    expect(onJump).toHaveBeenCalledWith("t-1-x-1");
  });
});
