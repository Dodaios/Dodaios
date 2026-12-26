import { hideAskBlocks } from "./askFence";
import { hideDraftBlocks } from "./draftFence";
import { hideMeetingPass } from "./meetingPass";
import { hideNextBlocks } from "./nextFence";
import type { TextBlock } from "./reduce";

/** A text block without the fenced blocks a card or the composer shows instead. */
export function textBlock(id: string, raw: string, tsMs?: number, phase?: "commentary"): TextBlock {
  const text = hideMeetingPass(hideNextBlocks(hideDraftBlocks(hideAskBlocks(raw))));
  const at = tsMs ? { tsMs } : {};
  const tag = phase ? { phase } : {};
  return text === raw ? { kind: "text", id, text, ...at, ...tag } : { kind: "text", id, text, raw, ...at, ...tag };
}
