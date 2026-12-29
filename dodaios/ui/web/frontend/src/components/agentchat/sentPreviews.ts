import type { ChatAttachment } from "@/lib/agentChatApi";
import { retainPreview, revokePreview } from "./heldFiles";

/**
 * Short-lived, bounded LRU bridge from composer attachment previews (`blob:` or
 * already-cached attachment URLs) to the sent message bubble.
 *
 * When the person presses Send, the browser already holds the decoded picture
 * bytes in memory. Without this bridge, the sent bubble discards that preview
 * and waits for a brand-new HTTP fetch of `/api/outputs/chat-media-...`, leaving
 * an empty placeholder while the turn starts.
 *
 * Both maps are strictly capped so memory stays flat across long sessions, and
 * `blob:` URLs are ref-counted through `heldFiles.ts` so they are revoked cleanly
 * once evicted and no longer held by any draft or recall buffer.
 */
const MAX_SENT_PREVIEWS = 24;

const byAttachment = new Map<ChatAttachment, string>();
const byServerUrl = new Map<string, string>();

function putBounded<K>(map: Map<K, string>, key: K, url: string): void {
  const existing = map.get(key);
  if (existing === url) {
    map.delete(key);
    map.set(key, url);
    return;
  }
  retainPreview(url);
  if (existing !== undefined) {
    map.delete(key);
    revokePreview(existing);
  }
  map.set(key, url);
  while (map.size > MAX_SENT_PREVIEWS) {
    const oldestKey = map.keys().next().value;
    if (oldestKey === undefined) break;
    const oldestUrl = map.get(oldestKey);
    map.delete(oldestKey);
    if (oldestUrl !== undefined) revokePreview(oldestUrl);
  }
}

/** The exact objects travel with one send, even while a new chat is being created. */
export function rememberSentPreviews(attachments: readonly ChatAttachment[], previews: Record<string, string>): void {
  for (const file of attachments) {
    const url = Object.hasOwn(previews, file.reference) ? previews[file.reference] : undefined;
    if (url) putBounded(byAttachment, file, url);
    else {
      const previous = byAttachment.get(file);
      if (previous) revokePreview(previous);
      byAttachment.delete(file);
    }
  }
}

export function pendingPreviewFor(file: ChatAttachment): string | undefined {
  return byAttachment.get(file);
}

/** An editable workspace path must never stand in for an immutable receipt. */
export function bindSentPreview(serverUrl: string, preview: string): void {
  if (!preview.startsWith("blob:") || !serverUrl.startsWith("/api/outputs/chat-media-")) return;
  if (!byServerUrl.has(serverUrl) && [...byAttachment.values()].includes(preview)) {
    putBounded(byServerUrl, serverUrl, preview);
  }
}

export function sentPreviewFor(serverUrl: string): string | undefined {
  return byServerUrl.get(serverUrl);
}

/** Drop a preview URL that failed to load so callers fall back to the server URL. */
export function forgetSentPreview(url: string): void {
  for (const [key, value] of byServerUrl) {
    if (value === url) {
      byServerUrl.delete(key);
      revokePreview(value);
    }
  }
  for (const [key, value] of byAttachment) {
    if (value === url) {
      byAttachment.delete(key);
      revokePreview(value);
    }
  }
}

/** Test helper: release every remembered preview. */
export function clearSentPreviews(): void {
  for (const url of byServerUrl.values()) revokePreview(url);
  for (const url of byAttachment.values()) revokePreview(url);
  byServerUrl.clear();
  byAttachment.clear();
}
