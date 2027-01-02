import { ChatThumbnail } from "@/components/agentchat/ChatThumbnail";
import { createContext, memo, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { ThreadTimelineShowEarlier, useThreadTimelineWindow } from "./ThreadTimelineWindow";
import { ThreadPromptRail } from "./ThreadPromptRail";
import { ThreadFind } from "./ThreadFind";
import { ArrowDown, Bot, Check, ChevronRight, FilePlus2, FileText, FolderOpen, Globe, Image as ImageIcon, Lightbulb, ListTodo, Loader2, MessageCircleQuestion, Pencil, Search, ShieldAlert, SquareTerminal, Wrench, X } from "lucide-react";
import { SkillIcon } from "@/components/icons/sectionIcons";
import { planOps, planSpans, planViews, samePlanOps, type PlanOp, type PlanView } from "@/components/agentchat/agentPlan";
import { ChatMarkdown, MediaPreview } from "@/components/agentchat/ChatMarkdown";
import { PictureLayoutContext, type GalleryImage } from "@/components/agentchat/MediaPreview";
import { MediaImageStrip } from "@/components/agentchat/MediaImageStrip";
import { standaloneImageOf } from "@/components/agentchat/mediaStrips";
import { ChatFileIcon, ChatFileStat, ChatLinkCwd, ChatPathDrag, ChatPathOpener, ChatPathPrefetch } from "@/components/agentchat/chatPaths";
import { pictureUrls, ThreadImageFolder, viewedImages } from "./threadPictures";
export { pictureUrls } from "./threadPictures";
import { ActionLinkCards } from "@/components/agentchat/ActionLinkCards";
import { isUnrecorded } from "@/components/agentchat/outbox";
import { ChatPullRequestContext, useThreadPullRequestContext } from "@/components/agentchat/prInlineLinks";
import { CredentialCard } from "@/components/agentchat/CredentialCard";
import { QuestionCard } from "@/components/agentchat/QuestionCard";
import { OutboundDraftCard } from "@/components/agentchat/actionCard/OutboundDraftCard";
import { ASIDE_ASKED, CONVERSATION_CLEARED, waitsOnCard, type NoticeItem, type SetupStep, type TimelineItem, type ToolBlock, type TurnBlock, type TurnItem, type UserItem } from "@/components/agentchat/reduce";
import { SentFiles } from "./ThreadSentFiles";
import { userAttachments } from "@/components/agentchat/userAttachment";
import { NetworkResumeLine } from "@/components/agentchat/NetworkResumeLine";
import { ClearedLine, DevinNoticeLine, isDevinNotice, filterThreadTimelineItems, networkWorkLog, quietNoticeLine } from "./ThreadNoticeLines";
import { toolDiff, type DiffFile } from "@/components/agentchat/toolDiff";
import { ImageActivityStrip, useImageActivity } from "@/components/agentchat/ImageActivityStrip";
import { plural, readableOutput, tr, traceDuration, type Call } from "@/components/agentchat/traceEntries";
import { fill, useI18nStore, useT } from "@/i18n";
import { fmtClock, localeForUiLanguage } from "@/components/runs/format";
import { ApprovalActionCard, type ApprovalDecide } from "@/components/agentchat/actionCard/ApprovalActionCard";
import { dismissAside } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";
import { CallThinking, CallTurnSince, CallWork, figureOf } from "./call/CallWork";
import { SpokenMark } from "./call/WaveIcon";
import { callPurpose, callWords, groupPurpose } from "./commandPurpose";
import { Elapsed } from "./Elapsed";
import { ChatThought } from "./ChatThought";
import { turnErrorText } from "@/components/agentchat/turnError";
import { PetMark } from "@/components/pets/PetMark";
import { formatTokens, inputTokens, outputTokens } from "@/components/agentchat/toolView";
import { answerText, buildThreadRows, foldFinished, isFailed, isSteerRow, joinStretches, thoughtGist, type Stretch, type StretchItem, type ThreadRow } from "./threadWork";
import { flattenMarks } from "@/lib/plainMarks";
import { CurrentSubagents, SubagentRun } from "./ThreadSubagents";
import { listSubagents } from "./subagents";
import { useSideFileStore } from "@/store/sideFile";
import { prefetchBesideFile } from "@/components/agentic/sidePanel/file/sideFileWorkspace";
import { useSideFileWarmup } from "./useSideFileWarmup";
import { openThreadChatPath, prefetchThreadChatPath, resolveThreadChatDrag, threadStepSideFile } from "./chatPathDrag";
import { useTurnFileStat } from "./useChatFileStats";
import { DiffStat, DiffView } from "./ThreadDiff";
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import { MagicWordText, SentTextWithPullRequests } from "./MagicWordText";
import { CodingAgentLink } from "./CodingAgentLink";
import { FileRefChip } from "@/components/agentchat/FileRefChip";
import { splitFileLinks } from "./fileMentions";
import { splitThreadLinks } from "./threadMentions";
import { ChangedFiles, CHANGED_FILES_FOLDED, ThreadFolder } from "./ThreadChangedFiles";
export { ChangedFiles, CHANGED_FILES_FOLDED, ThreadFolder };
import { sentCommandSpan } from "@/components/agentchat/typeahead";
import { PlanCard, PlanList, planParts, planText } from "./ThreadPlan";
import { compactionInfo, isCompaction } from "@/components/agentchat/compaction";
import "./threadCompaction.css";
import { TimeMachine, TimeMachineNotice } from "./TimeMachine";
import { CopyButton, ForkButton, ReadAloudButton, useAnswerMenu, useMessageMenu } from "./threadMessageActions";
import { SentQuoteBlocks } from "./ComposerQuoteStrip";
import { SelectionActionBar } from "./SelectionActionBar";
import { splitLeadingQuotes } from "./threadQuotes";

/**
 * A thread's conversation: the person's messages on the right, the agent's
 * answer as plain reading text on the left, and the work in between as a
 * quiet log. Everything the agent did between two things it said — its calls
 * and its thoughts — is ONE grey line with a chevron that says what the calls
 * did ("Ran 6 commands, edited a file"). The line never opens by itself:
 * while the turn works it carries the live shine, and the thought the agent
 * is having right now reads under it until it speaks, so a fresh turn is
 * never blank. A click opens a card with one row per step, a hairline between
 * them; a row opens to what the call ran, the diff it made or what came back,
 * or to the whole thought. A running turn ends in "Working for 12s";
 * a finished one says how long it worked and which files it changed.
 *
 * A to-do list the agent keeps for itself is no line of work: it is one card
 * (ThreadPlan), drawn where the agent last touched the list, so the newest
 * state sits right above the work on the entry it began. Earlier changes to
 * the list are steps of the lines before it ("Completed the draft"), each
 * opening to the list as it stood then.
 *
 * The work-log geometry and the live shine are adapted from pingdotgg/t3code
 * @ e22c880 (apps/web/src/components/chat/WorkLog.tsx, MessagesTimeline.tsx),
 * MIT License, Copyright (c) 2026 T3 Tools Inc. — third_party/t3code/LICENSE.
 */

/**
 * The agent's words: 15 px on a 21 px line, full strength, never cut short.
 * Paragraphs of one message sit half a line apart; inline code is a faint
 * tint a pixel smaller than the text, with no border.
 */
export const PROSE = cn(
  "prose prose-neutral max-w-none text-[15px] leading-[21px] text-foreground/95 dark:prose-invert dark:text-foreground/95 [overflow-wrap:anywhere]",
  "[&>div>:first-child]:mt-0 [&>div>:last-child]:mb-0",
  "prose-p:my-2.5 prose-p:leading-[21px] prose-p:text-foreground/95 prose-li:text-foreground/95 prose-strong:font-semibold prose-strong:text-foreground-strong",
  "prose-headings:mb-1.5 prose-headings:mt-4 prose-headings:font-semibold prose-headings:tracking-normal prose-headings:text-foreground-strong",
  "prose-h1:text-lg prose-h2:text-base prose-h3:text-[15px] prose-h4:text-[15px]",
  "prose-a:text-foreground-strong prose-a:underline prose-a:decoration-border-strong prose-a:underline-offset-2",
  "prose-code:rounded-[4px] prose-code:bg-foreground/[0.075] prose-code:px-1 prose-code:py-px prose-code:font-mono prose-code:text-[0.9em] prose-code:font-normal prose-code:before:hidden prose-code:after:hidden",
  "prose-pre:my-2.5 prose-pre:rounded-lg prose-pre:border prose-pre:border-border prose-pre:bg-card prose-pre:text-sm",
  "prose-li:my-1 prose-li:leading-[21px] prose-ul:my-2.5 prose-ol:my-2.5 prose-ul:pl-5 prose-ol:pl-5",
  "prose-table:my-3 prose-table:text-sm prose-th:text-foreground-strong prose-td:text-foreground",
);

/**
 * One row of the work log, set like a line of the answer: body size, a 16 px
 * mark flush with the text's left edge, the words in the quiet tone, then a
 * trailing note. A row on its own gets the air of a paragraph; rows inside an
 * opened group sit tight. The words of a live row carry the shine. The
 * chevron of a row that opens shows only on hover, focus or while open, so a
 * finished log reads as plain grey lines between the agent's words.
 */
function WorkRow({
  icon,
  label,
  trailing,
  expanded,
  onToggle,
  grouped = false,
  live = false,
  stamp,
  took,
  aside,
  ariaLabel,
  children,
}: {
  /** A step inside an opened list wears its mark; a line of the thread itself has none. */
  icon?: ReactNode;
  label: ReactNode;
  trailing?: ReactNode;
  expanded?: boolean;
  onToggle?: () => void;
  grouped?: boolean;
  live?: boolean;
  /** When the step began; shown while the row is hovered. */
  stamp?: number;
  /** How long the step took ("12s"), shown with the clock on hover. */
  took?: string;
  /** What sits at the right end of the line: the pictures its calls brought back. */
  aside?: ReactNode;
  ariaLabel?: string;
  children?: ReactNode;
}) {
  const line = <span className={cn("flex min-w-0 items-center", grouped ? "min-h-6 gap-2.5 text-sm leading-6" : "min-h-[21px] gap-1 text-[15px] leading-[21px]")}>
    {icon && <span aria-hidden className="flex h-[21px] w-4 shrink-0 items-center justify-center text-muted-foreground [&_svg]:h-4 [&_svg]:w-4">{icon}</span>}
    <span className={cn(
      "min-w-0 truncate transition-colors duration-100",
      expanded ? "text-foreground-secondary" : "text-muted-foreground",
      onToggle && !live && "group-hover/row:text-foreground-secondary group-focus-visible/row:text-foreground-secondary",
      live && "live-tool-shine",
    )}>{label}</span>
    {trailing}
    {onToggle && <span aria-hidden className="flex h-[21px] w-3.5 shrink-0 items-center justify-center">
      <ChevronRight strokeWidth={2.25} className={cn(
        "h-3.5 w-3.5 transition-[transform,opacity,color] duration-100 ease-out motion-reduce:transition-none",
        expanded ? "text-foreground-secondary" : "text-muted-foreground group-hover/row:text-foreground-secondary",
        // A line of the thread always shows that it opens; a step in a list only when pointed at.
        icon && !expanded && "opacity-0 group-hover/row:opacity-100 group-focus-visible/row:opacity-100",
        expanded && "rotate-90",
      )} />
    </span>}
    {stamp || aside ? <span className="ml-auto flex shrink-0 items-center gap-2.5 pl-2">
      {stamp ? <span className="text-xs tabular-nums text-muted-foreground opacity-0 transition-opacity group-hover/row:opacity-100 group-focus-visible/row:opacity-100">
        {clock(stamp)}{took ? ` · ${took}` : ""}
      </span> : null}
      {aside}
    </span> : null}
  </span>;
  // A line of the thread is one 28 px row that gives back 6 px above and
  // below, so the air around it matches the gap between two paragraphs.
  const row = cn("group/row relative block w-full min-w-0 rounded-lg text-left", grouped ? "py-0" : "-my-1.5 py-[3.5px]");
  return <div className="min-w-0">
    {onToggle
      ? <button type="button" aria-expanded={expanded} aria-label={ariaLabel} onClick={onToggle}
        className={cn(row, "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring")}>{line}</button>
      : <div className={row}>{line}</div>}
    {expanded && children}
  </div>;
}

function inputText(input: unknown): string {
  if (input == null) return "";
  if (typeof input === "string") return input;
  try { return JSON.stringify(input, null, 2); } catch { return String(input); }
}

/** Pictures a tool call brought back, by call id, and the text blocks that carried them. */
interface CallPictures {
  byCall: ReadonlyMap<string, string[]>;
  moved: ReadonlySet<string>;
}

const CallMedia = createContext<ReadonlyMap<string, string[]>>(new Map());
/** Lazy reader of the full thread's items, read only on a click so streaming never re-renders turns. */
const ThreadItemsGetter = createContext<(() => readonly TimelineItem[]) | null>(null);

/**
 * Associate legacy media receipts with their tool. Pictures after the
 * agent's own prose stay where they were written.
 */
export function callPictures(blocks: TurnBlock[], hidden?: ReadonlySet<string>): CallPictures {
  const byCall = new Map<string, string[]>();
  const moved = new Set<string>();
  let call: ToolBlock | null = null;
  for (const block of blocks) {
    if (block.kind === "text" && hidden?.has(block.id)) { moved.add(block.id); continue; }
    if (block.kind === "tool") call = block;
    else if (block.kind === "text" && block.id.startsWith("media-") && call) {
      if (!call.isError && call.output !== null && call.approval?.decision !== "deny") {
        byCall.set(call.callId, [...(byCall.get(call.callId) ?? []), block.text]);
      }
      moved.add(block.id);
    } else if (block.kind === "text") call = null;
  }
  return { byCall, moved };
}

/** What a call opened to: its pictures, the diff it made, else what ran and what came back. */
function CallDetails({ call, className = "mb-1.5 mt-0.5" }: { call: Call; className?: string }) {
  const t = useT();
  const block = call.block;
  const pictures = useContext(CallMedia).get(block.callId);
  const diff = useMemo(() => toolDiff(block.name, block.input, block.output), [block.name, block.input, block.output]);
  const folder = useContext(ThreadFolder);
  const output = readableOutput(block).trim();
  if (pictures?.length) {
    const fallback = t("chat_media.image_fallback");
    const strip = pictures.map((text) => standaloneImageOf(text, fallback));
    if (strip.length >= 2 && strip.every((item): item is GalleryImage => item !== null)) {
      return <div className={cn(className, PROSE, THREAD_MEDIA)}><MediaImageStrip items={strip} /></div>;
    }
    return <div className={cn(className, PROSE, THREAD_MEDIA)}>
      {pictures.map((text, index) => <ChatMarkdown key={index} text={text} />)}
    </div>;
  }
  if (diff && diff.length > 0 && !block.isError) {
    const open = (file: DiffFile) => useSideFileStore.getState().show({ path: file.path, folder, diff: diff.filter((other) => other.path === file.path) });
    return <div className={className}><DiffView files={diff} onOpen={open} /></div>;
  }
  const input = call.kind === "command" ? "" : inputText(block.input);
  return <div className={cn(className, "space-y-1.5 select-text")}>
    {call.kind === "command" && <pre className="m-0 max-h-24 overflow-y-auto whitespace-pre-wrap rounded-lg bg-secondary px-3 py-2 font-mono text-xs leading-5 text-foreground [overflow-wrap:anywhere] scrollbar-jarvis">$ {inputText((block.input as Record<string, unknown> | null)?.command ?? call.text)}</pre>}
    {input && input !== "{}" && <pre className="m-0 max-h-48 overflow-auto rounded-lg bg-secondary px-3 py-2 font-mono text-xs leading-5 text-muted-foreground scrollbar-jarvis">{input}</pre>}
    {output
      ? <pre className={cn("m-0 max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border border-border px-3 py-2 font-mono text-xs leading-5 [overflow-wrap:anywhere] scrollbar-jarvis", block.isError ? "text-destructive" : "text-foreground-secondary")}>{output}</pre>
      : block.output === null ? null : <p className="text-xs text-muted-foreground">{t("thread_turn.no_output")}</p>}
  </div>;
}

/** What a call's line says after its words: why it failed, or that it was cut off. */
function callTail(call: Call, t: (key: string) => string): string {
  return isFailed(call) && call.reason ? call.reason : call.status === "interrupted" ? t("thread_turn.interrupted") : "";
}

const THOUGHT_PROSE = cn(PROSE, "text-foreground-secondary dark:text-foreground-secondary prose-p:text-foreground-secondary prose-li:text-foreground-secondary");

/**
 * A thought the agent put into words, read as ONE short white sentence
 * between its grey lines: what it is doing next. The sentence opens to the
 * whole thought, a step quieter, so the thread shows the path without a wall
 * of reasoning.
 */
const ThoughtSentence = memo(function ThoughtSentence({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const gist = thoughtGist(text);
  const more = flattenMarks(text).length > gist.length + 3;
  const sentence = "text-[15px] leading-[21px] text-foreground/95 [overflow-wrap:anywhere]";
  return <div className="min-w-0" data-testid="thread-thought-sentence">
    {more
      ? <button type="button" aria-expanded={open}
        onClick={() => { if (window.getSelection()?.toString()) return; setOpen(!open); }}
        className={cn(sentence, "block w-full select-text rounded-sm text-left transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring")}>{gist}</button>
      : <p className={cn(sentence, "m-0")}>{gist}</p>}
    {open && <div className={cn(THOUGHT_PROSE, "mt-2 select-text text-sm leading-[21px] prose-p:leading-[21px]")}><ChatMarkdown text={text} /></div>}
  </div>;
});

/**
 * A picture in the agent's words — an image it viewed or made — reads as a
 * compact preview in the thread; a click opens it full size.
 */
export const THREAD_MEDIA = "[&_[data-kind=image]:not([data-layout=strip])_img]:max-h-48 [&_[data-kind=image]:not([data-layout=strip])_img]:max-w-[min(100%,320px)] [&_[data-kind=image]:not([data-layout=compact]):not([data-layout=strip])_img]:border [&_[data-kind=image]:not([data-layout=compact]):not([data-layout=strip])_img]:border-border";

/**
 * A picture the agent set into its answer itself (`![chart](…)`) stays compact
 * and bounded so visuals complement prose without flooding the timeline; a
 * click opens the full-size lightbox.
 */
export const THREAD_SHOWN = "[&_[data-kind=image]:not([data-layout=strip])_img]:max-h-[200px] [&_[data-kind=image]:not([data-layout=strip])_img]:max-w-[min(100%,320px)] [&_[data-kind=image]:not([data-layout=compact]):not([data-layout=strip])_img]:border [&_[data-kind=image]:not([data-layout=compact]):not([data-layout=strip])_img]:border-border";

const STEP_ICONS: Partial<Record<Call["kind"], ReactNode>> = {
  command: <SquareTerminal />, read: <FileText />, edit: <Pencil />, write: <FilePlus2 />,
  list: <FolderOpen />, search: <Search />, image: <ImageIcon />, web: <Globe />, skill: <SkillIcon />,
};

/** The mark a step of an opened line wears: what kind of work it was. */
function stepIcon(item: StretchItem): ReactNode {
  if (item.kind === "plan") return <ListTodo />;
  return item.kind === "call" ? (STEP_ICONS[item.call.kind] ?? <Wrench />) : <Lightbulb />;
}

const STEP_ROW = "group/step flex w-full min-w-0 items-center gap-2 rounded-md py-[3px] text-left text-sm leading-5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/**
 * One step of an opened line, the way a log reads it: the step's mark, what
 * it did in the quiet tone and what it acted on a step brighter ("Ran
 * git status", "Edited host.py +8 -2"). A step with something behind it opens
 * in place, under its words.
 */
function StepRow({ icon, words, trailing, live = false, title, ariaLabel, testId, startOpen = false, children }: {
  icon: ReactNode;
  words: ReactNode;
  trailing?: ReactNode;
  live?: boolean;
  title?: string;
  ariaLabel?: string;
  testId?: string;
  /** The step is the only one of its line and what it opens to is the point (a picture, a thought). */
  startOpen?: boolean;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(startOpen);
  const line = <>
    <span aria-hidden className="flex h-5 w-4 shrink-0 items-center justify-center text-muted-foreground/80 [&_svg]:h-3.5 [&_svg]:w-3.5">{icon}</span>
    <span className={cn("min-w-0 truncate text-muted-foreground transition-colors duration-100",
      children && !live && "group-hover/step:text-foreground-secondary", live && "live-tool-shine")}>{words}</span>
    {trailing}
    {children && <ChevronRight aria-hidden strokeWidth={2.25} className={cn(
      "h-3.5 w-3.5 shrink-0 text-muted-foreground transition-[transform,opacity] duration-100 ease-out motion-reduce:transition-none",
      open ? "rotate-90 opacity-100" : "opacity-0 group-hover/step:opacity-100 group-focus-visible/step:opacity-100",
    )} />}
  </>;
  return <div className="min-w-0" data-testid={testId}>
    {children
      ? <button type="button" aria-expanded={open} aria-label={ariaLabel} title={title} onClick={() => setOpen(!open)} className={STEP_ROW}>{line}</button>
      : <div className={STEP_ROW} title={title}>{line}</div>}
    {open && children && <div className="mb-2 ml-6 mt-1 [&_pre]:max-h-56">{children}</div>}
  </div>;
}

/**
 * What a step acted on, a step brighter than its verb; a file reads
 * underlined. A file the step names opens in the side panel on a click; the
 * rest of the line still opens the step.
 */
function Target({ text, file = false, onOpen, onIntent }: {
  text: string; file?: boolean; onOpen?: () => void;
  /** Start reading what `onOpen` shows: on hover, or at once on a press. */
  onIntent?: (opening: boolean) => void;
}) {
  const t = useT();
  const look = cn("text-foreground-secondary", file && "underline decoration-muted-foreground/50 decoration-1 underline-offset-[3px]");
  if (!onOpen) return <span className={look}>{text}</span>;
  // Inside the step's own button, where a nested button is not allowed: the
  // keyboard reaches the same file through the opened step's path button.
  return <span title={t("thread_turn.open_beside")} data-testid="thread-file-target"
    onPointerEnter={onIntent ? () => onIntent(false) : undefined}
    onPointerDown={onIntent ? (event) => { if (event.button === 0) onIntent(true); } : undefined}
    onClick={(event) => { event.stopPropagation(); event.preventDefault(); onOpen(); }}
    className={cn(look, "cursor-pointer hover:text-foreground hover:decoration-foreground/60")}>{text}</span>;
}

/** The file a read, write, edit or skill load acted on, as the tool named it; "" for any other step. */
export function callFilePath(call: Call): string {
  if (call.filePath) return call.filePath;
  if (call.kind !== "read" && call.kind !== "edit" && call.kind !== "write" && call.kind !== "skill") return "";
  const input = call.block.input;
  if (!input || typeof input !== "object" || Array.isArray(input)) return "";
  const record = input as Record<string, unknown>;
  for (const key of ["file_path", "path", "notebook_path", "filename", "filePath", "TargetFile", "Path", "target_file"]) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  if (Array.isArray(record.changes)) {
    for (const entry of record.changes) {
      if (entry && typeof entry === "object" && typeof (entry as Record<string, unknown>).path === "string") {
        const value = String((entry as Record<string, unknown>).path).trim();
        if (value) return value;
      }
    }
  }
  return "";
}

/** A call's words with what it acted on lifted out: "Read " + "src/app.ts". */
function callLine(call: Call, t: (key: string) => string, onOpenFile?: () => void, onIntentFile?: (opening: boolean) => void): ReactNode {
  if (call.kind === "command") return <>{t("thread_turn.ran")} <Target text={call.text} /></>;
  const target = call.target ?? "";
  const at = target ? call.text.indexOf(target) : -1;
  if (at >= 0) {
    const file = call.kind === "read" || call.kind === "edit" || call.kind === "write" || call.kind === "list" || (call.kind === "skill" && Boolean(onOpenFile));
    return <>{call.text.slice(0, at)}<Target text={target} file={file} onOpen={file ? onOpenFile : undefined} onIntent={file ? onIntentFile : undefined} />{call.text.slice(at + target.length)}</>;
  }
  const detail = call.detail || call.result;
  return detail ? <>{call.text} <Target text={detail} /></> : call.text;
}

function StepView({ item, running, lone = false }: { item: StretchItem; running: boolean; lone?: boolean }) {
  const t = useT();
  const media = useContext(CallMedia);
  const folder = useContext(ThreadFolder);
  const getThreadItems = useContext(ThreadItemsGetter);
  if (item.kind === "said") {
    const gist = thoughtGist(item.text);
    return <StepRow icon={stepIcon(item)} words={gist} live={item.live && running} testId="thread-thought" startOpen={lone}>
      {(lone || gist !== item.text.trim()) && <div className={cn(THOUGHT_PROSE, "select-text text-sm leading-[21px] prose-p:leading-[21px]")}><ChatMarkdown text={item.text} /></div>}
    </StepRow>;
  }
  if (item.kind === "thought") return running ? <StepRow icon={stepIcon(item)} words={t("thread_turn.thinking")} live /> : null;
  if (item.kind === "plan") {
    // What the list calls changed, the entry's own words a tone brighter; it opens to the list as it stood.
    const parts = planParts(item.plan, t, t("trace_report.locale"));
    return <StepRow icon={stepIcon(item)} testId="thread-plan-step" startOpen={lone}
      live={item.calls.some((call) => call.status === "running")}
      words={parts.map((part, index) => typeof part === "string" ? part : <Target key={index} text={part.entry} />)}>
      {item.plan.items.length > 0 && <PlanList items={item.plan.items} running={false} compact />}
    </StepRow>;
  }
  const call = item.call;
  const failed = isFailed(call);
  const tail = callTail(call, t);
  // A step that brought pictures back shows them small at its end, so the reader finds it.
  const pictures = pictureUrls(media.get(call.block.callId) ?? []);
  const filePath = callFilePath(call);
  // The click and its hover read the same file with the same change, so the hover fills the click's cache.
  const stepFile = () => threadStepSideFile(call.block, call.kind, filePath, folder, getThreadItems?.() ?? null);
  const openFile = filePath ? () => useSideFileStore.getState().show(stepFile()) : undefined;
  const intendFile = filePath ? (opening: boolean) => prefetchBesideFile(stepFile(), { opening }) : undefined;
  return <StepRow
    icon={stepIcon(item)}
    words={callLine(call, t, openFile, intendFile)}
    // The agent's own words for a command stay one hover away.
    title={callPurpose(call) || undefined}
    live={call.status === "running"}
    startOpen={lone && call.kind === "image"}
    ariaLabel={failed ? fill(t("thread_turn.call_failed"), { call: call.text }) : undefined}
    trailing={<>
      {tail && <span className="min-w-0 truncate text-muted-foreground/70">— {tail}</span>}
      <DiffStat added={call.added} removed={call.removed} />
      {failed && <X aria-hidden className="h-3 w-3 shrink-0 text-destructive/70" />}
      <LinePictures urls={pictures} />
    </>}>
    <CallDetails call={call} className="" />
  </StepRow>;
}

/** How many pictures a line shows at its end before the rest read "+3". */
export const LINE_PICTURES = 3;

/** The pictures a line's calls brought back, small at the end of the line. */
function LinePictures({ urls }: { urls: readonly string[] }) {
  if (urls.length === 0) return null;
  const shown = urls.slice(-LINE_PICTURES);
  const more = urls.length - shown.length;
  return <span className="flex shrink-0 items-center gap-1.5" data-testid="thread-line-pictures">
    {more > 0 && <span className="text-xs tabular-nums text-muted-foreground">+{more}</span>}
    {shown.map((url, index) => <ChatThumbnail key={`${index}:${url}`} src={url} alt="" loading="lazy" decoding="async" draggable={false}
      className="h-5 w-7 shrink-0 rounded-[4px] border border-border/80 bg-secondary object-cover object-top" />)}
  </span>;
}

/** From a stretch's first step to the end of its last call, when every call has ended. */
export function stretchTook(stretch: Stretch): number | null {
  let end = 0;
  for (const item of stretch.items) {
    if (item.kind !== "call") continue;
    const block = item.call.block;
    if (block.durationMs == null) return null;
    end = Math.max(end, block.startedMs + block.durationMs);
  }
  return end > stretch.startedMs && stretch.startedMs > 0 ? end - stretch.startedMs : null;
}

/** A line's words with its failure count set apart, so it reads at a glance. */
function lineWords(label: string, calls: readonly Call[], t: (key: string) => string, lang: string): ReactNode {
  const failed = calls.filter(isFailed).length;
  if (calls.length < 2 || failed === 0) return label;
  const tail = `, ${tr(t, `act.failed_${plural(lang, failed)}`, { count: failed })}`;
  if (!label.endsWith(tail)) return label;
  return <>{label.slice(0, -tail.length)}, <span className="text-destructive/80">{tail.slice(2)}</span></>;
}

/**
 * Everything between two things the agent said, as one line: what its calls
 * did, with a chevron. The line stays closed until the reader opens it; while
 * the turn works in it, it carries the live shine and the agent's newest
 * thought reads under it. Opened, it lists every step under it, one quiet
 * row each with its mark (no box), scrolling once the list runs long — a
 * lone call too, so every line opens the same way and a command's output
 * never lands in the thread unasked.
 */
function StretchView({ stretch, running }: { stretch: Stretch; running: boolean }) {
  const t = useT();
  const lang = t("trace_report.locale");
  const media = useContext(CallMedia);
  const imageFolder = useContext(ThreadImageFolder);
  const callSince = useContext(CallTurnSince);
  const [open, setOpen] = useState(false);
  const calls = stretch.items.flatMap((item) => item.kind === "call" ? [item.call] : []);
  const said = stretch.items.flatMap((item) => item.kind === "said" ? [item] : []);
  const plans = stretch.items.flatMap((item) => item.kind === "plan" ? [item] : []);
  // Only the wordless thought of a running turn: one live line, nothing to open.
  if (calls.length === 0 && said.length === 0 && plans.length === 0) return !running ? null
    : callSince ? <CallThinking since={callSince} /> : <WorkRow label={t("thread_turn.thinking")} live />;
  const title = stretch.title || groupPurpose(calls, t);
  // Changes to the agent's own to-do list name a line only when it did nothing else.
  const label = calls.length === 0
    ? plans.length > 0 ? planText(plans[plans.length - 1].plan, t, lang) : t(stretch.live ? "thread_turn.thinking" : "work_trace.thought")
    : title ? title : calls.length === 1 ? callWords(calls[0], t) : stretch.label;
  const failed = calls.length === 1 && isFailed(calls[0]);
  // What the agent is thinking right now; it folds into the card once it speaks.
  const now = stretch.live && !open ? said[said.length - 1] : undefined;
  const pictures = pictureUrls(calls.flatMap((call) => media.get(call.block.callId) ?? []));
  // The newest picture reads large under the line; the others stay small at its end.
  const shot = pictures[pictures.length - 1];
  const shownInStep = open && stretch.items.length === 1 && calls[0]?.kind === "image";
  const took = stretch.live ? null : stretchTook(stretch);
  return <div className="min-w-0">
    <WorkRow
      label={callSince ? <CallWork label={stretch.live && calls.length > 0 ? callWords(calls[calls.length - 1], t) : label} figure={figureOf(calls[calls.length - 1]?.kind)} live={stretch.live} since={callSince} />
        : calls.length > 1 && !title ? lineWords(label, calls, t, lang) : label}
      ariaLabel={stretch.live ? fill(t("thread_turn.steps_so_far"), { summary: label, count: stretch.items.length })
        : failed ? fill(t("thread_turn.call_failed"), { call: calls[0].text }) : undefined}
      trailing={<>
        {/* A titled line still says how many of its calls failed. */}
        {title && calls.length > 1 && calls.some(isFailed) && <span className="shrink-0 text-[13px] text-destructive/80">
          {tr(t, `act.failed_${plural(lang, calls.filter(isFailed).length)}`, { count: calls.filter(isFailed).length })}
        </span>}
        <DiffStat added={stretch.added} removed={stretch.removed} />
        {failed && <X aria-hidden className="h-3 w-3 shrink-0 text-destructive/70" />}
      </>}
      stamp={stretch.startedMs}
      took={took != null ? traceDuration(took) : undefined}
      aside={<LinePictures urls={pictures.slice(0, -1)} />}
      live={stretch.live && !callSince}
      expanded={open}
      onToggle={() => setOpen(!open)}>
      <div role="region" aria-label={t("thread_turn.steps")} data-testid="thread-steps"
        className="mb-1 mt-3 max-h-[22rem] overflow-y-auto overscroll-contain pr-1 scrollbar-jarvis">
        {stretch.items.map((item) => <StepView key={item.id} item={item} running={running} lone={stretch.items.length === 1} />)}
      </div>
    </WorkRow>
    {/* What the agent just saw, compact under the line, opening full size in the lightbox. */}
    {shot && !shownInStep && <div className="mt-3.5" data-testid="thread-line-picture">
      <MediaPreview
        src={shot}
        label={t("chat_media.image_fallback")}
        kind="image" bare eager={stretch.live}
        gallery={pictures.length > 1 ? pictures.map((url) => ({ src: url, label: t("chat_media.image_fallback") })) : undefined}
      />
    </div>}
    {calls.some(call => call.block.image?.mode === "inspect") && <ImageActivityStrip {...viewedImages(calls, imageFolder)} />}
    {/* One short sentence of it, at reading size: the rest is in the opened list. */}
    {now && <p data-testid="thread-thought-live" title={flattenMarks(now.text)}
      className="m-0 mt-3 text-[15px] leading-[21px] text-foreground/95 [overflow-wrap:anywhere]">{thoughtGist(now.text)}</p>}
  </div>;
}

function clock(ms: number): string {
  return fmtClock(ms, localeForUiLanguage(useI18nStore.getState().ui));
}

/** Whether this thread's agent acts on "ultrathink" / "ultracode" (Claude Code), so they show in its rainbow. */
export const MagicWords = createContext(false);

/** Whether this thread's agent reads slash commands, so a sent `/goal` shows in the command blue. */
export const SlashCommands = createContext(false);

/** A sent message naming other threads, pull requests or files: each as its inline link, inside the sentence. */
function SentWithLinks({ text, magic }: { text: string; magic: boolean }) {
  const openBeside = useContext(ChatPathOpener);
  const pathDrag = useContext(ChatPathDrag);
  return <>{splitThreadLinks(text).map((part, index) => "sessionId" in part
    ? <CodingAgentLink key={index} threadRef={part.sessionId} label={part.label} words={part.label} />
    : <span key={index}>{splitFileLinks(part.text).map((chunk, i) => "path" in chunk
      ? <FileRefChip key={i} fileRef={{ path: chunk.path }} written={chunk.path}
          dragInfo={pathDrag?.(chunk.path)} onOpen={() => openBeside?.(chunk.path)} />
      : <SentTextWithPullRequests key={i} text={chunk.text} magic={magic} />)}</span>)}</>;
}

const UserBubble = memo(function UserBubble({ item }: { item: UserItem }) {
  const t = useT();
  const magic = useContext(MagicWords);
  const { quotes, body } = splitLeadingQuotes(item.text);
  const command = useContext(SlashCommands) ? sentCommandSpan(body) : null;
  const hasInlineLinks = splitThreadLinks(body).some((part) => "sessionId" in part)
    || splitFileLinks(body).some((part) => "path" in part)
    || /\]\(https:\/\/github\.com\/[^)\s]+\/pull\/[1-9]\d*\)/.test(body);
  const menuRef = useMessageMenu(item.text);
  return <div ref={menuRef} className="group flex flex-col items-end gap-1" data-testid="thread-user-message" data-prompt-id={item.id}>
    {item.author && <div className="flex items-center gap-1.5 pr-1 text-xs text-muted-foreground" data-testid="thread-message-author">
      <Bot aria-hidden className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate">{t("society.chat.coding_thread_author").replace("{0}", item.author.name)}</span>
    </div>}
    <div className="max-w-[80%] rounded-2xl bg-secondary px-4 py-2.5 text-foreground">
      <SentFiles files={item.attachments} hasBody={Boolean(body || quotes.length > 0)} />
      <SentQuoteBlocks quotes={quotes} />
      {body && <div className="whitespace-pre-wrap text-base leading-6 [overflow-wrap:anywhere]">{hasInlineLinks
        ? <SentWithLinks text={body} magic={magic} />
        : magic || command
          ? <MagicWordText text={body} magic={magic} commands={command ? [command] : []} />
          : body}</div>}
    </div>
    <div className="flex items-center gap-1 pr-1 text-xs text-muted-foreground opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100">
      <span className="tabular-nums">{clock(item.tsMs)}</span>
      {item.text && <CopyButton text={item.text} label={t("ide_threads.copy_message")} />}
    </div>
  </div>;
});

/** How a surface answers an approval: by its id, the person's decision and where an "always" lives. */
export type Decide = ApprovalDecide;

/** A call still waiting for the person: an open question or an undecided approval. */
function waitsForPerson(block: ToolBlock): boolean {
  return waitsOnCard(block) || Boolean(block.approval && block.approval.decision === null);
}

function pendingLabel(block: ToolBlock, t: (key: string) => string): { icon: ReactNode; text: string } | null {
  if (block.question && !block.question.closed) return { icon: <MessageCircleQuestion className="h-3.5 w-3.5" />, text: t("thread_turn.waiting_answer") };
  if (block.approval && block.approval.decision === null) {
    return { icon: <ShieldAlert className="h-3.5 w-3.5" />, text: fill(t("thread_turn.waiting_approval"), { summary: block.approval.summary || block.name }) };
  }
  return null;
}

/**
 * An approval answered in the turn itself, on the shared action card: what
 * the agent asks for in plain words, with "Allow once" first.
 */
export function ApprovalPrompt({ block, onDecide }: { block: ToolBlock; onDecide?: Decide }) {
  return <ApprovalActionCard block={block} onDecide={onDecide} />;
}

/**
 * A finished turn read the short way: its steps and thoughts fold behind one
 * "Worked for …" line, and the answer stays in view.
 *
 * The answer is the last run of prose. A thought or a step that arrives after
 * those words (a thinking snapshot landing once the text is already on screen)
 * must not pull the answer into the fold. Prose written before an earlier
 * step stays with the work; prose that only thoughts separate from the answer
 * is part of it. A turn with no step at all has nothing to fold.
 * A card the turn ended on is no step: it stays with the answer it belongs to.
 */
/**
 * Rows with each run of sub-agents spawned one after another drawn as one
 * line of the thread ("Ran 3 sub-agents"), a lone sub-agent too, so a batch
 * of agents reads like any other step instead of burying the conversation.
 */
export function joinAgentRuns(rows: readonly ThreadRow[]): (ThreadRow | { kind: "agents"; id: string; blocks: ToolBlock[] })[] {
  const out: (ThreadRow | { kind: "agents"; id: string; blocks: ToolBlock[] })[] = [];
  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    if (row.kind !== "agent") { out.push(row); continue; }
    let j = i;
    while (j + 1 < rows.length && rows[j + 1].kind === "agent") j++;
    const run = rows.slice(i, j + 1) as Extract<ThreadRow, { kind: "agent" }>[];
    out.push({ kind: "agents", id: `agents:${row.id}`, blocks: run.map((entry) => entry.block) });
    i = j;
  }
  return out;
}

export { foldFinished } from "./threadWork";

/** "Working for 12s" with the ticking clock in place of the duration. */
function WorkingFor({ since }: { since: number }) {
  const t = useT();
  const [before, after = ""] = t("thread_turn.working_for").split("{duration}");
  return <>{before}<Elapsed since={since} />{after}</>;
}

/**
 * The foot of a running turn: the person's own pet at work, its clock, and
 * how many sub-agents work with it. Before anything has arrived (the agent is
 * still connecting) the pet says it gets ready instead of claiming work.
 * Screen readers hear "Working for 12s".
 */
function WorkingLine({ since, starting, turn, usage }: {
  since: number; starting: boolean;
  /** Absent while the message is still on its way and no turn exists. */
  turn?: TurnItem;
  /** Tokens so far (`usage_delta`): new input up, output down, as a coding CLI shows them. */
  usage?: Record<string, number> | null;
}) {
  const t = useT();
  const lang = t("trace_report.locale");
  const sent = inputTokens(usage);
  const known = useContext(CurrentSubagents);
  const agents = turn ? (known ?? listSubagents([turn])).filter((entry) => entry.turnId === turn.id && entry.status === "running").length : 0;
  const made = outputTokens(usage);
  const tokens = sent || made != null ? fill(t("thread_turn.tokens_hint"), {
    input: formatTokens(sent?.fresh ?? 0), cached: formatTokens(sent?.cached ?? 0), output: formatTokens(made ?? 0),
  }) : "";
  return <div className="-mt-1 flex h-10 min-w-0 items-center gap-2.5 text-sm text-muted-foreground" data-testid="thread-working">
    <span className="sr-only"><WorkingFor since={since} /></span>
    <PetMark size={40} state="working" />
    {starting && <span aria-hidden className="live-tool-shine truncate text-[15px] leading-[21px]">{t("thread_turn.getting_ready")}</span>}
    <span aria-hidden className="shrink-0 text-xs tabular-nums text-muted-foreground/80"><Elapsed since={since} /></span>
    {tokens && <span className="shrink-0 text-xs tabular-nums text-muted-foreground/80" title={tokens} aria-label={tokens} data-testid="thread-working-tokens">
      {sent && <>· ↑ {formatTokens(sent.fresh)} </>}{made != null && <>· ↓ {formatTokens(made)}</>}
    </span>}
    {agents > 0 && <span className="truncate text-xs text-muted-foreground/80">· {fill(t(`thread_turn.subagents_working_${plural(lang, agents)}`), { count: agents })}</span>}
  </div>;
}

/**
 * The live line of a turn being set up on another computer, until the agent's
 * first output: "Setting up on <computer>" with the clock, then one line per
 * step under a thin rail. A finished step keeps its time and a check; the
 * step under way shines and ticks.
 */
export function SetupLine({ steps, since }: { steps: readonly SetupStep[]; since: number }) {
  const t = useT();
  const where = steps.find((entry) => entry.where)?.where ?? "";
  const label = (entry: SetupStep) => fill(t(`thread_turn.setup_step_${entry.step}`), {
    host: entry.host || "git", cli: entry.cli || "the agent",
  });
  return <div className="min-w-0 text-sm text-muted-foreground" data-testid="thread-working">
    <div className="flex h-9 min-w-0 items-center gap-2" data-testid="thread-setting-up">
      <PetMark size={32} state="working" />
      <span className="live-tool-shine truncate">{where ? fill(t("thread_turn.setup_on"), { where }) : t("thread_turn.setup_generic")}</span>
      <span aria-hidden className="text-muted-foreground/50">·</span>
      <span className="shrink-0 text-muted-foreground/80"><Elapsed since={since} /></span>
    </div>
    <ul className="ml-[15.5px] mt-0.5 space-y-0.5 border-l border-border/70 pl-3.5" data-testid="thread-setup-steps">
      {steps.map((entry, index) => {
        const next = steps[index + 1];
        return <li key={`${index}:${entry.step}`} className="flex min-w-0 items-center gap-1.5 text-[13px] leading-5" data-step={entry.step} data-done={next ? "true" : "false"}>
          {next
            ? <><Check aria-hidden className="h-3 w-3 shrink-0 text-muted-foreground/70" /><span className="truncate text-muted-foreground/80">{label(entry)}</span>
              <span className="shrink-0 text-xs tabular-nums text-muted-foreground/60">{traceDuration(Math.max(0, next.atMs - entry.atMs))}</span></>
            : <><span aria-hidden className="h-3 w-3 shrink-0" /><span className="live-tool-shine truncate text-muted-foreground/90">{label(entry)}</span>
              <span className="shrink-0 text-xs text-muted-foreground/60"><Elapsed since={entry.atMs} /></span></>}
        </li>;
      })}
    </ul>
  </div>;
}

/**
 * The live line of a turn whose agent ended its message and waits for its own
 * background tasks: a quiet heading with the clock, then one line per task
 * under a thin rail, so a long task name never runs into the next one.
 */
function BackgroundWait({ tasks, since }: { tasks: readonly string[]; since: number }) {
  const t = useT();
  const lang = t("trace_report.locale");
  return <div className="min-w-0 text-sm text-muted-foreground" data-testid="thread-working">
    <div className="flex h-9 min-w-0 items-center gap-2" data-testid="thread-waiting-background">
      <PetMark size={32} state="working" />
      <span className="live-tool-shine truncate">{fill(t(`thread_turn.waiting_background_${plural(lang, tasks.length)}`), { count: tasks.length })}</span>
      <span aria-hidden className="text-muted-foreground/50">·</span>
      <span className="shrink-0 text-muted-foreground/80"><Elapsed since={since} /></span>
    </div>
    <ul className="ml-[15.5px] mt-0.5 space-y-0.5 border-l border-border/70 pl-3.5" data-testid="thread-waiting-tasks">
      {tasks.map((task, index) => <li key={`${index}:${task}`} className="truncate text-[13px] leading-5 text-muted-foreground/90" title={task}>{task}</li>)}
    </ul>
  </div>;
}

/**
 * Where the coding agent compacted its own conversation: one quiet line
 * across the turn. While it compacts, the mark presses its lines together and
 * the hairlines draw in ("Compacting the conversation" with the clock); once
 * done, the line stays as a divider with how far it shrank the context.
 */
export function CompactionLine({ block, running }: { block: ToolBlock; running: boolean }) {
  const t = useT();
  const live = running && block.output === null && block.abandonedMs === undefined;
  const info = compactionInfo(block);
  const failed = block.isError;
  const before = info.tokensBefore != null ? formatTokens(info.tokensBefore) : "";
  const after = info.tokensAfter != null ? formatTokens(info.tokensAfter) : "";
  const words = live ? t("thread_turn.compacting")
    : failed ? t("thread_turn.compaction_failed")
      : before && after ? fill(t("thread_turn.compacted_tokens"), { before, after })
        : before ? fill(t("thread_turn.compacted_from"), { before })
          : t("thread_turn.compacted");
  const took = !live && block.durationMs != null && block.durationMs >= 1000 ? traceDuration(block.durationMs) : "";
  const title = failed && info.error ? info.error : t(info.trigger === "manual" ? "thread_turn.compaction_manual_hint" : "thread_turn.compaction_hint");
  const state = String(live);
  return <div role={live ? "status" : "note"} title={title} data-testid="thread-compaction" data-live={state} data-failed={failed ? "true" : "false"}
    className="compaction-line flex min-w-0 items-center gap-3 text-[13px] leading-5 text-muted-foreground">
    <span aria-hidden className="compaction-rail" data-side="left" data-live={state} />
    <span className={cn("flex min-w-0 shrink items-center gap-2", failed && "text-destructive/80")}>
      <span aria-hidden className="compaction-mark" data-live={state}><span /><span /><span /></span>
      <span className={cn("truncate", live && "live-tool-shine")}>{words}</span>
      {live && <><span aria-hidden className="text-muted-foreground/50">·</span>
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground/80"><Elapsed since={block.startedMs} /></span></>}
      {took && <><span aria-hidden className="text-muted-foreground/50">·</span>
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground/70">{took}</span></>}
    </span>
    <span aria-hidden className="compaction-rail" data-side="right" data-live={state} />
  </div>;
}

export interface ThreadTurnProps {
  turn: TurnItem;
  /**
   * Where the person answers a waiting call. A thread answers in its
   * composer, so the turn only says it waits; an agent chat ("inline") draws
   * the question card and the approval buttons in the turn itself.
   */
  prompts?: "composer" | "inline";
  onDecide?: Decide;
  /**
   * Steps that belong to this turn's work without being blocks of it (a
   * memory receipt posted after the turn). They sit with the work, above the
   * answer, and fold with it.
   */
  extras?: { key: string; node: ReactNode }[];
  /** A quiet note on a finished turn's closing line: tokens, cost. */
  receipt?: ReactNode;
  /**
   * How the turn reads. A coding thread counts its work ("Working for 12s",
   * "Worked for 40s"). A plain chat has a thought and an answer: the thought
   * streams under a shimmering "Thinking" and folds into "Thought for 3s"
   * once the answer begins (`ChatThought`), and no duration sits under the
   * answer.
   */
  tone?: "work" | "chat";
  /**
   * The agent's to-do list after each of its list calls, folded over the
   * whole conversation (`usePlanViews`). A turn drawn on its own reads the
   * list from its own calls.
   */
  plans?: ReadonlyMap<string, PlanView>;
  /** Fork the conversation at this finished turn into a new thread. */
  onFork?: (turnId: string, options?: { worktree?: boolean }) => Promise<void> | void;
  forkDisabled?: boolean; revertDisabled?: boolean; canForkWorktree?: boolean; isEarlierTurn?: boolean;
}

/**
 * One turn of a conversation the way a thread reads it. The Agentic IDE's
 * threads and every agent chat draw their turns with it, so a turn looks and
 * behaves the same wherever it is read — streaming, finished or reloaded.
 */
export const ThreadTurn = memo(function ThreadTurn({ turn, prompts = "composer", onDecide, extras, receipt, tone = "work", plans: shared, onFork, forkDisabled, revertDisabled, canForkWorktree, isEarlierTurn }: ThreadTurnProps) {
  const t = useT();
  const lang = t("trace_report.locale");
  const parentOpener = useContext(ChatPathOpener);
  const folder = useContext(ThreadFolder);
  const getThreadItems = useContext(ThreadItemsGetter);
  const turnRef = useRef(turn);
  turnRef.current = turn;
  const openTurnPath = useCallback(
    (path: string, line?: number, folders?: string[]) =>
      openThreadChatPath(path, folder, line, folders, turnRef.current, getThreadItems?.() ?? null),
    [folder, getThreadItems],
  );
  const resolveTurnDrag = useCallback(
    (path: string, folders?: string[]) =>
      resolveThreadChatDrag(path, folder, folders, turnRef.current, getThreadItems?.() ?? null),
    [folder, getThreadItems],
  );
  const prefetchTurnPath = useCallback(
    (path: string, opening: boolean, folders?: string[]) =>
      prefetchThreadChatPath(path, folder, folders, turnRef.current, getThreadItems?.() ?? null, opening),
    [folder, getThreadItems],
  );
  const turnOpener = parentOpener ? openTurnPath : null;
  const turnPrefetch = parentOpener ? prefetchTurnPath : null;
  const turnDrag = parentOpener ? resolveTurnDrag : null;
  const turnFileStat = useTurnFileStat(turn, folder, getThreadItems, Boolean(parentOpener));
  const running = turn.status === "running";
  const inline = prompts === "inline";
  // Spoken in a voice call; `call-`: the agent answers aloud too.
  const aloud = turn.id.startsWith("call-");
  const inCall = running && (aloud || turn.id.startsWith("voice-"));
  const images = useImageActivity(turn, tone === "chat" ? "turn" : "work");
  const pictures = useMemo(() => callPictures(turn.blocks, images.hidden), [turn.blocks, images.hidden]);
  const plans = useMemo(() => shared ?? planViews(planOps([turn]), planSpans([turn])), [shared, turn]);
  const credentials = turn.blocks.filter((block): block is ToolBlock => block.kind === "tool" && Boolean(block.credential));
  const drafts = turn.blocks.filter((block): block is ToolBlock => block.kind === "tool" && Boolean(block.draft));
  // IDE timelines have their own sessions, independent of the front page's active
  // chat. Older events have no copy_only flag, so keep these drafts local too.
  const draftCards = drafts.map(({ draft }) => <OutboundDraftCard key={draft!.draftId} standalone={draft!} copyOnly />);
  const rows = useMemo(
    () => buildThreadRows(turn.blocks, { t, lang, status: turn.status, plans }).filter((row) => !(row.kind === "text" && pictures.moved.has(row.block.id)) && !(row.kind === "pending" && (row.block.credential || row.block.draft))),
    [turn.blocks, t, lang, turn.status, pictures, plans],
  );
  // Finished: every step and thought folds behind one "Worked for …" line; the answer stays.
  const { work, answer: tail } = useMemo(() => (running ? { work: rows, answer: [] } : foldFinished(rows)), [rows, running]);
  const answer = useMemo(() => answerText(tone === "chat" ? rows : tail), [tone, rows, tail]);
  const sessionId = useContext(ThreadSessionId);
  const forkThisTurn = onFork && !forkDisabled ? () => onFork(turn.id) : undefined;
  const forkThisTurnWorktree = onFork && !forkDisabled && canForkWorktree ? () => onFork(turn.id, { worktree: true }) : undefined;
  const menuRef = useAnswerMenu(turn.id, answer, running, forkThisTurn, sessionId, forkThisTurnWorktree);
  const [workOpen, setWorkOpen] = useState(false);
  // The sub-agents it spawned stay in view under the fold: each opens its own conversation.
  const agents = useMemo(() => work.filter((row) => row.kind === "agent"), [work]);
  // What the person told it mid-turn stays in view under the fold too.
  const steers = useMemo(() => work.filter(isSteerRow), [work]);
  // A call that still waits for the person never folds away.
  const waiting = useMemo(() => work.filter((row) => row.kind === "pending" && waitsForPerson(row.block)), [work]);
  const foldedWork = useMemo(
    () => work.filter((row) => row.kind !== "agent" && !isSteerRow(row) && !waiting.includes(row)),
    [work, waiting],
  );
  const waitingOn = running ? turn.waitingOn ?? [] : [];
  const { offline, extraRows } = networkWorkLog(running, turn.networkNotices, extras);
  // A turn that only compacted the conversation (`/compact`): its line is the whole turn.
  const onlyCompaction = turn.blocks.length > 0 && turn.blocks.every(isCompaction);
  const folded = !running && !onlyCompaction && (foldedWork.length > 0 || extraRows.length > 0);
  const duration = turn.durationMs != null ? traceDuration(turn.durationMs) : "";
  const hasAnswer = Boolean(answer || images.generated || drafts.length);
  const timed = (key: string) => duration ? fill(t(`thread_turn.${key}_after`), { duration }) : t(`thread_turn.${key}`);
  const workedFor = duration ? fill(t("thread_turn.worked_for"), { duration }) : "";
  const foldLabel = turn.status === "cancelled" ? timed("stopped")
    : turn.status === "error" ? timed("failed")
      : workedFor || t("thread_turn.worked");
  const closing = turn.status === "cancelled" ? timed("stopped")
    : turn.status === "error" ? timed("failed")
      : answer || onlyCompaction ? workedFor : hasAnswer ? "" : timed("no_answer");
  const renderRows = (list: readonly ThreadRow[]) => {
    const joined = joinStretches(joinAgentRuns(list), { t, lang, running, titles: turn.toolTitles, thoughtsApart: true });
    const fallback = t("chat_media.image_fallback");
    const nodes: ReactNode[] = [];
    for (let i = 0; i < joined.length; i++) {
      const entry = joined[i];
      if (entry.kind === "text" && entry.block.id.startsWith("media-")) {
        const first = standaloneImageOf(entry.text, fallback);
        if (first) {
          const images: GalleryImage[] = [first];
          let j = i + 1;
          while (j < joined.length) {
            const next = joined[j];
            if (next.kind !== "text" || !next.block.id.startsWith("media-")) break;
            const img = standaloneImageOf(next.text, fallback);
            if (!img) break;
            images.push(img);
            j++;
          }
          if (images.length >= 2) {
            nodes.push(<div key={`media-strip:${entry.id}`} className={cn(PROSE, THREAD_MEDIA)}><MediaImageStrip items={images} /></div>);
            i = j - 1;
            continue;
          }
        }
      }
      nodes.push(entry.kind === "stretch" ? <StretchView key={entry.id} stretch={entry} running={running} />
        : entry.kind === "agents" ? <SubagentRun key={entry.id} blocks={entry.blocks} turn={turn} /> : renderRow(entry));
    }
    return nodes;
  };
  const renderRow = (row: ThreadRow) => {
    // Work is drawn as stretches (renderRows); a thought reads as one sentence between them.
    if (row.kind === "work") return null;
    if (row.kind === "thought") return <ThoughtSentence key={row.id} text={row.text} />;
    if (row.kind === "text" && isSteerRow(row)) {
      const steer = splitLeadingQuotes(row.text);
      return <div key={row.id} className="flex justify-end" data-testid="thread-steer-message">
        <div className="max-w-[80%] rounded-2xl bg-secondary px-4 py-2.5 text-foreground">
          <SentFiles files={row.block.attachments ?? []} hasBody={Boolean(steer.body || steer.quotes.length > 0)} />
          <SentQuoteBlocks quotes={steer.quotes} />
          {steer.body && <div className="whitespace-pre-wrap text-base leading-6 [overflow-wrap:anywhere]">{steer.body}</div>}
        </div>
      </div>;
    }
    if (row.kind === "text") return <div key={row.id} className={cn("relative", PROSE, row.block.id.startsWith("media-") ? THREAD_MEDIA : THREAD_SHOWN)}>
      {aloud && <SpokenMark />}<ChatMarkdown text={row.text} /></div>;
    if (row.kind === "agent") return <SubagentRun key={row.id} blocks={[row.block]} turn={turn} />;
    if (row.kind === "plan") return <PlanCard key={row.id} plan={row.plan} running={running} />;
    if (row.kind === "compaction") return <CompactionLine key={row.id} block={row.block} running={running} />;
    if (row.block.credential) return <CredentialCard key={row.id} credential={row.block.credential} />;
    if (inline) {
      if (row.block.question) return <QuestionCard key={row.id} question={row.block.question} />;
      if (row.block.approval && row.block.approval.decision === null) return <ApprovalPrompt key={row.id} block={row.block} onDecide={onDecide} />;
      return null;
    }
    const pending = pendingLabel(row.block, t);
    return pending ? <WorkRow key={row.id} icon={pending.icon} label={pending.text} live /> : null;
  };
  if (tone === "chat") {
    // A plain chat: its thought, its answer, and a quiet closing line.
    const textRows = rows.filter((row) => row.kind === "text");
    const ending = turn.status === "cancelled" ? timed("stopped")
      : turn.status === "error" ? timed("failed")
        : !hasAnswer ? timed("no_answer") : "";
    return <ChatPathOpener.Provider value={turnOpener}><ChatPathPrefetch.Provider value={turnPrefetch}><ChatPathDrag.Provider value={turnDrag}><ChatFileStat.Provider value={turnFileStat}><PictureLayoutContext.Provider value="compact"><CallMedia.Provider value={pictures.byCall}><div ref={menuRef} className="min-w-0 space-y-1.5" data-testid="thread-turn" data-status={turn.status}>
      <ChatThought turn={turn} answering={textRows.length > 0} />
      {images.strip}
      {textRows.map(renderRow)}
      {draftCards}
      {offline && <NetworkResumeLine item={offline} />}
      {!running && <>
        <ActionLinkCards turn={turn} />
        <TurnFailed turn={turn} />
        <div className="flex items-center gap-1.5 pt-1 text-xs text-muted-foreground" data-testid="thread-turn-closing">
          {ending && <span>{ending}</span>}
          {answer && <CopyButton text={answer} label={t("thread_turn.copy_answer")} />}
          {answer && <ReadAloudButton id={turn.id} text={answer} sessionId={sessionId} />}
          {onFork && <ForkButton onFork={(options) => (options ? onFork(turn.id, options) : onFork(turn.id))} disabled={forkDisabled} canForkWorktree={canForkWorktree} hasCheckpoint={Boolean(turn.checkpoint)} isEarlierTurn={isEarlierTurn} />}
          {sessionId && !sessionId.startsWith("agent:") && (turn.checkpoint || revertDisabled !== undefined) &&
            <TimeMachine key={turn.id} turn={turn} sessionId={sessionId} disabled={revertDisabled ?? forkDisabled} />}
        </div>
      </>}
    </div></CallMedia.Provider></PictureLayoutContext.Provider></ChatFileStat.Provider></ChatPathDrag.Provider></ChatPathPrefetch.Provider></ChatPathOpener.Provider>;
  }
  const extraNodes = extraRows.map((extra) => <div key={`extra:${extra.key}`} className="min-w-0">{extra.node}</div>);
  // A running turn's streaming answer is its tail; extra steps go above it.
  const shown = folded ? tail : rows;
  let extraAt = shown.length;
  // In a call the text may be one of many things said along the way: the work before it is over.
  if (!folded && !inCall) while (extraAt > 0 && shown[extraAt - 1].kind === "text") extraAt--;
  // One 20 px gap between every block of the turn: a paragraph, a line of
  // work, a card. Lines of work give some of it back (WorkRow).
  return <ChatPathOpener.Provider value={turnOpener}><ChatPathPrefetch.Provider value={turnPrefetch}><ChatPathDrag.Provider value={turnDrag}><ChatFileStat.Provider value={turnFileStat}><PictureLayoutContext.Provider value="compact"><CallMedia.Provider value={pictures.byCall}><CallTurnSince.Provider value={inCall ? turn.startedMs : null}><div ref={menuRef} className="flex min-w-0 flex-col gap-5" data-testid="thread-turn" data-status={turn.status}>
    {folded && <div>
      <button type="button" aria-expanded={workOpen} onClick={() => setWorkOpen((value) => !value)} data-testid="thread-worked-for"
        className="-my-1.5 flex items-center gap-1 rounded-lg py-[3.5px] text-[15px] leading-[21px] text-muted-foreground transition-colors duration-100 hover:text-foreground-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <span className="tabular-nums">{foldLabel}</span>
        <ChevronRight aria-hidden strokeWidth={2.25} className={cn("h-3.5 w-3.5 transition-transform duration-100 ease-out motion-reduce:transition-none", workOpen && "rotate-90")} />
      </button>
      {workOpen && <div className="flex flex-col gap-5 pb-3 pt-6" data-testid="thread-worked-steps">
        {renderRows(foldedWork)}
        {extraNodes}
      </div>}
      <div aria-hidden className="mt-3 border-b border-border/70" />
    </div>}
    {folded && agents.length > 0 && <div className="flex flex-col gap-5" data-testid="thread-turn-subagents">{renderRows(agents)}</div>}
    {folded && steers.map(renderRow)}
    {folded && waiting.map(renderRow)}
    {credentials.map((block) => <CredentialCard key={block.credential!.requestId} credential={block.credential!} />)}
    {renderRows(shown.slice(0, extraAt))}
    {!folded && extraNodes}
    {renderRows(shown.slice(extraAt))}
    {draftCards}
    {(!running || waitingOn.length > 0) && <ActionLinkCards turn={turn} />}
    {images.strip}
    {running
      ? offline ? <NetworkResumeLine item={offline} /> : waitingOn.length > 0
        ? <BackgroundWait tasks={waitingOn} since={turn.startedMs} />
        : turn.blocks.length === 0 && (turn.setup?.length ?? 0) > 0
        ? <SetupLine steps={turn.setup!} since={turn.startedMs} />
        : !inCall ? <WorkingLine since={turn.startedMs} starting={turn.blocks.length === 0} turn={turn} usage={turn.liveUsage} />
          : rows[rows.length - 1]?.kind !== "work" && <CallThinking since={turn.startedMs} figure={rows[rows.length - 1]?.kind === "agent" ? "pulse" : "orbit"} />
      : <>
        <TurnFailed turn={turn} />
        <ChangedFiles turn={turn} sessionId={sessionId} undoDisabled={revertDisabled ?? forkDisabled} />
        <div className="-mt-3 flex items-center gap-1.5 text-xs text-muted-foreground empty:hidden" data-testid="thread-turn-closing">
          {!folded && closing && <span>{closing}</span>}
          {folded && !hasAnswer && <span>{t("thread_turn.no_answer")}</span>}
          {receipt && <span className="inline-flex items-center gap-1.5 tabular-nums">
            {((!folded && closing) || (folded && !hasAnswer)) && <span aria-hidden className="text-muted-foreground/50">·</span>}
            {receipt}
          </span>}
          {answer && <CopyButton text={answer} label={t("thread_turn.copy_answer")} />}
          {answer && <ReadAloudButton id={turn.id} text={answer} sessionId={sessionId} />}
          {onFork && <ForkButton onFork={(options) => (options ? onFork(turn.id, options) : onFork(turn.id))} disabled={forkDisabled} canForkWorktree={canForkWorktree} hasCheckpoint={Boolean(turn.checkpoint)} isEarlierTurn={isEarlierTurn} />}
          {sessionId && !sessionId.startsWith("agent:") && (turn.checkpoint || revertDisabled !== undefined) &&
            <TimeMachine key={turn.id} turn={turn} sessionId={sessionId} disabled={revertDisabled ?? forkDisabled} />}
        </div>
      </>}
  </div></CallTurnSince.Provider></CallMedia.Provider></PictureLayoutContext.Provider></ChatFileStat.Provider></ChatPathDrag.Provider></ChatPathPrefetch.Provider></ChatPathOpener.Provider>;
});

/** The thread the timeline shows, for the cards that act on it (a side question's Close). */
export const ThreadSessionId = createContext<string | null>(null);

/** A side question longer unanswered than this lost its answer (the app restarted meanwhile). */
const ASIDE_LOST_MS = 6 * 60_000;

/**
 * A side question (`/btw`) and its answer. The agent answered it from a copy
 * of the conversation while its work went on; none of it reaches the agent.
 */
function AsideCard({ item }: { item: NoticeItem }) {
  const t = useT();
  const sessionId = useContext(ThreadSessionId);
  const question = String(item.data.question ?? item.text);
  const answer = String(item.data.answer ?? "");
  const error = String(item.data.error ?? "");
  const lost = !item.resolved && Date.now() - item.tsMs > ASIDE_LOST_MS;
  return <div className="rounded-lg border border-border bg-secondary/40 px-4 py-3" data-testid="thread-aside">
    <div className="flex items-start gap-2">
      <p className="min-w-0 flex-1 whitespace-pre-wrap text-sm leading-6 text-foreground [overflow-wrap:anywhere]">
        <span className="text-info" data-testid="command-word">/btw</span> {question}
      </p>
      {sessionId && <button type="button" aria-label={t("ide_threads.aside_close")} title={t("ide_threads.aside_close")}
        data-testid="thread-aside-close" onClick={() => { void dismissAside(sessionId, String(item.data.aside_id ?? "")).catch(() => undefined); }}
        className="-me-1 rounded p-1 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <X className="h-3.5 w-3.5" />
      </button>}
    </div>
    <div className="mt-2 border-t border-border pt-2" data-testid="thread-aside-answer">
      {item.resolved === "done" && answer
        ? <div className={PROSE}><ChatMarkdown text={answer} /></div>
        : item.resolved || lost
          ? <p className="text-sm text-muted-foreground">{error || t("ide_threads.aside_lost")}</p>
          : <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />{t("ide_threads.aside_thinking")}
          </p>}
    </div>
    <p className="mt-2 text-xs text-faint-foreground">{t("ide_threads.aside_label")}</p>
  </div>;
}

const FailedQueuedBubble = memo(function FailedQueuedBubble({ item }: { item: NoticeItem }) {
  const t = useT();
  const body = typeof item.data.typed === "string" && item.data.typed ? item.data.typed : item.text;
  const attachments = userAttachments(item.data.attachments);
  return <div className="group flex flex-col items-end gap-1" data-testid="thread-dequeued-message">
    <div className="max-w-[80%] rounded-2xl bg-secondary px-4 py-2.5 text-foreground">
      <SentFiles files={attachments} hasBody={Boolean(body)} />
      {body && <div className="whitespace-pre-wrap text-base leading-6 [overflow-wrap:anywhere]">{body}</div>}
    </div>
    <div className="flex items-center gap-1.5 pr-1 text-xs">
      <span role="alert" className="text-destructive">{t("agent_chat.delivery_failed")}</span>
      {body && <CopyButton text={body} label={t("ide_threads.copy_message")} />}
    </div>
  </div>;
});

function ErrorLine({ text }: { text: string }) {
  return <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{text}</p>;
}

/** Why a turn failed. Going on after a usage limit is the question card's job (limit_resume.py). */
function TurnFailed({ turn }: { turn: TurnItem }) {
  const t = useT();
  if (turn.status !== "error" || !turn.error) return null;
  return <ErrorLine text={turnErrorText(turn.error, t) ?? turn.error} />;
}

/** One item of the conversation, drawn by its kind. */
const ItemView = memo(function ItemView({ item, tone, plans, onFork, forkDisabled, revertDisabled, canForkWorktree, isEarlierTurn }: { item: TimelineItem } & Pick<ThreadTurnProps, "tone" | "plans" | "onFork" | "forkDisabled" | "revertDisabled" | "canForkWorktree" | "isEarlierTurn">) {
  if (item.type === "user") return <UserBubble item={item} />;
  if (item.type === "turn") return <ThreadTurn turn={item} tone={tone} plans={plans} onFork={onFork} forkDisabled={forkDisabled} revertDisabled={revertDisabled} canForkWorktree={canForkWorktree} isEarlierTurn={isEarlierTurn} />;
  if (item.type === "error") return <ErrorLine text={item.text} />;
  if (item.type === "notice") {
    if (item.inWorkLog) return null;
    if (isDevinNotice(item.kind)) return <DevinNoticeLine item={item} />;
    if (item.kind === "turn_edit") return <ThreadSessionId.Consumer>{id =>
      <TimeMachineNotice item={item} sessionId={id} disabled={revertDisabled} />}</ThreadSessionId.Consumer>;
    const quiet = quietNoticeLine(item);
    if (quiet) return quiet;
    if (item.kind === ASIDE_ASKED) return <AsideCard item={item} />;
    if (item.kind === CONVERSATION_CLEARED) return <ClearedLine />;
    if (item.kind === "message_dequeued") return <FailedQueuedBubble item={item} />;
    return <p data-testid={item.kind === "thread_command" && item.text.includes("\n") ? "thread-command-notice" : undefined} className={item.kind === "thread_command" && item.text.includes("\n") ? "overflow-x-auto whitespace-pre-wrap rounded-xl border border-border bg-muted/40 px-3.5 py-2.5 font-mono text-xs leading-5 text-foreground/90" : "text-center text-xs text-muted-foreground"}>{item.agentName ? `${item.agentName}: ` : ""}{item.text}</p>;
  }
  return <div className="rounded-xl border border-border px-3 py-2 text-sm">
    <p className="mb-1 text-xs text-muted-foreground">Message from {item.message.sender_name}</p>
    <div className={PROSE}><ChatMarkdown text={item.message.text} /></div>
  </div>;
});

/**
 * The agent's to-do list after each of its list calls, over the whole
 * conversation: a task changed in this turn may have been made in an earlier
 * one. The map keeps its identity until a list call arrives or ends, so a
 * streaming answer does not redraw every turn. The turns' times only take
 * the idle time between turns out of an entry's time; a turn that ends
 * changes no time already told, so they need not refresh it.
 */
export function usePlanViews(items: readonly TimelineItem[]): ReadonlyMap<string, PlanView> {
  const held = useRef<{ ops: PlanOp[]; views: ReadonlyMap<string, PlanView> } | null>(null);
  return useMemo(() => {
    const ops = planOps(items);
    if (!held.current || !samePlanOps(held.current.ops, ops)) held.current = { ops, views: planViews(ops, planSpans(items)) };
    return held.current.views;
  }, [items]);
}

/**
 * The scrolling column. It follows the newest line while the reader is at
 * the bottom and stays put once they scroll up to read; a button brings them
 * back down.
 */
export const ThreadTimeline = memo(function ThreadTimeline({ items, opening, sessionId, showTaskFirst = false, bottomInset, rightInset = 0, folder = "", lead, tone, onQuote, onAskSideChat, onFork, forkDisabled, revertDisabled, canForkWorktree }: {
  items: TimelineItem[]; opening?: boolean; sessionId: string | null; bottomInset: number;
  showTaskFirst?: boolean;
  /** Room kept free on the right for the thread's overview card; the conversation moves over by it. */
  rightInset?: number;
  /** How every turn's status lines read (see `ThreadTurnProps.tone`). */
  tone?: ThreadTurnProps["tone"];
  /** The thread's project folder; changed files list relative to it. */
  folder?: string;
  /** What reads above the conversation — an opened sub-agent's header and task. */
  lead?: ReactNode;
  /** Attach a selected passage from this timeline to its composer. */
  onQuote?: (text: string) => void;
  /** Open the IDE Side Chat tab with a selected passage from this timeline. */
  onAskSideChat?: (text: string) => void;
  /** Fork the conversation at a completed turn into a new thread. */
  onFork?: (turnId: string, options?: { worktree?: boolean }) => Promise<void> | void;
  forkDisabled?: boolean; revertDisabled?: boolean; canForkWorktree?: boolean;
}) {
  const t = useT();
  const scroller = useRef<HTMLDivElement | null>(null);
  const pinned = useRef(true);
  const [away, setAway] = useState(false);
  const plans = usePlanViews(items);
  const timelineItems = useMemo(() => filterThreadTimelineItems(items), [items]);
  const lastUserItemId = useMemo(() => {
    for (let index = timelineItems.length - 1; index >= 0; index -= 1) {
      const entry = timelineItems[index];
      if (entry.type === "user" && entry.origin !== "background") return entry.id;
    }
    return null;
  }, [timelineItems]);
  // Sent, not recorded yet: the agent shows as getting ready right under the message.
  const newest = timelineItems[timelineItems.length - 1];
  const sendingSince = newest?.type === "user" && isUnrecorded(newest)
    && !timelineItems.some((entry) => entry.type === "turn" && entry.status === "running") ? newest.tsMs : null;
  const lastTurnId = useMemo(() => [...timelineItems].reverse().find((e) => e.type === "turn")?.id ?? null, [timelineItems]);
  const { shown, hiddenCount, expandEarlier, revealIndex, deferThreshold, handleScroll, jumpToEnd } = useThreadTimelineWindow({
    items: timelineItems,
    opening,
    showTaskFirst,
    sessionId,
    scroller,
    pinned,
    bottomInset,
    lead,
    onAwayChange: setAway,
    lastUserItemId,
    instant: isUnrecorded(timelineItems[0]),
  });

  const itemsRef = useRef(items);
  itemsRef.current = items;
  const getThreadItems = useCallback(() => itemsRef.current, []);

  // A file or folder the answers name opens beside the conversation, showing its changes when edited.
  const openPath = useCallback(
    (path: string, line?: number, folders?: string[]) =>
      openThreadChatPath(path, folder, line, folders, null, itemsRef.current),
    [folder],
  );
  const resolveThreadDrag = useCallback(
    (path: string, folders?: string[]) =>
      resolveThreadChatDrag(path, folder, folders, null, itemsRef.current),
    [folder],
  );
  const prefetchPath = useCallback(
    (path: string, opening: boolean, folders?: string[]) =>
      prefetchThreadChatPath(path, folder, folders, null, itemsRef.current, opening),
    [folder],
  );

  useSideFileWarmup(scroller, shown.length);
  const scrollNewestLabel = t("ide_threads.scroll_newest");
  const prContext = useThreadPullRequestContext(sessionId, timelineItems);

  return <PictureLayoutContext.Provider value="compact"><ThreadFolder.Provider value={folder}><ThreadItemsGetter.Provider value={getThreadItems}><ChatLinkCwd.Provider value={folder}><ChatPathOpener.Provider value={openPath}><ChatPathPrefetch.Provider value={prefetchPath}><ChatPathDrag.Provider value={resolveThreadDrag}><ChatFileIcon.Provider value={FileTypeIcon}><ChatPullRequestContext.Provider value={prContext}><div className="relative min-h-0 flex-1" data-thread-folder={folder} data-file-cwd={folder || undefined}>
    <div ref={scroller} data-testid="thread-timeline"
      onScroll={handleScroll}
      // Positioned, so every absolute piece inside (a screen-reader-only
      // status line) is clipped here instead of stretching the column below.
      style={rightInset ? { paddingRight: rightInset } : undefined}
      className="selection-text-only relative h-full overflow-y-auto scrollbar-jarvis">
      {/* "Select all" outside a text field selects this conversation (lib/selectAllScope). */}
      <div data-select-all className="mx-auto flex w-full max-w-3xl flex-col gap-5 px-5 pt-6" style={{ paddingBottom: bottomInset + 24 }}>
        {lead}
        <ThreadTimelineShowEarlier hiddenCount={hiddenCount} onExpand={expandEarlier} />
        <ThreadSessionId.Provider value={sessionId}>
          {shown.map((item, index) => (
            <div
              key={item.id}
              data-timeline-item-id={item.id}
              className={index < deferThreshold ? "[content-visibility:auto] [contain-intrinsic-size:auto_140px]" : undefined}
            >
              <ItemView item={item} tone={tone} plans={plans} onFork={onFork} forkDisabled={forkDisabled} revertDisabled={revertDisabled} canForkWorktree={canForkWorktree} isEarlierTurn={item.type === "turn" && lastTurnId !== null && item.id !== lastTurnId} />
            </div>
          ))}
        </ThreadSessionId.Provider>
        {sendingSince !== null && <WorkingLine since={sendingSince} starting />}
      </div>
    </div>
    <ThreadPromptRail items={timelineItems} shown={shown} scroller={scroller} pinned={pinned} revealIndex={revealIndex} />
    <ThreadFind key={sessionId} items={timelineItems} shown={shown} scroller={scroller} pinned={pinned} revealIndex={revealIndex} rightInset={rightInset} />
    <SelectionActionBar containerRef={scroller} onQuote={onQuote} onAskSideChat={onAskSideChat} />
    {away && <button type="button" data-testid="thread-scroll-end" aria-label={scrollNewestLabel} title={scrollNewestLabel}
      onClick={jumpToEnd}
      // Centred under the conversation, which the overview card may have moved over.
      style={{ bottom: bottomInset + 12, left: rightInset ? `calc(50% - ${rightInset / 2}px)` : undefined }}
      className="absolute left-1/2 z-10 flex h-8 w-8 -translate-x-1/2 items-center justify-center rounded-full border border-border-strong bg-card text-muted-foreground shadow-float transition-colors duration-150 hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-strong">
      <ArrowDown aria-hidden className="h-4 w-4" />
    </button>}
  </div></ChatPullRequestContext.Provider></ChatFileIcon.Provider></ChatPathDrag.Provider></ChatPathPrefetch.Provider></ChatPathOpener.Provider></ChatLinkCwd.Provider></ThreadItemsGetter.Provider></ThreadFolder.Provider></PictureLayoutContext.Provider>;
});
