/** CSS uses object-fit: contain. The player can also size the video itself,
 * so use its actual DOM rectangle and the intrinsic decoded frame dimensions. */
export function decodedFrameRect(video: HTMLVideoElement) {
  const bounds = video.getBoundingClientRect();
  if (!video.videoWidth || !video.videoHeight || !bounds.width || !bounds.height) return null;
  const scale = Math.min(bounds.width / video.videoWidth, bounds.height / video.videoHeight);
  const width = video.videoWidth * scale;
  const height = video.videoHeight * scale;
  return { left: bounds.left + (bounds.width - width) / 2,
    top: bounds.top + (bounds.height - height) / 2, width, height };
}

export function framePoint(video: HTMLVideoElement, clientX: number, clientY: number) {
  const frame = decodedFrameRect(video);
  if (!frame) return null;
  const x = (clientX - frame.left) / frame.width;
  const y = (clientY - frame.top) / frame.height;
  return x >= 0 && x < 1 && y >= 0 && y < 1 ? { x, y } : null;
}

/** Leave all ordinary camera and Pixel Streaming controls in place. Only a
 * primary tap within the frame becomes an explicit native scene query. */
export function listenForFramePick(host: HTMLElement, pick: (point: { x: number; y: number }) => void) {
  const controller = new AbortController();
  const options = { signal: controller.signal, capture: true };
  let start: { id: number; x: number; y: number } | undefined;
  const cancel = () => { start = undefined; };
  host.addEventListener("pointerdown", event => {
    const video = host.querySelector("video");
    start = event.isPrimary && event.button === 0 && video && framePoint(video, event.clientX, event.clientY)
      ? { id: event.pointerId, x: event.clientX, y: event.clientY }
      : undefined;
  }, options);
  function isTap(event: PointerEvent) {
    return start?.id === event.pointerId && Math.hypot(event.clientX - start.x, event.clientY - start.y) <= 6;
  }
  host.addEventListener("pointermove", event => { if (!isTap(event)) cancel(); }, options);
  host.addEventListener("pointerup", event => {
    const accept = event.button === 0 && event.isPrimary && isTap(event);
    cancel();
    const video = host.querySelector("video");
    const point = accept && video ? framePoint(video, event.clientX, event.clientY) : null;
    if (point) pick(point);
  }, options);
  host.addEventListener("pointercancel", cancel, options);
  host.addEventListener("pointerleave", cancel, { signal: controller.signal });
  return () => controller.abort();
}
