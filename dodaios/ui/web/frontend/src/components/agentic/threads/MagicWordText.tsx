import type { ReactNode } from "react";
import { Code2, Folder } from "lucide-react";
import type { TokenSpan } from "@/components/agentchat/typeahead";
import { AgentMark } from "@/components/agentic/AgentMark";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { GitHubIcon } from "@/components/agentic/GitHubIcon";
import { cn } from "@/lib/utils";
import { splitMagicWords } from "@/lib/magicWords";
import type { FileMention, FileMentionSpan } from "./fileMentions";
import { openLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { usePullRequestState } from "@/components/agentic/pullRequestStates";
import { PULL_REQUEST_LOOK } from "./ThreadPullRequests";
import { splitPullRequestLinks, type PullRequestMention, type PullRequestMentionSpan } from "./prMentions";
import type { MentionSpan } from "./threadMentions";

/** The coding agent behind a mentioned thread, for its logo. */
export type MentionAgent = (provider: string) => { agent: string; label: string } | undefined;

/**
 * Another thread named in the sentence: the agent's logo where the `@`
 * stands and the thread's title after it, on a quiet pill. The pill adds no
 * width — its padding is taken back by a negative margin and its edge is a
 * ring — so under the composer's textarea every glyph still lines up.
 */
export function ThreadMentionPill({ text, provider, agentOf }: { text: string; provider: string; agentOf?: MentionAgent }) {
  const mark = agentOf?.(provider);
  return <span data-testid="thread-mention"
    className="-mx-[3px] rounded-md bg-foreground/[0.07] px-[3px] text-foreground ring-1 ring-inset ring-foreground/15 [box-decoration-break:clone]">
    <span className="relative text-transparent">{text.slice(0, 1)}
      <span aria-hidden className="absolute inset-0 flex items-center justify-center">
        {mark
          ? <AgentMark agent={mark.agent} label={mark.label} variant="plain" size="sm" />
          : <Code2 className="h-3.5 w-3.5 text-muted-foreground" />}
      </span>
    </span>{text.slice(1)}
  </span>;
}

/**
 * A file dragged from chat output into the sentence: its file-type icon in the
 * `@` slot and its name in the accent colour, matching `FileRefChip` with zero
 * added width so the textarea caret stays pixel-aligned.
 */
export function FileMentionInline({ text, file }: { text: string; file: FileMention }) {
  return <span data-testid="file-mention" className="text-accent">
    <span className="relative text-transparent">{text.slice(0, 1)}
      <span aria-hidden className="absolute inset-0 flex items-center justify-center">
        {file.folder
          ? <Folder className="h-3.5 w-3.5 text-muted-foreground" />
          : <FileTypeIcon path={file.path} className="h-3.5 w-3.5" />}
      </span>
    </span>{text.slice(1)}
  </span>;
}

/**
 * A pull request dragged from the sidebar into the sentence: GitHub's PR icon
 * in its state colour where `@` stands, followed by `PR #<n>` on a quiet pill
 * with zero added width so the textarea caret stays pixel-aligned.
 */
export function PullRequestMentionPill({ text, pr }: { text: string; pr: PullRequestMention }) {
  const look = PULL_REQUEST_LOOK[pr.state] ?? PULL_REQUEST_LOOK.open;
  return <span data-testid="pr-mention"
    className="-mx-[3px] rounded-md bg-foreground/[0.07] px-[3px] text-foreground ring-1 ring-inset ring-foreground/15 [box-decoration-break:clone]">
    <span className="relative text-transparent">{text.slice(0, 1)}
      <span aria-hidden className="absolute inset-0 flex items-center justify-center">
        <GitHubIcon name={look.icon} width={13} height={13} className={cn("shrink-0", look.tone)} />
      </span>
    </span>{text.slice(1)}
  </span>;
}

/**
 * `text` with the words the agent acts on drawn in their colours: commands
 * (a slash command, a skill, a picked file) in the command blue, and, when
 * `magic` is on, Claude Code's magic words ("ultrathink", "ultracode") in the
 * rainbow. Other threads and pull requests named in it show as pills, and dragged output files
 * show with their file-type icon and accent name. Only colour and decoration
 * change — no weight, size or spacing — so the composer can lay this under
 * its textarea and every glyph lines up.
 */
export function MagicWordText({ text, magic = true, commands = [], mentions = [], fileMentions = [], prMentions = [], agentOf }: {
  text: string;
  magic?: boolean;
  commands?: readonly TokenSpan[];
  mentions?: readonly MentionSpan[];
  fileMentions?: readonly FileMentionSpan[];
  prMentions?: readonly PullRequestMentionSpan[];
  agentOf?: MentionAgent;
}) {
  const parts: ReactNode[] = [];
  const plain = (stretch: string) => {
    if (!stretch) return;
    if (!magic) { parts.push(stretch); return; }
    for (const part of splitMagicWords(stretch)) {
      parts.push(part.magic
        ? <span key={parts.length} className="magic-word-rainbow" data-testid="magic-word">{part.text}</span>
        : part.text);
    }
  };
  const spans = [
    ...commands.map(({ start, end }) => ({ start, end, mention: null, file: null, pr: null })),
    ...mentions.map(({ start, end, mention }) => ({ start, end, mention, file: null, pr: null })),
    ...fileMentions.map(({ start, end, file }) => ({ start, end, mention: null, file, pr: null })),
    ...prMentions.map(({ start, end, pr }) => ({ start, end, mention: null, file: null, pr })),
  ].sort((a, b) => a.start - b.start);
  let at = 0;
  for (const span of spans) {
    if (span.start < at || span.end <= span.start) continue;
    plain(text.slice(at, span.start));
    const words = text.slice(span.start, span.end);
    parts.push(span.mention
      ? <ThreadMentionPill key={parts.length} text={words} provider={span.mention.provider} agentOf={agentOf} />
      : span.file
        ? <FileMentionInline key={parts.length} text={words} file={span.file} />
      : span.pr
        ? <PullRequestMentionPill key={parts.length} text={words} pr={span.pr} />
        : <span key={parts.length} className="text-info" data-testid="command-word">{words}</span>);
    at = span.end;
  }
  plain(text.slice(at));
  return <>{parts}</>;
}

function SentPullRequestChip({ label, url, repo, number }: { label: string; url: string; repo: string; number: number }) {
  const live = usePullRequestState({ repo, number });
  const look = live ? PULL_REQUEST_LOOK[live.state] : null;
  return (
    <button
      type="button"
      data-testid={`sent-pr-link-${number}`}
      data-pr-state={live?.state ?? "unknown"}
      onClick={() => void openLink(url)}
      title={live?.title ? `${repo} #${number} · ${live.title}` : `${repo} #${number}`}
      className="mx-0.5 inline-flex items-center gap-1 rounded-md bg-foreground/[0.07] px-1.5 py-0.5 align-baseline text-[0.92em] text-foreground ring-1 ring-inset ring-foreground/15 transition-colors hover:bg-foreground/[0.12] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <GitHubIcon
        name={look?.icon ?? "git-pull-request"}
        width={12}
        height={12}
        className={cn("shrink-0", look?.tone ?? "text-accent")}
      />
      <span>{label}</span>
    </button>
  );
}

/** Plain text with inline GitHub PR links rendered as clickable chips (for sent user bubbles). */
export function SentTextWithPullRequests({ text, magic }: { text: string; magic: boolean }) {
  return <>{splitPullRequestLinks(text).map((chunk, i) => "url" in chunk
    ? <SentPullRequestChip key={i} label={chunk.label} url={chunk.url} repo={chunk.repo} number={chunk.number} />
    : <MagicWordText key={i} text={chunk.text} magic={magic} />)}</>;
}
