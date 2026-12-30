/**
 * How the chat names a web link: the website's name for the hover card, and a
 * short name for the link itself when the answer wrote the bare address.
 *
 * A link the assistant gave its own words (`[Dodaios repo](https://…)`) keeps
 * them. A bare address (`https://www.reddit.com/r/LocalLLaMA/comments/1x/local_first_tool/`)
 * is shortened to the few words that say what it is (`Local first tool`); the
 * full address stays one hover away.
 */

/** Named websites: the name a person knows them by. Keys are hosts without `www.`. */
const SITE_NAMES: Record<string, string> = {
  "x.com": "X",
  "twitter.com": "X",
  "github.com": "GitHub",
  "gist.github.com": "GitHub Gist",
  "gitlab.com": "GitLab",
  "reddit.com": "Reddit",
  "old.reddit.com": "Reddit",
  "news.ycombinator.com": "Hacker News",
  "ycombinator.com": "Y Combinator",
  "youtube.com": "YouTube",
  "youtu.be": "YouTube",
  "m.youtube.com": "YouTube",
  "linkedin.com": "LinkedIn",
  "wikipedia.org": "Wikipedia",
  "medium.com": "Medium",
  "stackoverflow.com": "Stack Overflow",
  "producthunt.com": "Product Hunt",
  "instagram.com": "Instagram",
  "facebook.com": "Facebook",
  "tiktok.com": "TikTok",
  "threads.net": "Threads",
  "bsky.app": "Bluesky",
  "discord.com": "Discord",
  "discord.gg": "Discord",
  "huggingface.co": "Hugging Face",
  "npmjs.com": "npm",
  "pypi.org": "PyPI",
  "arxiv.org": "arXiv",
  "substack.com": "Substack",
  "docs.google.com": "Google Docs",
  "drive.google.com": "Google Drive",
  "google.com": "Google",
  "maps.google.com": "Google Maps",
  "apps.apple.com": "App Store",
  "apple.com": "Apple",
  "amazon.com": "Amazon",
  "amazon.de": "Amazon",
  "notion.so": "Notion",
  "figma.com": "Figma",
  "vercel.com": "Vercel",
  "spotify.com": "Spotify",
  "open.spotify.com": "Spotify",
};

/** The longest short name drawn in the text; longer ones end in an ellipsis. */
export const MAX_LABEL_CHARS = 56;

export interface WebLinkInfo {
  /** The address to open, as written. */
  url: string;
  /** Host without `www.`. Its logo is the one of its named website ({@link iconSite}), if it has one. */
  host: string;
  /** The website's name: a known name (`Reddit`) or the host. */
  site: string;
  /** What the link shows; null keeps the words the answer wrote. */
  label: string | null;
  /** Short words that depend on the language; see {@link shortLabel}. */
  kind?: { type: "x_post"; user: string } | { type: "video" } | { type: "discussion" };
}

