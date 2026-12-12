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

const byName = new Map<string, string>();
const byServerUrl = new Map<string, string>();
const warmedServerUrls = new Set<string>();

function putBounded(map: Map<string, string>, key: string, url: string): void {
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

function warmServerImage(serverUrl: string): void {
  if (!serverUrl || serverUrl.startsWith("blob:") || serverUrl.startsWith("data:")) return;
  if (warmedServerUrls.has(serverUrl) || typeof Image === "undefined") return;
  if (warmedServerUrls.size >= MAX_SENT_PREVIEWS * 2) {
    const oldest = warmedServerUrls.values().next().value;
    if (oldest !== undefined) warmedServerUrls.delete(oldest);
  }
  warmedServerUrls.add(serverUrl);
  const img = new Image();
  img.decoding = "async";
  img.src = serverUrl;
}

/** Remember composer previews right as a message is sent so the sent bubble paints at 0 ms. */
export function rememberSentPreviews(previews: Record<string, string>): void {
  for (const [name, url] of Object.entries(previews)) {
    if (!name || !url) continue;
    putBounded(byName, name, url);
  }
}

/**
 * Return an already-loaded preview URL for a just-sent image attachment, if one
 * is on hand. When `serverUrl` is supplied, bind the pair so later attachments
 * with the same filename never overwrite this bubble's picture, and warm the
 * canonical server URL in the background for immutable HTTP caching.
 */
export function sentPreviewFor(name: string, serverUrl?: string): string | undefined {
  if (serverUrl) {
    const bound = byServerUrl.get(serverUrl);
    if (bound) return bound;
  }
  const preview = byName.get(name);
  if (!preview) return undefined;
  if (serverUrl && serverUrl !== preview) {
    putBounded(byServerUrl, serverUrl, preview);
    warmServerImage(serverUrl);
  }
  return preview;
}

/** Drop a preview URL that failed to load so callers fall back to the server URL. */
export function forgetSentPreview(url: string): void {
  for (const [key, value] of byServerUrl) {
    if (value === url) {
      byServerUrl.delete(key);
      revokePreview(value);
    }
  }
  for (const [key, value] of byName) {
    if (value === url) {
      byName.delete(key);
      revokePreview(value);
    }
  }
}

/** Test helper: release every remembered preview and reset warmup state. */
export function clearSentPreviews(): void {
  for (const url of byServerUrl.values()) revokePreview(url);
  for (const url of byName.values()) revokePreview(url);
  byServerUrl.clear();
  byName.clear();
  warmedServerUrls.clear();
}
