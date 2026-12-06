/** Map the displayed object-fit image, excluding letterboxing, into page CSS pixels. */
export function browserPoint(canvas: HTMLCanvasElement, clientX: number, clientY: number) {
  const box = canvas.getBoundingClientRect();
  const { width, height } = canvas;
  if (![box.width, box.height, width, height].every((v) => Number.isFinite(v) && v > 0)) return null;
  const scale = Math.min(box.width / width, box.height / height);
  const px = (clientX - box.left - (box.width - width * scale) / 2) / scale;
  const py = (clientY - box.top - (box.height - height * scale) / 2) / scale;
  if (![px, py].every(Number.isFinite) || px < 0 || py < 0 || px >= width || py >= height) return null;
  const cssW = Number(canvas.dataset.browserCssWidth);
  const cssH = Number(canvas.dataset.browserCssHeight);
  const x = Number.isFinite(cssW) && cssW > 0 ? (px * cssW) / width : px;
  const y = Number.isFinite(cssH) && cssH > 0 ? (py * cssH) / height : py;
  const geometry = canvas.dataset.browserGeometryId;
  return { x, y, ...(geometry ? { geometry_id: geometry } : {}) };
}
