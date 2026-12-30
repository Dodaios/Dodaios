import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import * as clipboard from "@/lib/clipboard";
import { createAgentChatStore } from "@/store/agentChat";
import { AgentChatStoreProvider } from "../AgentChatStoreContext";
import { hideDraftBlocks } from "../draftFence";
import { EMPTY_TIMELINE, reduceEvents, type ToolBlock, type TurnItem } from "../reduce";
import { OutboundDraftCard } from "./OutboundDraftCard";

let seq = 0;
function ev(kind: string, payload: Record<string, unknown>): AgentChatEvent {
  return { seq: ++seq, ts_ms: 1000 + seq, kind, payload } as AgentChatEvent;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  seq = 0;
});

const MAIL_DRAFT_PREVIEW = {
  class: "mail",
  irreversible: true,
  compact: "To: support@githubsupport.com",
  draft: {
    is_draft: true,
    channel: "gmail",
    senders: [
      { address: "ruben.luetke10@gmail.com", channel: "gmail", label: "Gmail" },
      { address: "personaljarvis@agentmail.to", channel: "agentmail", label: "AgentMail" },
    ],
    reply_quote: "## Please do not write below this line ## Ruben, Thank you for contacting GitHub Support.",
    can_save_draft: true,
  },
  fields: [
    { key: "from", arg: "from", kind: "text", editable: true, value: "ruben.luetke10@gmail.com" },
    { key: "to", arg: "to", kind: "people", editable: true, value: "support@githubsupport.com", items: [{ text: "support@githubsupport.com", new: true }] },
    { key: "cc", arg: "cc", kind: "people", editable: true, value: "", items: [] },
    { key: "subject", arg: "subject", kind: "text", editable: true, value: "Re: [GitHub Support] Ticket #5119056" },
    { key: "body", arg: "body", kind: "multiline", editable: true, value: "Hi GitHub Support,\n\nFollowing up." },
  ],
};

function draftBlock(events: AgentChatEvent[]): ToolBlock {
  const tl = reduceEvents(EMPTY_TIMELINE, events);
  const turn = tl.items.find((item) => item.type === "turn") as TurnItem;
  return turn.blocks.find((b) => b.kind === "tool" && b.draft) as ToolBlock;
}

describe("draftFence", () => {
  it("hides completed and streaming jarvis-draft fences from assistant prose", () => {
    const full = 'Here is a draft.\n\n```jarvis-draft\n{"kind":"mail","body":"Hi"}\n```';
    expect(hideDraftBlocks(full)).toBe("Here is a draft.");
    const partial = 'Drafting...\n\n```jarvis-draft\n{"kind":"mail"';
    expect(hideDraftBlocks(partial)).toBe("Drafting...");
  });
});

