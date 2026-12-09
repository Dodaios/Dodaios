/**
 * Grouping and extraction helpers for app-served images in chat Markdown.
 *
 * Consecutive image-only paragraphs (or multiple images in one paragraph)
 * collapse into a single horizontal thumbnail strip so multi-asset outputs
 * never turn into a tall vertical wall. Remote URLs, HTML pages, videos, and
 * unarchived local paths are never grouped into a strip.
 */
import { isRemoteMedia, mediaKind, safeMediaUrl, type GalleryImage } from "./MediaPreview";

export type { GalleryImage };

/** True only for images this app serves itself (or safe `data:image/*` URIs). */
export function isDrawableImageUrl(raw: string): boolean {
  const safe = safeMediaUrl(raw);
  if (!safe) return false;
  if (isRemoteMedia(safe)) return false;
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
