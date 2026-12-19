import { bareHost, siteName, webUrl } from "./webLinks";
import { STEER_PREFIX, type ToolBlock, type TurnItem } from "./reduce";

/**
 * Extracts high-signal, actionable external links from an assistant turn so
 * the chat can render compact "Open" cards at the foot of the reply (for
 * example, a GitHub Actions workflow run the agent just started, a pull
 * request it opened, a release it cut, or a deployment preview it published).
 *
 * Works identically across every coding-agent runner, ACP runtime, and chat
 * surface because it reads only the shared TurnItem blocks (tool calls + text).
 */

export type ActionLinkKind =
  | "github_workflow_run"
  | "github_workflow"
  | "github_pr"
  | "github_pr_new"
  | "github_release"
  | "github_issue"
  | "gitlab_mr"
  | "gitlab_pipeline"
  | "deployment"
  | "document";

export interface ActionLink {
  /** Canonical http/https address to open. */
  url: string;
  /** Bare host without `www.`. */
  host: string;
  /** Human-readable site name (`GitHub`, `GitLab`, `Vercel`, …). */
  site: string;
  /** Resource kind, driving the localized subtitle and fallback title. */
  kind: ActionLinkKind;
  /** Explicit human label from the assistant's markdown link, or null to use the localized fallback. */
  label: string | null;
  /** Context shown in the subtitle (e.g. `Dodaios/Dodaios` or host). */
  context: string;
  /** Identifier such as a run id, PR/issue number, or release tag. */
  ref?: string;
  /** True when the URL appeared in the output of a mutating/triggering tool call in this turn. */
  fromActionTool: boolean;
}

/** Maximum number of actionable link cards shown under a single turn. */
export const MAX_ACTION_LINKS = 3;

/**
 * If a turn's prose lists more than this many distinct URLs of the same kind
 * without a triggering tool call, treat it as a list/search summary rather
 * than a specific deliverable so we don't spam cards.
 */
const LIST_DUMP_THRESHOLD = 3;

const KIND_PRIORITY: Record<ActionLinkKind, number> = {
  github_workflow_run: 0,
  github_release: 1,
  github_pr: 2,
  github_pr_new: 3,
  gitlab_pipeline: 4,
  gitlab_mr: 5,
  deployment: 6,
  github_workflow: 7,
  github_issue: 8,
  document: 9,
};

/** Shell commands or tool names that create, publish, or trigger an external resource. */
const ACTION_COMMAND_RE = /\b(?:gh\s+(?:workflow\s+run|run\s+rerun|pr\s+(?:create|merge|ready|reopen)|release\s+create|issue\s+create)|glab\s+(?:mr\s+create|ci\s+run)|git\s+push|agent_land\.py|vercel(?:\s+deploy|\s+--prod)?|netlify\s+deploy|wrangler\s+(?:pages\s+)?deploy|fly(?:ctl)?\s+deploy|railway\s+up)\b/i;

const ACTION_TOOL_NAME_RE = /(?:create_pull_request|open_pull_request|merge_pull_request|trigger_workflow|dispatch_workflow|run_workflow|create_release|create_issue|create_merge_request|create_document|deploy|publish)/i;

/** Generic link labels that carry no useful title on their own. */
const GENERIC_LABELS = new Set([
  "here",
  "link",
  "open",
  "view",
  "details",
  "url",
  "click here",
  "hier",
  "öffnen", // i18n-allow: generic link labels are matched in every supported language.
  "ansehen",
  "abrir",
  "ver",
  "打开",
  "查看",
]);

interface ClassifiedUrl {
  canonicalKey: string;
  url: string;
  host: string;
  site: string;
  kind: ActionLinkKind;
  context: string;
  ref?: string;
}

