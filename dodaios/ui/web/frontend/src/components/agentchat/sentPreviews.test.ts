import { afterEach, describe, expect, it, vi } from "vitest";

import type { ChatAttachment } from "@/lib/agentChatApi";
import { revokePreview } from "./heldFiles";
import { outboxEntry, settleOutbox, withOutbox } from "./outbox";
import { EMPTY_TIMELINE, type UserItem } from "./reduce";
import {
  clearSentPreviews,
  forgetSentPreview,
  pendingPreviewFor,
  rememberSentPreviews,
  sentPreviewFor,
} from "./sentPreviews";

const file = (): ChatAttachment => ({
  name: "shot.png", reference: "@shot.png", kind: "image", detail: "", described_by: "vision", note: "",
});
const archive = (seq: number) => "/api/outputs/chat-media-" + seq + "/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
const receipt = (seq: number, text = ""): UserItem => ({
  type: "user", id: "u-" + seq, tsMs: 1_000 + seq, text,
  attachments: [{ name: "shot.png", kind: "image", describedBy: "vision", url: archive(seq) }],
});

describe("sentPreviews", () => {
  afterEach(() => {
    clearSentPreviews();
    vi.restoreAllMocks();
  });

  it("keeps the exact blob for a send, including after a same-name send in another chat", () => {
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const first = file();
    const second = file();
    rememberSentPreviews([first], { [first.reference]: "blob:first" });
    rememberSentPreviews([second], { [second.reference]: "blob:second" });
    const entry = outboxEntry("first", "look", [first], 1_000);
    const later = outboxEntry("second", "look", [second], 1_000);
    expect(entry.item.attachments[0].url).toBe("blob:first");
    expect(later.item.attachments[0].url).toBe("blob:second");
    expect(outboxEntry("third", "", [file()], 1_000).item.attachments[0].url).toBeUndefined();
    revokePreview("blob:first");
    expect(revoke).not.toHaveBeenCalled();
    const items = [receipt(1, "look")];
    expect(withOutbox(items, [entry], "first")).toBe(items);
    expect(sentPreviewFor(archive(1))).toBeUndefined(); // rendering is pure
    const waiting = settleOutbox([entry, later], "first", { ...EMPTY_TIMELINE, lastSeq: 1, items });
    expect(waiting).toEqual([later]);
    expect(sentPreviewFor(archive(1))).toBe("blob:first");
    forgetSentPreview("blob:first");
    expect(pendingPreviewFor(first)).toBeUndefined();
    expect(sentPreviewFor(archive(1))).toBeUndefined();
    expect(revoke).toHaveBeenCalledWith("blob:first");
    expect(pendingPreviewFor(second)).toBe("blob:second");
  });

  it("settles rapid picture-only sends once, excluding prior and already consumed receipts", () => {
    const first = file();
    const second = file();
    rememberSentPreviews([first], { [first.reference]: "blob:1" });
    rememberSentPreviews([second], { [second.reference]: "blob:2" });
    const one = outboxEntry("s", "", [first], 1_001, undefined, 1);
    const two = outboxEntry("s", "", [second], 1_002, undefined, 1);
    const history = { ...EMPTY_TIMELINE, lastSeq: 2, items: [receipt(1), receipt(2)] };
    const waiting = settleOutbox([one, two], "s", history);
    expect(sentPreviewFor(archive(1))).toBeUndefined();
    expect(sentPreviewFor(archive(2))).toBe("blob:1");
    expect(waiting.map(item => item.id)).toEqual([two.id]);
    expect(withOutbox(history.items, waiting, "s").at(-1)).toBe(two.item);
    expect(settleOutbox(waiting, "s", history)).toBe(waiting);
    expect(settleOutbox(waiting, "s", { ...history, lastSeq: 3, items: [...history.items, receipt(3)] })).toEqual([]);
    expect(sentPreviewFor(archive(3))).toBe("blob:2");
    expect(sentPreviewFor(archive(2))).toBe("blob:1");
  });

  it("never substitutes mutable workspace URLs for archived originals", () => {
    const shot = file();
    const url = "/api/agent-chat/attachments/file?reference=shot.png";
    rememberSentPreviews([shot], { [shot.reference]: url });
    const entry = outboxEntry("s", "", [shot], 1_000);
    expect(entry.item.attachments[0].url).toBe(url);
    expect(settleOutbox([entry], "s", { ...EMPTY_TIMELINE, lastSeq: 1, items: [receipt(1)] })).toEqual([]);
    expect(sentPreviewFor(archive(1))).toBeUndefined();
    rememberSentPreviews([shot], {});
    expect(pendingPreviewFor(shot)).toBeUndefined();
  });
});
