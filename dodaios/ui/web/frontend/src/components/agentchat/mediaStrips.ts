/**
 * Grouping and extraction helpers for app-served images in chat Markdown.
 *
 * Consecutive image-only paragraphs (or multiple images in one paragraph)
 * collapse into a single horizontal thumbnail strip so multi-asset outputs
 * never turn into a tall vertical wall. Remote URLs, HTML pages, videos, and
 * unarchived local paths are never grouped into a strip.
 */
import { isRemoteMedia, isSvgMedia, mediaKind, safeMediaUrl, type GalleryImage } from "./MediaPreview";

export type { GalleryImage };

/** Height of every thumbnail tile inside a horizontal strip, in pixels. */
export const STRIP_TILE_HEIGHT = 104;
export const STRIP_MIN_TILE_WIDTH = 80;
export const STRIP_MAX_TILE_WIDTH = 192;
export const STRIP_GAP = 8;
/** Width of the compact `+N` overflow button (`w-14`), in pixels. */
export const STRIP_OVERFLOW_WIDTH = 56;
/** Fallback tile cap when the container has not been measured yet (e.g. jsdom). */
export const DEFAULT_STRIP_TILES = 6;

/** Expected outer pixel width of a strip tile (including its 1 px border) from natural dimensions. */
export function stripTileWidth(naturalWidth?: number, naturalHeight?: number): number {
  if (!naturalWidth || !naturalHeight) return STRIP_TILE_HEIGHT;
  const inner = Math.round((naturalWidth / naturalHeight) * (STRIP_TILE_HEIGHT - 2));
  return Math.max(STRIP_MIN_TILE_WIDTH, Math.min(STRIP_MAX_TILE_WIDTH, inner + 2));
}

/**
 * How many thumbnail tiles fit cleanly on one horizontal row of `containerWidth` px.
 * Returns `widths.length` when every image fits without an overflow tile; otherwise
 * reserves room for the `+N` tile and returns the highest count that fits (at least 1).
 */
export function computeVisibleStripCount(
  containerWidth: number,
  widths: readonly number[],
  fallbackMax = DEFAULT_STRIP_TILES,
): number {
  if (widths.length === 0) return 0;
  if (containerWidth <= 0) return Math.min(widths.length, fallbackMax);

  const totalAll = widths.reduce((sum, width) => sum + width, 0) + (widths.length - 1) * STRIP_GAP;
  if (totalAll <= containerWidth) return widths.length;

  let used = 0;
  let count = 0;
  for (let i = 0; i < widths.length; i += 1) {
    const step = (count > 0 ? STRIP_GAP : 0) + widths[i];
    if (used + step + STRIP_GAP + STRIP_OVERFLOW_WIDTH <= containerWidth) {
      used += step;
      count += 1;
    } else {
      break;
    }
  }
  return Math.max(1, count);
}

/** True only for images this app serves itself (or safe `data:image/*` URIs). */
export function isDrawableImageUrl(raw: string): boolean {
  const safe = safeMediaUrl(raw);
  if (!safe) return false;
  if (isRemoteMedia(safe) || isSvgMedia(safe)) return false;
  return mediaKind(safe) === "image";
}

interface MdastNode {
  type: string;
  url?: string;
  alt?: string | null;
  value?: string;
  children?: MdastNode[];
  data?: {
    hName?: string;
    hProperties?: Record<string, string>;
  };
}

/** Extract drawable images from a paragraph whose only non-whitespace content is images. */
function paragraphImages(node: MdastNode): GalleryImage[] | null {
  if (node.type !== "paragraph" || !node.children?.length) return null;
  const images: GalleryImage[] = [];
  for (const child of node.children) {
    if (child.type === "text" && !child.value?.trim()) continue;
    if (child.type === "break") continue;
    if (child.type === "image" && typeof child.url === "string" && isDrawableImageUrl(child.url)) {
      images.push({ src: child.url, label: (child.alt ?? "").trim() });
      continue;
    }
    return null;
  }
  return images.length > 0 ? images : null;
}

function groupContainer(container: MdastNode): void {
  const children = container.children;
  if (!children || children.length === 0) return;

  const next: MdastNode[] = [];
  let i = 0;
  while (i < children.length) {
    const first = paragraphImages(children[i]);
    if (!first) {
      if (children[i].children) groupContainer(children[i]);
      next.push(children[i]);
      i += 1;
      continue;
    }
    const collected: GalleryImage[] = [...first];
    let j = i + 1;
    while (j < children.length) {
      const more = paragraphImages(children[j]);
      if (!more) break;
      collected.push(...more);
      j += 1;
    }
    if (collected.length >= 2) {
      next.push({
        type: "mediaStrip",
        data: {
          hName: "div",
          hProperties: {
            "data-media-strip": JSON.stringify(collected),
          },
        },
        children: [],
      });
    } else {
      next.push(children[i]);
    }
    i = j;
  }
  container.children = next;
}

/** Remark plugin: merge consecutive drawable image paragraphs into a single strip node. */
export function remarkMediaStrips() {
  return (tree: MdastNode) => {
    groupContainer(tree);
  };
}

/** Safely decode the serialized strip payload attached by `remarkMediaStrips`. */
export function parseMediaStrip(raw: string, fallbackLabel: string): GalleryImage[] {
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    const out: GalleryImage[] = [];
    for (const entry of parsed) {
      if (!entry || typeof entry !== "object") continue;
      const src = (entry as { src?: unknown }).src;
      const label = (entry as { label?: unknown }).label;
      if (typeof src !== "string" || !isDrawableImageUrl(src)) continue;
      out.push({
        src,
        label: typeof label === "string" && label.trim() ? label.trim() : fallbackLabel,
      });
    }
    return out;
  } catch {
    return [];
  }
}

const FENCED_BLOCK = /^ {0,3}(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^ {0,3}\1[^\S\n]*$|(?![\s\S]))/gm;
const MARKDOWN_IMAGE = /!\[([^\]\n]*)\]\(\s*(?:<([^>\n]+)>|([^)\s]+))\s*\)/g;
const STANDALONE_IMAGE = /^!\[([^\]\n]*)\]\(\s*(?:<([^>\n]+)>|([^)\s]+))\s*\)$/;

/** All drawable images explicitly embedded in a Markdown message, in order, for gallery navigation. */
export function extractMarkdownImages(markdown: string, fallbackLabel: string): GalleryImage[] {
  if (!markdown.includes("![")) return [];
  const prose = markdown.includes("```") || markdown.includes("~~~")
    ? markdown.replace(FENCED_BLOCK, "")
    : markdown;
  const out: GalleryImage[] = [];
  for (const match of prose.matchAll(MARKDOWN_IMAGE)) {
    const src = (match[2] ?? match[3] ?? "").trim();
    if (!isDrawableImageUrl(src)) continue;
    const alt = (match[1] ?? "").trim();
    out.push({ src, label: alt || fallbackLabel });
  }
  return out;
}

/** If a Markdown block consists solely of one drawable image, return it; otherwise null. */
export function standaloneImageOf(markdown: string, fallbackLabel: string): GalleryImage | null {
  const match = STANDALONE_IMAGE.exec(markdown.trim());
  if (!match) return null;
  const src = (match[2] ?? match[3] ?? "").trim();
  if (!isDrawableImageUrl(src)) return null;
  const alt = (match[1] ?? "").trim();
  return { src, label: alt || fallbackLabel };
}
