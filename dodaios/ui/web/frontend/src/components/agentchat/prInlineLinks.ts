import { createContext, useMemo } from "react";
import { pullRequestOfUrl } from "@/store/idePullRequest";
import { useThreadGitHub } from "@/components/agentic/useSessionGitHub";
import { pullRequestsOf } from "@/components/agentic/threads/ThreadPullRequests";
import { rewriteMarkdownProse } from "./chatLinks";
import type { TimelineItem, TurnItem } from "./reduce";

export interface ChatPullRequestRepoContext {
  /** Default `owner/repo` for the active coding thread/workspace, if known. */
  defaultRepo?: string | null;
  /** PR numbers already known in this thread/turn, mapped to `owner/repo`. */
  knownPrs?: ReadonlyMap<number, string>;
}

/** Provides repository context so plain `PR #123` mentions in answers resolve to GitHub PR links. */
export const ChatPullRequestContext = createContext<ChatPullRequestRepoContext>({});

/** Spans inside a rewritten stretch that must not be touched by bare `#123` linking. */
const UNTOUCHED = /(`+)[\s\S]*?\1|!?\[[^\]\n]*\]\([^)\n]*\)|<[^>\s]+>|https?:\/\/\S+/g;

/** Explicit `owner/repo#123` in prose (not preceded by a word char, slash, or dot). */
const QUALIFIED_PR_RE = /(^|[\s(„“"'«‚‘,:;[\]-])([A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+)#([1-9]\d{0,7})(?![0-9A-Za-z_-])/g;
/** `PR #123` or `Pull Request #123` in prose. */
const PREFIXED_PR_RE = /(^|[\s(„“"'«‚‘,:;[\]-])((?:PR|Pull[\s-]+Request)\s+)#([1-9]\d{0,7})(?![0-9A-Za-z_-])/gi;
/** Bare `#123` in prose — only linked when `#123` is explicitly known as a PR in context. */
const BARE_PR_RE = /(^|[\s(„“"'«‚‘,:;[\]-])#([1-9]\d{0,7})(?![0-9A-Za-z_-])/g;

const GITHUB_PR_URL_RE = /https:\/\/github\.com\/([A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+)\/pull\/([1-9]\d{0,7})\b/gi;

function validRepo(repo: string | null | undefined): string | null {
  if (!repo) return null;
  const trimmed = repo.trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+$/.test(trimmed)) return null;
  const name = trimmed.split("/")[1];
  return name === "." || name === ".." ? null : trimmed;
}

/** Collect every GitHub PR URL mentioned in a turn's tool outputs and prose. */
export function extractTurnPullRequests(turn: TurnItem): Map<number, string> {
  const found = new Map<number, string>();
  const scan = (text: string) => {
    if (!text.includes("github.com/")) return;
    GITHUB_PR_URL_RE.lastIndex = 0;
    let match: RegExpExecArray | null;
    while ((match = GITHUB_PR_URL_RE.exec(text)) !== null) {
      const repo = validRepo(match[1]);
      const num = Number(match[2]);
      if (repo && Number.isSafeInteger(num) && !found.has(num)) {
        found.set(num, repo);
      }
    }
  };
  for (const block of turn.blocks) {
    if (block.kind === "text") {
      scan(block.text);
    } else if (block.kind === "tool" && block.output !== null) {
      if (typeof block.output === "string") {
        scan(block.output);
      } else {
        try {
          scan(JSON.stringify(block.output));
        } catch {
          /* ignore non-serializable tool output */
        }
      }
    }
  }
  return found;
}

function collectMarkdownPrs(markdown: string, base?: ReadonlyMap<number, string>): Map<number, string> {
  const known = new Map<number, string>(base);
  if (markdown.includes("github.com/")) {
    GITHUB_PR_URL_RE.lastIndex = 0;
    let match: RegExpExecArray | null;
    while ((match = GITHUB_PR_URL_RE.exec(markdown)) !== null) {
      const ref = pullRequestOfUrl(match[0]);
      if (ref && !known.has(ref.number)) known.set(ref.number, ref.repo);
    }
  }
  return known;
}

function rewriteProseStretch(
  text: string,
  defaultRepo: string | null,
  knownPrs: ReadonlyMap<number, string>,
): string {
  if (!text.includes("#")) return text;

  // 1. Explicit `owner/repo#123`
  let next = text.replace(QUALIFIED_PR_RE, (whole, lead: string, rawRepo: string, numStr: string) => {
    const repo = validRepo(rawRepo);
    if (!repo) return whole;
    return `${lead}[${repo}#${numStr}](https://github.com/${repo}/pull/${numStr})`;
  });

  // 2. `PR #123` / `Pull Request #123` — keep "PR " plain and turn "#123" into the inline PR badge.
  if (defaultRepo || knownPrs.size > 0) {
    next = next.replace(PREFIXED_PR_RE, (whole, lead: string, prefix: string, numStr: string) => {
      const repo = knownPrs.get(Number(numStr)) ?? defaultRepo;
      if (!repo) return whole;
      return `${lead}${prefix}[#${numStr}](https://github.com/${repo}/pull/${numStr})`;
    });
  }

  // 3. Bare `#123` — only when that exact number is known to be a PR in this thread/turn.
  if (knownPrs.size > 0) {
    let out = "";
    let last = 0;
    for (const match of next.matchAll(UNTOUCHED)) {
      const idx = match.index ?? 0;
      out += next.slice(last, idx).replace(BARE_PR_RE, (whole, lead: string, numStr: string) => {
        const repo = knownPrs.get(Number(numStr));
        return repo ? `${lead}[#${numStr}](https://github.com/${repo}/pull/${numStr})` : whole;
      }) + match[0];
      last = idx + match[0].length;
    }
    next = out + next.slice(last).replace(BARE_PR_RE, (whole, lead: string, numStr: string) => {
      const repo = knownPrs.get(Number(numStr));
      return repo ? `${lead}[#${numStr}](https://github.com/${repo}/pull/${numStr})` : whole;
    });
  }

  return next;
}

/**
 * Turn plain-text pull request mentions (`PR #2622`, `owner/repo#2622`, or a
 * known `#2622`) into Markdown GitHub PR links so `ChatMarkdown` renders them
 * natively as live `PullRequestLink` badges. Leaves fenced code blocks, inline
 * code, existing Markdown links, and URLs untouched.
 */
export function linkBarePullRequests(markdown: string, ctx: ChatPullRequestRepoContext = {}): string {
  if (!markdown.includes("#")) return markdown;
  const defaultRepo = validRepo(ctx.defaultRepo);
  const knownPrs = collectMarkdownPrs(markdown, ctx.knownPrs);
  return rewriteMarkdownProse(markdown, (stretch) => rewriteProseStretch(stretch, defaultRepo, knownPrs));
}

/** Build repo/PR context for a coding thread from its GitHub status and timeline turns. */
export function useThreadPullRequestContext(
  sessionId: string | null,
  timelineItems: readonly TimelineItem[],
): ChatPullRequestRepoContext {
  const { status: threadGitHub } = useThreadGitHub(
    sessionId && !sessionId.startsWith("agent:") ? sessionId : undefined,
  );
  return useMemo<ChatPullRequestRepoContext>(() => {
    const knownPrs = new Map<number, string>();
    for (const pr of pullRequestsOf(threadGitHub)) {
      knownPrs.set(pr.number, pr.repo);
    }
    for (const item of timelineItems) {
      if (item.type !== "turn") continue;
      for (const [num, repo] of extractTurnPullRequests(item)) {
        if (!knownPrs.has(num)) knownPrs.set(num, repo);
      }
    }
    const defaultRepo = threadGitHub?.repo || (knownPrs.size > 0 ? knownPrs.values().next().value : null) || null;
    return { defaultRepo, knownPrs };
  }, [threadGitHub, timelineItems]);
}
