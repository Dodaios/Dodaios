import { createContext } from "react";
import { isRemoteMedia } from "@/components/agentchat/MediaPreview";
import type { Tile } from "@/components/agentchat/imageActivity";
import type { Call } from "@/components/agentchat/traceEntries";
import { workspaceRelativePath } from "@/components/agentic/editor/filePrefetch";
import { workspaceFileUrl } from "@/lib/agenticIdeApi";
import { folderViewId } from "@/store/panelWorkspace";

/** Only a local session can identify a folder for a path-only inspection. */
export const ThreadImageFolder = createContext("");

function workspacePictures(input: unknown, folder: string): string[] {
  if (!/^(?:[a-z]:[\\/]|\/(?!\/))/i.test(folder) || !input || typeof input !== "object") return [];
  const outer = input as Record<string, unknown>;
  const args = outer.arguments && typeof outer.arguments === "object"
    ? outer.arguments as Record<string, unknown> : outer;
  const paths = [args.path, args.file_path, args.filePath, args.image_path];
  for (const key of ["paths", "image_paths", "referenced_image_paths"]) {
    const list = args[key];
    if (Array.isArray(list)) paths.push(...list.slice(0, 20));
  }
  const urls: string[] = [];
  const workspace = folderViewId(folder);
  for (const value of paths) {
    if (typeof value !== "string" || value.length > 4096 || !/\.(?:png|jpe?g|gif|webp|avif)$/i.test(value)) continue;
    const path = value.replace(/\\/g, "/");
    const relative = /^(?:[a-z]:\/|\/)/i.test(path) ? workspaceRelativePath(path, folder) : path.replace(/^\.\//, "");
    // The workspace route checks the real target, including symlinks. Never
    // ask it for an outside-file grant, a URI or a parent directory.
    if (!relative || /[\x00-\x1f:]/.test(relative) || /^[\s/~]/.test(relative)
      || relative.split("/").includes("..")) continue;
    urls.push(workspaceFileUrl(workspace, relative));
  }
  return urls;
}

/**
 * Adapted from workEntriesViewedImages (pingdotgg/t3code @ 7d83e0c, MIT,
 * Copyright (c) 2026 T3 Tools Inc., see third_party/t3code/LICENSE).
 * A group keeps first-view order. A successful read wins over a pending
 * repeat. Only an archived upload or a real frame can be shown early.
 */
export function viewedImages(calls: readonly Call[], folder: string) {
  const images = new Map<string, Tile | null>();
  let waiting = false;
  for (const { block, status } of calls) {
    const image = block.image;
    if (image?.mode !== "inspect" || (status !== "done" && status !== "running")) continue;
    const live = status === "running";
    const frame = live && image.frame;
    const sources = frame ? [frame] : image.urls.length ? image.urls : workspacePictures(block.input, folder);
    if (live && !sources.length) waiting = true;
    for (const src of sources) {
      if (images.get(src)?.live === false) continue;
      images.set(src, live && !frame && !image.urls.length ? null : { src, mode: "inspect", live, draft: !!frame });
    }
  }
  const items = [...images.values()].filter((item): item is Tile => item !== null);
  return { items, pending: waiting || items.length < images.size || items.some(item => item.live) ? ["inspect" as const] : [] };
}

/**
 * The address of every picture in a call's media texts ("![image](<url>)")
 * that the app holds itself. A remote address is not drawn on the line: the
 * opened call lists it as a link (`MediaPreview`).
 */
export function pictureUrls(texts: readonly string[]): string[] {
  const urls: string[] = [];
  for (const text of texts) {
    for (const match of text.matchAll(/!\[[^\]]*\]\(<?([^)>\s]+)>?\)/g)) urls.push(match[1]);
  }
  // Status badges and logos are pictures of nothing the agent did.
  return [...new Set(urls.filter((url) => !/\.svg(?:[?#]|$)/i.test(url) && !/badge/i.test(url) && !isRemoteMedia(url)))];
}
