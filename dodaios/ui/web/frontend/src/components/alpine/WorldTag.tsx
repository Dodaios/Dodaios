import { useLayoutEffect, useState, type CSSProperties, type RefObject } from "react";
import { decodedFrameRect } from "./streamPick";

export interface WorldMarker {
  plotId: string;
  id: string;
  x: number;
  y: number;
}

/** Never trust labels or asset references from the stream. Its only authority
 * is the projection of opaque handles that this connection has already sent. */
export function resolveMarkers(markers: unknown[], handles: ReadonlyMap<string, { plotId: string; id: string }>) {
  const resolved: WorldMarker[] = [];
  for (const raw of markers.slice(0, 24)) {
    if (!raw || typeof raw !== "object") continue;
    const { handle, x, y } = raw as Record<string, unknown>;
    const piece = typeof handle === "string" && handles.get(handle);
    if (!piece || typeof x !== "number" || typeof y !== "number" ||
        !Number.isFinite(x) || !Number.isFinite(y) || x < 0 || x >= 1 || y < 0 || y >= 1) continue;
    resolved.push({ ...piece, x, y });
  }
  return resolved;
}

export function WorldTag({ host, marker, label }: {
  host: RefObject<HTMLDivElement>;
  marker: WorldMarker;
  label: string;
}) {
  const [frame, setFrame] = useState<CSSProperties | null>(null);
  useLayoutEffect(() => {
    const element = host.current;
    if (!element) return;
    let video: HTMLVideoElement | null = null;
    function measure() {
      const bounds = element!.getBoundingClientRect();
      const image = video && decodedFrameRect(video);
      setFrame(image && bounds.width && bounds.height ? {
        left: `${100 * (image.left - bounds.left) / bounds.width}%`,
        top: `${100 * (image.top - bounds.top) / bounds.height}%`,
        width: `${100 * image.width / bounds.width}%`,
        height: `${100 * image.height / bounds.height}%`,
      } : null);
    }
    const resize = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    function bind() {
      const next = element!.querySelector("video");
      if (next !== video) {
        if (video) {
          resize?.unobserve(video);
          video.removeEventListener("resize", measure);
          video.removeEventListener("loadedmetadata", measure);
        }
        video = next;
        if (video) {
          resize?.observe(video);
          video.addEventListener("resize", measure);
          video.addEventListener("loadedmetadata", measure);
        }
      }
      measure();
    }
    const children = new MutationObserver(bind);
    children.observe(element, { childList: true, subtree: true });
    resize?.observe(element);
    bind();
    return () => {
      children.disconnect();
      resize?.disconnect();
      video?.removeEventListener("resize", measure);
      video?.removeEventListener("loadedmetadata", measure);
    };
  }, [host]);
  return frame && <div className="alpine-tag-frame" style={frame} aria-hidden="true">
    <span className="alpine-world-tag" data-testid="alpine-world-tag"
      style={{ left: `${100 * marker.x}%`, top: `${100 * marker.y}%` }}>{label}</span>
  </div>;
}
