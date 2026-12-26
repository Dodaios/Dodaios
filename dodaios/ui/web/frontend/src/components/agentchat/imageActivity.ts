import type { ToolBlock, TurnBlock, TurnStatus } from "./reduce";

type Mode = "inspect" | "generate";
export interface CallImage {
  mode: Mode;
  urls: string[];
  frame?: string;
}

// Accept only the two exact receipt shapes issued by the chat archive.
// A tool's input, its free text and remote addresses never become img sources.
const archive = /^\/api\/outputs\/chat-media-[a-f0-9]{24}\/files\/tasks\/chat\/artifacts\/files\/media\.(?:png|jpe?g|gif|webp|avif)\/download\?disposition=inline$/;
const recovered = /^\/api\/outputs\/\d{8}T\d{6}__generated-image__[a-f0-9]{16}\/files\/tasks\/chat\/artifacts\/files\/generated-image\.png\/download\?disposition=inline$/;

export function callImage(p: Record<string, unknown>, previous?: CallImage): { image?: CallImage } {
  if (p.is_error) return {};
  const mode = previous?.mode ?? p.image_mode;
  if (mode !== "inspect" && mode !== "generate") return {};
  const urls = Array.isArray(p.image_urls)
    ? p.image_urls.filter((value): value is string => typeof value === "string" && archive.test(value)) : [];
  return { image: { mode, urls: urls.length ? urls : previous?.urls ?? [] } };
}

export function previewFrame(value: unknown): value is string {
  return typeof value === "string" && value.length <= 4_000_032
    && /^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(value);
}

export function clearFrame(block: TurnBlock): TurnBlock {
  if (block.kind !== "tool" || !block.image?.frame) return block;
  const { mode, urls } = block.image;
  return { ...block, image: { mode, urls } };
}

export interface Tile {
  src: string;
  mode: Mode;
  live: boolean;
  draft: boolean;
}

export type InspectionPlacement = "turn" | "work";

export function imageActivity(blocks: TurnBlock[], status: TurnStatus, inspections: InspectionPlacement = "turn") {
  const tiles = new Map<string, Tile>();
  const grouped = new Set<string>();
  const pending = new Set<Mode>();
  const receipts = new Map<TurnBlock, string>();
  const inline = new Set<string>();

  function collect(block: ToolBlock, running: boolean) {
    const { image, subagent } = block;
    if (subagent) {
      for (const child of subagent.blocks) {
        if (child.kind === "tool") collect(child, running && subagent.status === "running");
      }
    }
    if (!image || block.isError || block.approval?.decision === "deny") return;
    if (inspections === "work" && image.mode === "inspect") {
      // The work group owns these, including when its parent turn is folded.
      for (const src of image.urls) grouped.add(src);
      return;
    }
    const live = running && block.output === null;
    if (!live && block.output === null) return;
    if (live) pending.add(image.mode);
    const frame = live && image.frame;
    for (const src of frame ? [frame] : image.urls) {
      if (!tiles.get(src)?.live) tiles.set(src, { src, mode: image.mode, live, draft: !!frame });
    }
  }

  for (const block of blocks) {
    if (block.kind === "tool") collect(block, status === "running");
    if (block.kind !== "text" || !block.text.includes("/api/outputs/")) continue;
    const text = block.text.trim();
    const src = /^!\[[^\]]*\]\(<?([^)>]+)>?\)/.exec(text)?.[1];
    if (src && block.id.startsWith("generated-image-") && recovered.test(src)
      && text === "![generated-image.png](" + src + ")\n\n[generated-image.png](" + src.split("?")[0] + ")") {
      receipts.set(block, src);
      tiles.set(src, { src, mode: "generate", live: false, draft: false });
    } else if (src && block.id.startsWith("media-") && text === "![image](<" + src + ">)") {
      receipts.set(block, src);
    } else {
      for (const match of text.matchAll(/!\[[^\]]*\]\(<?(\/api\/outputs\/[^)>]+)>?\)/g)) inline.add(match[1]);
    }
  }
  // An authored inline answer wins over its automatic delivery receipt.
  const hidden = new Set<string>();
  for (const [block, src] of receipts) {
    if (block.kind === "text" && (tiles.has(src) || grouped.has(src))) hidden.add(block.id);
  }
  const visible = hidden.size ? blocks.filter(block => block.kind !== "text" || !hidden.has(block.id)) : blocks;
  const items = [...tiles.values()].filter(tile => !inline.has(tile.src));
  // Keep the result where the draft was, ahead of earlier inspected inputs.
  items.sort((a, b) => Number(b.live) - Number(a.live) || Number(b.mode === "generate") - Number(a.mode === "generate"));
  return { visible, hidden, items, pending: [...pending], generated: items.some(item => item.mode === "generate" && !item.live) };
}
