/**
 * The web links a thread's agent named in its answers, for the overview card.
 *
 * A link is what the answer shows as one: a Markdown link, a bare address in
 * the text, or a code span that holds nothing but an address (the dev server
 * the agent started). Addresses inside a code block are examples and config,
 * not links, and a picture is not a link either. Pure: read from the
 * conversation the window already holds.
 */

import type { TextBlock, TimelineItem } from "@/components/agentchat/reduce";
import { webUrl } from "@/components/agentchat/webLinks";

export interface ThreadLink {
  /** The address as the answer wrote it. */
  url: string;
  /** The words the answer gave the link; "" for a bare address. */
  written: string;
}

/** `[words](address "title")`, with one level of brackets inside the address; a leading `!` makes it a picture. */
const MARKDOWN_LINK = /(!?)\[([^\]\n]*)\]\(\s*<?(https?:\/\/[^\s()<>]+(?:\([^\s()<>]*\)[^\s()<>]*)*)>?(?:\s[^)\n]*)?\)/g;
const CODE_SPAN = /`([^`\n]*)`/g;
const BARE_ADDRESS = /https?:\/\/[^\s<>"'`[\]]+/g;
/** What ends a sentence, not an address. */
const TRAILING = new Set([".", ",", ";", ":", "!", "?", "*", "_", "~"]);

/** The text without its code blocks; one left open (an answer still arriving) hides the rest. */
function outsideFences(text: string): string {
  const kept: string[] = [];
  let fence = "";
  for (const line of text.split("\n")) {
    const mark = /^\s{0,3}(`{3,}|~{3,})/.exec(line)?.[1] ?? "";
    if (fence) {
      if (mark && mark[0] === fence[0] && mark.length >= fence.length) fence = "";
    } else if (mark) fence = mark;
    else kept.push(line);
  }
  return kept.join("\n");
}

/** A bare address ends before the sentence's own punctuation and a bracket it never opened. */
function trimAddress(found: string): string {
  let url = found;
  for (;;) {
    const last = url[url.length - 1];
    if (TRAILING.has(last)) url = url.slice(0, -1);
    else if (last === ")" && url.split(")").length > url.split("(").length) url = url.slice(0, -1);
    else return url;
  }
}

/** Words without the marks that only style them. */
function plainWords(label: string): string {
  return label.replace(/[*_~`]/g, "").replace(/\s+/g, " ").trim();
}

/** The links one answer names, in the order it names them. */
export function linksIn(text: string): ThreadLink[] {
  if (!text.includes("http")) return [];
  const out: ThreadLink[] = [];
  const add = (url: string, written: string) => { if (webUrl(url)) out.push({ url, written }); };
  const blank = (match: string) => " ".repeat(match.length);
  let rest = outsideFences(text).replace(MARKDOWN_LINK, (match, picture: string, label: string, url: string) => {
    if (!picture) add(url, plainWords(label));
    return blank(match);
  });
  rest = rest.replace(CODE_SPAN, (match, code: string) => {
    const address = code.trim();
    if (/^https?:\/\/\S+$/.test(address)) add(address, "");
    return blank(match);
  });
  for (const match of rest.matchAll(BARE_ADDRESS)) add(trimAddress(match[0]), "");
  return out;
}

/** An answer's links are read once: a block keeps its identity until its text changes. */
const FOUND = new WeakMap<TextBlock, ThreadLink[]>();

/** One address however it was written: no fragment, no closing slash. */
function addressKey(url: string): string {
  const parsed = webUrl(url);
  if (!parsed) return url;
  return `${parsed.protocol}//${parsed.host.toLowerCase()}${parsed.pathname.replace(/\/+$/, "")}${parsed.search}`;
}

/**
 * Every web link the thread's agent named, each address once, the one named
 * last on top. An address named both bare and with words keeps the words.
 */
export function threadLinks(items: readonly TimelineItem[]): ThreadLink[] {
  const byAddress = new Map<string, ThreadLink>();
  for (const item of items) {
    if (item.type !== "turn") continue;
    for (const block of item.blocks) {
      // A `steer-` block is a message the person sent into the running turn.
      if (block.kind !== "text" || block.id.startsWith("steer-")) continue;
      let found = FOUND.get(block);
      if (!found) {
        found = linksIn(block.text);
        FOUND.set(block, found);
      }
      for (const link of found) {
        const key = addressKey(link.url);
        const before = byAddress.get(key);
        // Named again: it moves to the end, which is the top of the list.
        byAddress.delete(key);
        byAddress.set(key, link.written || !before ? link : before);
      }
    }
  }
  return [...byAddress.values()].reverse();
}

/** Whether a link leads to this address or to a page under it (a pull request's files, its checks). */
export function leadsInto(url: string, address: string): boolean {
  if (!address) return false;
  const key = addressKey(url);
  const base = addressKey(address);
  return key === base || key.startsWith(`${base}/`);
}
