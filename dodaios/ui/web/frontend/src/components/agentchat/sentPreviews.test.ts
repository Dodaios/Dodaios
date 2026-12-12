import { afterEach, describe, expect, it, vi } from "vitest";

import { revokePreview } from "./heldFiles";
import { outboxEntry } from "./outbox";
import {
  clearSentPreviews,
  forgetSentPreview,
  rememberSentPreviews,
  sentPreviewFor,
} from "./sentPreviews";

describe("sentPreviews", () => {
  afterEach(() => {
    clearSentPreviews();
    vi.restoreAllMocks();
  });

  it("bridges a composer blob preview into the outbox and the recorded server URL", () => {
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const blob = "blob:http://localhost/shot-1";
    rememberSentPreviews({ "shot.png": blob });

    // Outbox picks up the preview URL immediately so the optimistic bubble draws the image.
    const entry = outboxEntry("s1", "look", [
      { name: "shot.png", reference: "@shot.png", kind: "image", detail: "", described_by: "vision", note: "" },
    ], 1_000);
    expect(entry.item.attachments[0]?.url).toBe(blob);

    // Composer releasing its held files does not revoke the blob while sentPreviews retains it.
    revokePreview(blob);
    expect(revoke).not.toHaveBeenCalled();

    // Server user_message binds its canonical URL to the already-decoded blob.
    const serverUrl = "/api/outputs/chat-media-aaa/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
    expect(sentPreviewFor("shot.png", serverUrl)).toBe(blob);

    // A later send with the same filename gets its own blob without overwriting the earlier bubble.
    const blob2 = "blob:http://localhost/shot-2";
    rememberSentPreviews({ "shot.png": blob2 });
    expect(sentPreviewFor("shot.png", serverUrl)).toBe(blob);
    expect(sentPreviewFor("shot.png", "/api/outputs/chat-media-bbb/files/tasks/chat/artifacts/files/media.png/download?disposition=inline")).toBe(blob2);
  });

  it("drops a broken preview on forgetSentPreview and revokes evicted blobs", () => {
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const blob = "blob:http://localhost/broken-1";
    const serverUrl = "/api/outputs/chat-media-ccc/files/tasks/chat/artifacts/files/media.png/download?disposition=inline";
    rememberSentPreviews({ "broken.png": blob });
    expect(sentPreviewFor("broken.png", serverUrl)).toBe(blob);

    // Composer drops its own reference, then the preview fails and is forgotten.
    revokePreview(blob);
    forgetSentPreview(blob);
    expect(sentPreviewFor("broken.png", serverUrl)).toBeUndefined();
    expect(revoke).toHaveBeenCalledWith(blob);
  });
});