describe("OutboundDraftCard", () => {
  it.each([
    ["message", { text: "See you soon" }, "Copy text", "See you soon"],
    ["call", { message: "About the workshop" }, "Copy text", "About the workshop"],
    ["share", { file: "Notes.pdf", role: "Reader" }, "Copy details", "Notes.pdf\nReader"],
    ["calendar", { title: "Meet", start: "10:00", location: "Hall" }, "Copy details", "10:00\nHall"],
  ] as const)("copies a %s from an older coding session without including recipients", async (kind, fields, label, expected) => {
    const copy = vi.spyOn(clipboard, "robustCopy").mockResolvedValue(true);
    const store = createAgentChatStore("agent");
    const block = draftBlock([
      ev("turn_started", { turn_id: "t1" }),
      ev("draft_required", {
        turn_id: "t1", draft_id: "d1", kind,
        preview: {
          class: kind, irreversible: true, draft: { is_draft: true },
          fields: Object.entries({ ...fields, to: "team@example.com" }).map(([key, value]) => ({
            key, arg: key, kind: "text", value, editable: true,
          })),
        },
      }),
    ]);
    render(<AgentChatStoreProvider store={store}><OutboundDraftCard standalone={block.draft} /></AgentChatStoreProvider>);
    expect(screen.queryByTestId("draft-send")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: label }));
    await screen.findByText("Copied");
    expect(copy).toHaveBeenCalledWith(expected);
  });

  it("shows a text an edit would not reach without offering to edit it", () => {
    const fixed = new Set(["to", "body"]);
    const preview = { ...MAIL_DRAFT_PREVIEW, fields: MAIL_DRAFT_PREVIEW.fields.map((f) => ({ ...f, editable: !fixed.has(f.key) })) };
    const block = draftBlock([
      ev("turn_started", { turn_id: "t1" }),
      ev("draft_required", { turn_id: "t1", draft_id: "d1", kind: "mail", preview }),
    ]);
    render(<AgentChatStoreProvider store={createAgentChatStore("jarvis")}><OutboundDraftCard standalone={block.draft} onResolveDraft={vi.fn()} /></AgentChatStoreProvider>);
    const locked = ["to", "cc", "subject", "body"].filter((key) => (screen.getByTestId(`draft-field-${key}`) as HTMLInputElement).disabled);
    expect(locked).toEqual(["to", "body"]);
  });

  it("honors a copy-only event without a session and preserves edited mail on clipboard failure", async () => {
    const copy = vi.spyOn(clipboard, "robustCopy").mockResolvedValueOnce(false).mockResolvedValue(true);
    const resolve = vi.fn();
    const block = draftBlock([
      ev("turn_started", { turn_id: "t1" }),
      ev("draft_required", { turn_id: "t1", draft_id: "local", kind: "mail", copy_only: true, preview: MAIL_DRAFT_PREVIEW }),
    ]);
    render(<OutboundDraftCard standalone={block.draft} onResolveDraft={resolve} />);
    expect(screen.queryByTestId("draft-split-toggle")).toBeNull();
    expect(screen.queryByTestId("draft-send")).toBeNull();
    const body = screen.getByTestId("draft-field-body") as HTMLTextAreaElement;
    fireEvent.change(body, { target: { value: "Keep my edits" } });
    fireEvent.click(screen.getByRole("button", { name: "Copy text" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/clipboard/i);
    expect(body.value).toBe("Keep my edits");
    fireEvent.click(screen.getByRole("button", { name: "Copy text" }));
    await screen.findByText("Copied");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(copy).toHaveBeenLastCalledWith("Keep my edits");
    fireEvent.change(screen.getByTestId("draft-field-subject"), { target: { value: "New subject" } });
    fireEvent.click(screen.getByRole("button", { name: "Copy subject" }));
    await screen.findByText("Copied");
    expect(copy).toHaveBeenLastCalledWith("New subject");
    expect(resolve).not.toHaveBeenCalled();
  });

  it("renders mail fields like the composer layout, edits inline, and saves draft via split menu", async () => {
    const resolveDraft = vi.fn().mockResolvedValue({ ok: true, draft_id: "d1", decision: "save_draft" });
    const store = createAgentChatStore("jarvis");
    store.setState({ activeSessionId: "s1" });
    const block = draftBlock([
      ev("turn_started", { turn_id: "t1" }),
      ev("draft_required", {
        turn_id: "t1",
        draft_id: "d1",
        kind: "mail",
        channel: "gmail",
        tool_name: "gmail",
        input: { action: "send_message", to: "support@githubsupport.com" },
        summary: "Re: [GitHub Support] Ticket #5119056",
        preview: MAIL_DRAFT_PREVIEW,
        hard_limit: "new_recipient",
      }),
    ]);

    render(
      <AgentChatStoreProvider store={store}>
        <OutboundDraftCard standalone={block.draft} onResolveDraft={resolveDraft} />
      </AgentChatStoreProvider>,
    );

    expect(screen.getByTestId("draft-reply-quote").textContent).toContain("GitHub Support");
    expect(screen.getByTestId("approval-preview-new")).toBeTruthy();

    // Switch sender, edit To, add Cc & Bcc, edit subject and body directly inline.
    fireEvent.click(screen.getByTestId("draft-field-from"));
    fireEvent.click(await screen.findByRole("option", { name: /personaljarvis@agentmail\.to/ }));
    fireEvent.change(screen.getByTestId("draft-field-cc"), { target: { value: "team@example.com" } });
    fireEvent.click(screen.getByTestId("draft-add-bcc"));
    fireEvent.change(screen.getByTestId("draft-field-bcc"), { target: { value: "archive@example.com" } });
    fireEvent.change(screen.getByTestId("draft-field-subject"), { target: { value: "Re: Ticket #5119056 updated" } });

    // Open split menu and click "Save as draft".
    fireEvent.click(screen.getByTestId("draft-split-toggle"));
    expect(screen.getByTestId("draft-split-menu")).toBeTruthy();
    fireEvent.click(screen.getByTestId("draft-save-draft"));

    await waitFor(() => expect(resolveDraft).toHaveBeenCalledTimes(1));
    expect(resolveDraft).toHaveBeenCalledWith("d1", "save_draft", {
      from: "personaljarvis@agentmail.to",
      cc: "team@example.com",
      bcc: "archive@example.com",
      subject: "Re: Ticket #5119056 updated",
    });
  });

  it("preserves user text and displays the alert when send fails", async () => {
    const resolveDraft = vi.fn().mockRejectedValue(new Error("The edited version was blocked: outbound-check: secret."));
    const store = createAgentChatStore("jarvis");
    store.setState({ activeSessionId: "s1" });
    const block = draftBlock([
      ev("turn_started", { turn_id: "t1" }),
      ev("draft_required", {
        turn_id: "t1",
        draft_id: "d2",
        kind: "mail",
        channel: "gmail",
        tool_name: "gmail",
        input: {},
        summary: "Test",
        preview: MAIL_DRAFT_PREVIEW,
      }),
    ]);

    render(
      <AgentChatStoreProvider store={store}>
        <OutboundDraftCard standalone={block.draft} onResolveDraft={resolveDraft} />
      </AgentChatStoreProvider>,
    );

    const body = screen.getByTestId("draft-field-body") as HTMLTextAreaElement;
    fireEvent.change(body, { target: { value: "Keep this edited draft text" } });
    fireEvent.click(screen.getByTestId("draft-send"));

    await waitFor(() => expect(screen.getByTestId("draft-error").textContent).toContain("secret"));
    expect(body.value).toBe("Keep this edited draft text");
  });

  it("enforces social character limits and settles with an open link", () => {
    const socialPreview = {
      class: "social",
      irreversible: true,
      compact: "Post",
      draft: { is_draft: true, channel: "x", senders: [], reply_quote: "", can_save_draft: false, max_chars: 20 },
      fields: [{ key: "text", arg: "text", kind: "multiline", editable: true, value: "Short post" }],
    };
    const store = createAgentChatStore("jarvis");
    store.setState({ activeSessionId: "s1" });
    const openBlock = draftBlock([
      ev("turn_started", { turn_id: "t1" }),
      ev("draft_required", {
        turn_id: "t1", draft_id: "d3", kind: "social", channel: "x",
        tool_name: "x", input: {}, summary: "Short post", preview: socialPreview,
      }),
    ]);

    const { rerender } = render(
      <AgentChatStoreProvider store={store}>
        <OutboundDraftCard standalone={openBlock.draft} />
      </AgentChatStoreProvider>,
    );

    expect(screen.getByTestId("draft-char-count").textContent).toBe("10 / 20");
    expect(screen.getByRole("button", { name: "Publish" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Copy text" })).toBeNull();
    expect((screen.getByTestId("draft-send") as HTMLButtonElement).disabled).toBe(false);
    fireEvent.change(screen.getByTestId("draft-field-text"), { target: { value: "Way too long for twenty chars!" } });
    expect((screen.getByTestId("draft-send") as HTMLButtonElement).disabled).toBe(true);

    const settledBlock = draftBlock([
      ev("turn_started", { turn_id: "t1" }),
      ev("draft_required", {
        turn_id: "t1", draft_id: "d3", kind: "social", channel: "x",
        tool_name: "x", input: {}, summary: "Short post", preview: socialPreview,
      }),
      ev("draft_resolved", {
        turn_id: "t1", draft_id: "d3", decision: "send", url: "https://x.com/i/status/123",
      }),
    ]);

    rerender(
      <AgentChatStoreProvider store={store}>
        <OutboundDraftCard standalone={settledBlock.draft} />
      </AgentChatStoreProvider>,
    );

    expect(screen.getByTestId("outbound-draft-settled").textContent).toContain("Sent");
    expect((screen.getByTestId("draft-settled-link") as HTMLAnchorElement).href).toBe("https://x.com/i/status/123");
  });
});