function decodeSegment(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/** Clean trailing sentence punctuation or unbalanced brackets from a bare URL. */
function trimUrlPunctuation(raw: string): string {
  let url = raw.trim();
  while (url.length > 0) {
    const last = url[url.length - 1];
    if (/[.,;:!?'"`>»›]/.test(last)) {
      url = url.slice(0, -1);
      continue;
    }
    if (last === ")" && (url.match(/\(/g)?.length ?? 0) < (url.match(/\)/g)?.length ?? 0)) {
      url = url.slice(0, -1);
      continue;
    }
    if (last === "]" && (url.match(/\[/g)?.length ?? 0) < (url.match(/\]/g)?.length ?? 0)) {
      url = url.slice(0, -1);
      continue;
    }
    break;
  }
  return url;
}

/** Classify a URL if it represents a high-signal actionable resource, else null. */
export function classifyActionUrl(rawUrl: string): ClassifiedUrl | null {
  const cleaned = trimUrlPunctuation(rawUrl);
  const parsed = webUrl(cleaned);
  if (!parsed) return null;
  const host = bareHost(parsed);
  const site = siteName(host);
  const parts = parsed.pathname.split("/").filter(Boolean);

  if (host === "github.com") {
    const [owner, repo, section, a, b] = parts;
    if (!owner || !repo) return null;
    const repoName = `${owner}/${repo.replace(/\.git$/, "")}`;
    const repoKey = repoName.toLowerCase();

    if (section === "actions" && a === "runs" && b && /^\d+$/.test(b)) {
      return {
        canonicalKey: `github:run:${repoKey}:${b}`,
        url: cleaned,
        host,
        site,
        kind: "github_workflow_run",
        context: repoName,
        ref: b,
      };
    }
    if (section === "actions" && a === "workflows" && b) {
      const wf = decodeSegment(b);
      return {
        canonicalKey: `github:workflow:${repoKey}:${wf.toLowerCase()}`,
        url: cleaned,
        host,
        site,
        kind: "github_workflow",
        context: repoName,
        ref: wf,
      };
    }
    if (section === "pull" && a === "new" && b) {
      const branch = decodeSegment(parts.slice(4).join("/"));
      return {
        canonicalKey: `github:pr_new:${repoKey}:${branch.toLowerCase()}`,
        url: cleaned,
        host,
        site,
        kind: "github_pr_new",
        context: repoName,
        ref: branch,
      };
    }
    if (section === "compare" && a) {
      const spec = decodeSegment(parts.slice(3).join("/"));
      return {
        canonicalKey: `github:compare:${repoKey}:${spec.toLowerCase()}`,
        url: cleaned,
        host,
        site,
        kind: "github_pr_new",
        context: repoName,
        ref: spec,
      };
    }
    if (section === "pull" && a && /^[1-9]\d*$/.test(a)) {
      return {
        canonicalKey: `github:pr:${repoKey}:${a}`,
        url: `https://github.com/${repoName}/pull/${a}`,
        host,
        site,
        kind: "github_pr",
        context: repoName,
        ref: a,
      };
    }
    if (section === "releases" && a === "tag" && b) {
      const tag = decodeSegment(b);
      return {
        canonicalKey: `github:release:${repoKey}:${tag.toLowerCase()}`,
        url: cleaned,
        host,
        site,
        kind: "github_release",
        context: repoName,
        ref: tag,
      };
    }
    if (section === "issues" && a && /^[1-9]\d*$/.test(a)) {
      return {
        canonicalKey: `github:issue:${repoKey}:${a}`,
        url: `https://github.com/${repoName}/issues/${a}`,
        host,
        site,
        kind: "github_issue",
        context: repoName,
        ref: a,
      };
    }
    return null;
  }

  if (host === "gitlab.com") {
    const dashIndex = parts.indexOf("-");
    if (dashIndex >= 2) {
      const repoName = parts.slice(0, dashIndex).join("/");
      const section = parts[dashIndex + 1];
      const id = parts[dashIndex + 2];
      if (section === "merge_requests" && id && /^[1-9]\d*$/.test(id)) {
        return {
          canonicalKey: `gitlab:mr:${repoName.toLowerCase()}:${id}`,
          url: `https://gitlab.com/${repoName}/-/merge_requests/${id}`,
          host,
          site,
          kind: "gitlab_mr",
          context: repoName,
          ref: id,
        };
      }
      if (section === "pipelines" && id && /^\d+$/.test(id)) {
        return {
          canonicalKey: `gitlab:pipeline:${repoName.toLowerCase()}:${id}`,
          url: `https://gitlab.com/${repoName}/-/pipelines/${id}`,
          host,
          site,
          kind: "gitlab_pipeline",
          context: repoName,
          ref: id,
        };
      }
    }
    return null;
  }

  // Deployments & live previews
  if (
    host.endsWith(".vercel.app")
    || host.endsWith(".netlify.app")
    || host.endsWith(".pages.dev")
    || host.endsWith(".fly.dev")
    || host.endsWith(".up.railway.app")
    || host.endsWith(".onrender.com")
  ) {
    return {
      canonicalKey: `deploy:${host}`,
      url: cleaned,
      host,
      site: host.endsWith(".vercel.app") ? "Vercel"
        : host.endsWith(".netlify.app") ? "Netlify"
          : host.endsWith(".pages.dev") ? "Cloudflare Pages"
            : host.endsWith(".fly.dev") ? "Fly.io"
              : host.endsWith(".up.railway.app") ? "Railway"
                : "Render",
      kind: "deployment",
      context: host,
    };
  }

  // Collaborative documents & issue trackers
  if (host === "docs.google.com" && (parts[0] === "document" || parts[0] === "spreadsheets" || parts[0] === "presentation" || parts[0] === "forms") && parts[1] === "d" && parts[2]) {
    const docSite = parts[0] === "spreadsheets" ? "Google Sheets"
      : parts[0] === "presentation" ? "Google Slides"
        : parts[0] === "forms" ? "Google Forms"
          : "Google Docs";
    return {
      canonicalKey: `gdocs:${parts[0]}:${parts[2]}`,
      url: cleaned,
      host,
      site: docSite,
      kind: "document",
      context: docSite,
    };
  }
  if (host === "linear.app" && parts[1] === "issue" && parts[2]) {
    return {
      canonicalKey: `linear:${parts[0].toLowerCase()}:${parts[2].toUpperCase()}`,
      url: cleaned,
      host,
      site: "Linear",
      kind: "document",
      context: "Linear",
      ref: parts[2].toUpperCase(),
    };
  }
  if (host.endsWith(".atlassian.net") && parts[0] === "browse" && parts[1]) {
    return {
      canonicalKey: `jira:${host}:${parts[1].toUpperCase()}`,
      url: cleaned,
      host,
      site: "Jira",
      kind: "document",
      context: host,
      ref: parts[1].toUpperCase(),
    };
  }
  if (host === "figma.com" && (parts[0] === "file" || parts[0] === "design" || parts[0] === "board") && parts[1]) {
    return {
      canonicalKey: `figma:${parts[1]}`,
      url: cleaned,
      host,
      site: "Figma",
      kind: "document",
      context: "Figma",
    };
  }

  return null;
}

/** Whether a markdown link's label is descriptive enough to serve as the card's title. */
function cleanDescriptiveLabel(raw: string | null | undefined): string | null {
  if (!raw) return null;
  // Strip inline markdown formatting (*, _, `, ~)
  const text = raw.replace(/[*_`~]/g, "").replace(/\s+/g, " ").trim();
  if (!text || text.length < 3) return null;
  if (/^https?:\/\//i.test(text) || /^www\./i.test(text)) return null;
  if (/^#?\d+$/.test(text)) return null;
  if (GENERIC_LABELS.has(text.toLowerCase())) return null;
  return text.length > 96 ? `${text.slice(0, 95).trimEnd()}…` : text;
}

/** Remove fenced code blocks from markdown so example snippets don't produce cards. */
function stripFencedCode(markdown: string): string {
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  const kept: string[] = [];
  let fence: string | null = null;
  for (const line of lines) {
    const match = /^ {0,3}(`{3,}|~{3,})/.exec(line);
    if (fence) {
      if (match && match[1][0] === fence[0] && match[1].length >= fence.length && line.trim() === match[1]) {
        fence = null;
      }
      continue;
    }
    if (match) {
      fence = match[1];
      continue;
    }
    kept.push(line);
  }
  return kept.join("\n");
}

const MARKDOWN_LINK_RE = /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;
const BARE_URL_RE = /https?:\/\/[^\s<>"'`)\]]+/g;

interface Candidate {
  classified: ClassifiedUrl;
  label: string | null;
  fromActionTool: boolean;
  order: number;
}

function toolInputText(input: unknown): string {
  if (input == null) return "";
  if (typeof input === "string") return input;
  if (typeof input === "object") {
    const record = input as Record<string, unknown>;
    if (typeof record.command === "string") return record.command;
    if (typeof record.cmd === "string") return record.cmd;
    try {
      return JSON.stringify(input);
    } catch {
      return "";
    }
  }
  return String(input);
}

function toolOutputText(output: unknown): string {
  if (output == null) return "";
  if (typeof output === "string") return output;
  try {
    return JSON.stringify(output);
  } catch {
    return String(output);
  }
}

function isActionTool(block: ToolBlock): boolean {
  if (ACTION_TOOL_NAME_RE.test(block.name)) return true;
  const input = toolInputText(block.input);
  return ACTION_COMMAND_RE.test(input);
}

/**
 * Extract deduplicated, ranked actionable external links from a turn.
 */
export function extractActionLinks(turn: TurnItem): ActionLink[] {
  const byKey = new Map<string, Candidate>();
  let order = 0;

  const record = (rawUrl: string, rawLabel: string | null, fromActionTool: boolean) => {
    const classified = classifyActionUrl(rawUrl);
    if (!classified) return;
    const label = cleanDescriptiveLabel(rawLabel);
    const existing = byKey.get(classified.canonicalKey);
    if (existing) {
      if (fromActionTool) existing.fromActionTool = true;
      if (!existing.label && label) existing.label = label;
      return;
    }
    byKey.set(classified.canonicalKey, {
      classified,
      label,
      fromActionTool,
      order: order++,
    });
  };

  // 1. Scan tool call outputs (works for every CLI & MCP runner).
  for (const block of turn.blocks) {
    if (block.kind !== "tool" || block.isError || block.output === null) continue;
    const actionTool = isActionTool(block);
    if (!actionTool) continue;
    const out = toolOutputText(block.output);
    if (!out) continue;
    BARE_URL_RE.lastIndex = 0;
    let match: RegExpExecArray | null;
    while ((match = BARE_URL_RE.exec(out)) !== null) {
      record(match[0], null, true);
    }
  }

  // 2. Scan assistant prose blocks (skipping steer messages, media blocks, and code fences).
  for (const block of turn.blocks) {
    if (block.kind !== "text") continue;
    if (block.id.startsWith(STEER_PREFIX) || block.id.startsWith("media-")) continue;
    const prose = stripFencedCode(block.text);
    if (!prose.includes("http://") && !prose.includes("https://")) continue;

    // Markdown links first so we capture their descriptive labels.
    MARKDOWN_LINK_RE.lastIndex = 0;
    let mdMatch: RegExpExecArray | null;
    while ((mdMatch = MARKDOWN_LINK_RE.exec(prose)) !== null) {
      record(mdMatch[2], mdMatch[1], false);
    }

    // Bare URLs next.
    BARE_URL_RE.lastIndex = 0;
    let urlMatch: RegExpExecArray | null;
    while ((urlMatch = BARE_URL_RE.exec(prose)) !== null) {
      record(urlMatch[0], null, false);
    }
  }

  if (byKey.size === 0) return [];

  // 3. Suppress list/search dumps: if a kind has > LIST_DUMP_THRESHOLD non-action-tool
  //    entries (e.g. a table of 10 PRs or 8 issues), drop the non-action-tool ones.
  const proseCountByKind = new Map<ActionLinkKind, number>();
  for (const entry of byKey.values()) {
    if (!entry.fromActionTool) {
      const k = entry.classified.kind;
      proseCountByKind.set(k, (proseCountByKind.get(k) ?? 0) + 1);
    }
  }

  const kept = [...byKey.values()].filter((entry) => {
    if (entry.fromActionTool) return true;
    const count = proseCountByKind.get(entry.classified.kind) ?? 0;
    return count <= LIST_DUMP_THRESHOLD;
  });

  if (kept.length === 0) return [];

  // 4. Rank: action-tool links first, then by kind priority, then original order.
  kept.sort((a, b) => {
    if (a.fromActionTool !== b.fromActionTool) return a.fromActionTool ? -1 : 1;
    const pa = KIND_PRIORITY[a.classified.kind];
    const pb = KIND_PRIORITY[b.classified.kind];
    if (pa !== pb) return pa - pb;
    return a.order - b.order;
  });

  return kept.slice(0, MAX_ACTION_LINKS).map((entry) => ({
    url: entry.classified.url,
    host: entry.classified.host,
    site: entry.classified.site,
    kind: entry.classified.kind,
    label: entry.label,
    context: entry.classified.context,
    ref: entry.classified.ref,
    fromActionTool: entry.fromActionTool,
  }));
}