/** The address as a URL when it is a web address (http or https), else null. */
export function webUrl(href: string): URL | null {
  if (!/^https?:\/\//i.test(href)) return null;
  try {
    const url = new URL(href);
    return url.hostname ? url : null;
  } catch {
    return null;
  }
}

export function bareHost(url: URL): string {
  return url.hostname.toLowerCase().replace(/^www\./, "").replace(/\.$/, "");
}

/** Valid public-style host name: letters, digits, dots and dashes, with a dot. */
const HOST_RE = /^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$/;

/** Common two-label public suffixes (kept equal with `link_icon_routes.py` by a test). */
const MULTI_PART_TLDS = new Set<string>(
  (
    "ac.at ac.jp ac.uk co.id co.il co.in co.jp co.kr co.nz co.th co.uk co.za " +
    "com.ar com.au com.br com.cn com.hk com.mx com.my com.ph com.pl com.sg com.tr com.tw " +
    "com.ua com.vn edu.au edu.cn go.jp gov.au gov.br gov.uk govt.nz gv.at ne.jp " +
    "net.au net.in or.at or.jp or.kr org.au org.br org.cn org.in org.nz org.uk org.za"
  ).split(" "),
);

/** Local and RFC 2606 / RFC 6761 reserved TLDs that never resolve to a public site. */
const NON_PUBLIC_TLDS = new Set<string>(
  "alt arpa corp example home internal intranet invalid lan local localdomain localhost onion private test".split(" "),
);

/** Whether the list names this host itself (an own entry, not something every object has). */
function isNamed(host: string): boolean {
  return Object.prototype.hasOwnProperty.call(SITE_NAMES, host);
}

/** The named website entry for a host, or its direct parent, else null. */
function namedSite(host: string): string | null {
  if (isNamed(host)) return host;
  const parent = host.split(".").slice(1).join(".");
  return parent.includes(".") && isNamed(parent) ? parent : null;
}

/** The registrable apex domain (`eTLD+1`) of a public host, else null. */
export function apexDomain(host: string): string | null {
  const clean = host.trim().toLowerCase().replace(/^www\./, "").replace(/\.$/, "");
  if (!HOST_RE.test(clean)) return null;
  const labels = clean.split(".");
  if (labels.length < 2 || NON_PUBLIC_TLDS.has(labels[labels.length - 1])) return null;
  const lastTwo = labels.slice(-2).join(".");
  if (MULTI_PART_TLDS.has(lastTwo)) {
    return labels.length >= 3 ? labels.slice(-3).join(".") : null;
  }
  return lastTwo;
}

/**
 * The website host whose logo is requested for `host`, or null for non-public
 * or invalid hosts.
 *
 * Named websites (`SITE_NAMES`, including named sub-domains like
 * `docs.google.com`) use their named entry; every other public host is reduced
 * to its registrable apex domain (`forums.unrealengine.com` → `unrealengine.com`,
 * `news.bbc.co.uk` → `bbc.co.uk`), matching `icon_host` in
 * `dodaios/ui/web/link_icon_routes.py`, so arbitrary sub-domains written in an
 * answer never leave this machine.
 */
export function iconSite(host: string): string | null {
  const named = namedSite(host);
  if (named !== null) return named;
  return apexDomain(host);
}

/** The website's name for a host: a known name, the parent's known name, or the host itself. */
export function siteName(host: string): string {
  const site = namedSite(host);
  return site === null ? host : SITE_NAMES[site];
}

function decode(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/** Shortened to {@link MAX_LABEL_CHARS} on a word boundary, with an ellipsis. */
export function clip(text: string, max = MAX_LABEL_CHARS): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (clean.length <= max) return clean;
  const cut = clean.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return `${(space > max * 0.6 ? cut.slice(0, space) : cut).replace(/[\s,.;:–-]+$/, "")}…`;
}

/** A path segment written as words (`local_first-tool.html` → `Local first tool`), or null for an id. */
export function humanize(segment: string): string | null {
  const name = decode(segment).replace(/\.(?:html?|php|aspx?|jsp|md)$/i, "");
  // Ids and dates inside a slug go (`merz-trifft-a-1234abcd`, `2026-11-13-launch`).
  const tokens = name.replace(/[-_+]+/g, " ").split(/\s+/).filter(Boolean);
  const kept = tokens.length > 1 ? tokens.filter(token => !(/\d/.test(token) && token.length >= 6) && !/^\d{2,}$/.test(token)) : tokens;
  while (kept.length > 1 && kept[kept.length - 1].length === 1) kept.pop();
  const words = kept.join(" ");
  if (!words || words.length < 3) return null;
  // An id, a hash or a number is no name: `1x9k2ab`, `a3f9c2d1e8`, `123456`.
  const letters = (words.match(/\p{L}/gu) ?? []).length;
  const digits = (words.match(/\d/g) ?? []).length;
  if (!words.includes(" ") && (digits > 0 && digits >= letters / 2)) return null;
  if (!words.includes(" ") && /^[0-9a-f]{8,}$/i.test(words)) return null;
  if (letters < 2) return null;
  return clip(words.charAt(0).toUpperCase() + words.slice(1));
}

function segments(url: URL): string[] {
  return url.pathname.split("/").filter(Boolean);
}

function githubLabel(parts: string[]): string | null {
  const [owner, repo, section, ...rest] = parts;
  if (!owner) return null;
  if (!repo) return owner;
  const name = `${owner}/${repo.replace(/\.git$/, "")}`;
  if ((section === "pull" || section === "issues" || section === "discussions") && /^\d+$/.test(rest[0] ?? "")) {
    return `${name} #${rest[0]}`;
  }
  if (section === "releases" && rest[0] === "tag" && rest[1]) return `${name} ${decode(rest[1])}`;
  if ((section === "blob" || section === "tree") && rest.length > 1) return decode(rest[rest.length - 1]);
  return name;
}

function redditLabel(parts: string[]): string | null {
  const [kind, name, section, , slug] = parts;
  if ((kind === "r" || kind === "u" || kind === "user") && name) {
    if (section === "comments" && slug) return humanize(slug) ?? `${kind === "r" ? "r" : "u"}/${name}`;
    return `${kind === "r" ? "r" : "u"}/${name}`;
  }
  return null;
}

/**
 * The link's name and short label.
 *
 * `written` is the text the answer gave the link, null when it is more than
 * text (bold words, code). When it is the address itself (an autolinked bare
 * URL, or a label that is just a URL or a domain path), the label is built
 * from the address; otherwise it is kept.
 */
export function webLinkInfo(href: string, written: string | null): WebLinkInfo | null {
  const url = webUrl(href);
  if (!url) return null;
  const host = bareHost(url);
  const site = siteName(host);
  const info: WebLinkInfo = { url: href, host, site, label: null };
  if (written === null || !looksLikeAddress(written)) return info;
  const parts = segments(url);

  if (host === "x.com" || host === "twitter.com") {
    const [user, section] = parts;
    if (user && section === "status") return { ...info, label: null, kind: { type: "x_post", user } };
    if (user && !["home", "search", "explore", "i", "intent", "hashtag"].includes(user)) return { ...info, label: `@${user}` };
    return { ...info, label: site };
  }
  if (host === "github.com") return { ...info, label: githubLabel(parts) ?? site };
  if (host === "reddit.com" || host === "old.reddit.com") return { ...info, label: redditLabel(parts) ?? site };
  if (host === "news.ycombinator.com") {
    return url.pathname === "/item" ? { ...info, kind: { type: "discussion" } } : { ...info, label: site };
  }
  if (host === "youtube.com" || host === "m.youtube.com" || host === "youtu.be") {
    if (parts[0]?.startsWith("@")) return { ...info, label: decode(parts[0]) };
    if (host === "youtu.be" || url.pathname === "/watch" || parts[0] === "shorts") return { ...info, kind: { type: "video" } };
    return { ...info, label: site };
  }
  if (site === "Wikipedia" && parts[0] === "wiki" && parts[1]) {
    return { ...info, label: clip(decode(parts[1]).replace(/_/g, " ")) };
  }
  if (host === "linkedin.com" && (parts[0] === "in" || parts[0] === "company") && parts[1]) {
    return { ...info, label: humanize(parts[1]) ?? site };
  }
  // Any other site: the last part of the path that reads as words, else the site.
  for (let index = parts.length - 1; index >= 0; index -= 1) {
    const words = humanize(parts[index]);
    if (words) return { ...info, label: words };
  }
  return { ...info, label: site };
}

/**
 * Whether the words a link shows are its address rather than a name: a URL,
 * `www.…`, or a domain with a path (`github.com/org/repo`).
 */
export function looksLikeAddress(written: string): boolean {
  const text = written.trim();
  if (!text) return true;
  if (/\s/.test(text)) return false;
  if (/^(?:https?:\/\/|www\.)/i.test(text)) return true;
  return /^[a-z0-9-]+(?:\.[a-z0-9-]+)+\/\S*$/i.test(text);
}

/** Where the chat loads a website's logo from (the backend keeps a copy per site). */
export function linkIconUrl(host: string): string {
  return `/api/link-icon?host=${encodeURIComponent(host)}`;
}

/** The address as shown on the hover card: without `https://` and a trailing slash. */
export function displayAddress(href: string): string {
  return href.replace(/^https?:\/\//i, "").replace(/\/$/, "");
}
