import { attachChatFiles } from "@/lib/agentChatApi";
import type { AgentChatStoreHook } from "@/store/agentChat";

export type Point = { x: number; y: number };
export type Region = { left: number; top: number; right: number; bottom: number };
export type Mark = Region & { comment: string };
export type EditTarget = { store: AgentChatStoreHook; sessionId: string };

const clamp = (n: number) => Math.min(1, Math.max(0, n));

export function relativePoint(rect: DOMRect, x: number, y: number): Point {
  return { x: clamp((x - rect.left) / rect.width), y: clamp((y - rect.top) / rect.height) };
}

export function region(a: Point, b: Point): Region {
  return {
    left: Math.min(a.x, b.x), top: Math.min(a.y, b.y),
    right: Math.max(a.x, b.x), bottom: Math.max(a.y, b.y),
  };
}

export function editRequest(instruction: string, marks: Mark[], width: number, height: number) {
  const regions = marks.map(({ left, top, right, bottom, comment }, i) => ({
    id: i + 1,
    xyxy: [Math.floor(left * width), Math.floor(top * height), Math.ceil(right * width), Math.ceil(bottom * height)],
    comment: comment.trim(),
  }));
  return instruction + "\n" + JSON.stringify({ width, height, regions });
}

export async function guideFile(image: HTMLImageElement, marks: Mark[]): Promise<File> {
  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 1600 / Math.max(image.naturalWidth, image.naturalHeight));
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Missing drawing context");
  const { width, height } = canvas;
  ctx.fillStyle = "white";
  ctx.fillRect(0, 0, width, height);
  ctx.drawImage(image, 0, 0, width, height);
  const r = Math.max(8, Math.round(Math.max(width, height) / 60));
  ctx.font = `bold ${r}px sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  marks.forEach(({ left, top, right, bottom }, index) => {
    const x = left * width, y = top * height;
    for (const [color, thickness] of [["white", 5], ["#0054d6", 3]] as const) {
      ctx.strokeStyle = color;
      ctx.lineWidth = thickness;
      ctx.strokeRect(x, y, (right - left) * width, (bottom - top) * height);
    }
    const cx = Math.min(width - r, x + r), cy = Math.min(height - r, y + r);
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fillStyle = "#0054d6";
    ctx.fill();
    ctx.fillStyle = "white";
    ctx.fillText(String(index + 1), cx, cy);
  });
  const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, "image/png"));
  if (!blob) throw new Error("Empty guide");
  return new File([blob], "regions.png", { type: blob.type });
}

export function allowsReferences({ store, sessionId }: EditTarget) {
  const { activeSessionId, activeSession, draft, catalog, liveModels, opening } = store.getState();
  const provider = catalog?.providers.find(p => p.id === draft.provider);
  const model = liveModels[draft.provider]?.find(m => m.id === draft.model)
    ?? provider?.curated_models?.find(m => m.id === draft.model);
  return activeSessionId === sessionId && !opening && !activeSession?.computer_id
    && !draft.cloudRepo && model?.vision !== false;
}

export async function submitEdit(target: EditTarget, files: File[], text: string, signal: AbortSignal) {
  const { store, sessionId } = target;
  const { draft, surface } = store.getState();
  if (signal.aborted || !allowsReferences(target)) return false;
  const attachments = await attachChatFiles({
    sessionId, surface, files, cwd: draft.cwd, provider: draft.provider,
  });
  if (signal.aborted || !allowsReferences(target) || store.getState().draft.provider !== draft.provider
    || store.getState().draft.model !== draft.model || store.getState().draft.accountId !== draft.accountId
    || attachments.length !== 2 || attachments.some(a => a.kind !== "image" || !a.reference)) return false;
  return await store.getState().send(text, attachments) === "sent";
}
