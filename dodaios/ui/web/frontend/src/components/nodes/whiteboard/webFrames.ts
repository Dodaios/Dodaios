import { CaptureUpdateAction } from "@excalidraw/excalidraw";
import type { ExcalidrawImperativeAPI } from "@excalidraw/excalidraw/types";

/** Element types a board does not keep: they frame the web (see the plan's scene). */
export const WEB_TOOLS = new Set(["embeddable", "iframe", "magicframe"]);

export function withoutWebFrames<T extends { type: string }>(elements: readonly T[]): T[] {
  return elements.filter((element) => !WEB_TOOLS.has(element.type));
}

/** Takes web frames off the board; `true` when there were some. The editor then reports the scene without them. */
export function dropWebFrames(editor: ExcalidrawImperativeAPI | null, elements: readonly { type: string }[]): boolean {
  const kept = withoutWebFrames(elements);
  if (!editor || kept.length === elements.length) return false;
  editor.updateScene({ elements: kept as never, captureUpdate: CaptureUpdateAction.NEVER });
  return true;
}
