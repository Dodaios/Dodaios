import { isRemoteMedia } from "@/components/agentchat/MediaPreview";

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
  return urls.filter((url) => !/\.svg(?:[?#]|$)/i.test(url) && !/badge/i.test(url) && !isRemoteMedia(url));
}
