import { useCallback, useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ArrowLeftRight, ArrowUp, AtSign, Hammer, ListChecks, Loader2, ShieldAlert, Square } from "lucide-react";
import { ChatAttachmentStrip } from "@/components/agentchat/ChatAttachmentStrip";
import { userAttachments } from "@/components/agentchat/userAttachment";
import { outboxEntry } from "@/components/agentchat/outbox";
import { ChatMarkdown } from "@/components/agentchat/ChatMarkdown";
import { DEFAULT_HANDOVER_CONTINUE_PROMPT, pendingHandover, type PendingHandover } from "@/components/agentchat/contextHandover";
import { DictationBar, DictationButton } from "@/components/agentchat/DictationButton";
import { PlanDraftMarks, PlanReviewButton } from "@/components/agentchat/planReview/PlanReviewButton";
import { planAnswer, planDraftOf, reviewOf, usePlanDraft, usePlanDrafts } from "@/components/agentchat/planReview/planDraft";
import { runningTurn, waitsInBackground, type PendingApproval, type Timeline, type TurnItem, type UserItem } from "@/components/agentchat/reduce";
import { releaseHeldFiles, useChatAttachments, type HeldFiles } from "@/components/agentchat/useChatAttachments";
import { rememberSentPreviews } from "@/components/agentchat/sentPreviews";
import { useComposerDictation } from "@/components/agentchat/useComposerDictation";
import { useThreadCommands } from "./useThreadCommands";
import { usePromptSuggestion } from "@/components/agentchat/usePromptSuggestion";
import { fill, useT } from "@/i18n";
import { fetchAgentChatQueue, type AgentChatSession, type ApprovalDecision, type ChatAttachment, type PlanDecision, type SendDelivery } from "@/lib/agentChatApi";
import { joinProviderOptions, planReturnMode, type ComposerDraft, type ProviderOption } from "@/store/agentChat";
import { cn } from "@/lib/utils";
import { effortLadder, snapEffort } from "@/lib/effortLadder";
import type { FanOut } from "./AlsoModels";
import { AccessPicker, AgentModelPicker, DevinInstallOffer, EffortPicker, canSubmitToProvider, modelsOf } from "./ThreadPickers";
import { useRecalledMessages } from "./recalledMessages";
import { MagicWordText } from "./MagicWordText";
import { QueuedMessages } from "./QueuedMessages";
import { MAGIC_WORD_RUNNERS, hasMagicWord } from "@/lib/magicWords";
import { isClearCommand } from "@/lib/threadClear";
import { composerPlaceholder } from "./composerPlaceholder";
import { defaultHarness, rememberPick, rememberedSeat, threadAgents, useDraggedThread, useThreadChat } from "./threadModel";
import { asDraft } from "./sentDraft";
import { usePromptRecall } from "./usePromptRecall";
import { mentionSpans, mentionsToLinks, type ThreadMention } from "./threadMentions";
import { draftFileMentions, fileMentionSpans, fileMentionsToLinks, type FileMention } from "./fileMentions";
import { useInlineMentionDrop } from "./useInlineMentionDrop";
import {
  draftPrMentions, prMentionSpans, prMentionsToLinks,
  useDraggedPullRequest, type PullRequestMention,
} from "./prMentions";
import { ComposerQuoteStrip } from "./ComposerQuoteStrip";
import { ComposerBrowserAnnotationsStrip, useComposerBrowserAnnotations } from "./ComposerBrowserAnnotationsStrip";
import { ComposerFileCommentsStrip, useComposerFileComments } from "./ComposerFileCommentsStrip";
import { ComposerDebugAttach, ComposerDebugStrip, useComposerDebugContext } from "./ComposerDebugStrip";
import { formatDebugContextForPrompt, NO_DEBUG_ATTACHMENTS, useDebugContextStore, type DebugAttachment } from "../sidePanel/debug/debugContext";
import { formatQuotedMessage, NO_QUOTES, useComposerQuotesStore, type ComposerQuote } from "./threadQuotes";
import { formatFileCommentsForPrompt, NO_FILE_COMMENTS, useFileCommentsStore, type FileReviewComment } from "../sidePanel/file/fileComments";
import {
  formatBrowserAnnotationsForPrompt,
  NO_BROWSER_ANNOTATIONS,
  rememberFocusedThreadComposer,
  useBrowserAnnotationsStore,
  type BrowserAnnotationBundle,
} from "../sidePanel/browser/browserAnnotations";
import { QuestionPanel, useOpenQuestion } from "./ThreadQuestionPanel";
import { ThreadCloudShortcut } from "./ThreadHandoff";
import { subscribeThreadDraft, threadDrafts as drafts } from "./threadDraftText";

/**
 * Runners that take a message while their turn is open, at work or waiting
 * for background tasks: what is typed then reaches the running turn. A
 * runner, never a provider id: the Claude row is "claude-api" run by "claude-cli".
 */
const STEERABLE_RUNNERS = new Set(["claude-cli", "glm-cli"]);

/** The other threads named in each draft (dragged in from the sidebar), by thread key. */
const draftMentions = new Map<string, ThreadMention[]>();

/**
 * The message sent last, with its files, when it went and where the thread
 * stood then, so Escape can take it back. Module-level: a thread's first
 * message swaps the empty-thread composer for the timeline one.
 */
interface SentMessage {
  text: string;
  quotes: ComposerQuote[];
  browserAnnotations: BrowserAnnotationBundle[];
  fileComments: FileReviewComment[];
  debugContext: DebugAttachment[];
  files: HeldFiles;
  sentMs: number;
  /** The thread it went to; null when the send creates the thread. */
  sessionId: string | null;
  /** The newest event seq the thread had shown before the send. */
  afterSeq: number;
}
let lastSent: SentMessage | null = null;
/** How long after sending Escape still takes a message back once the agent started thinking. */
export const RECALL_WINDOW_MS = 15_000;

/**
 * The composer a dictation's words belong to, by thread key: the one whose
 * mic button was pressed, else the one typed in last. Side-by-side columns
 * each mount a composer, and every one of them hears the same transcript.
 */
let dictationOwner: string | null = null;

/** An Escape pressed in another field, menu or dialog is that control's, never a recall. */
function escapeBelongsElsewhere(target: EventTarget | null, box: HTMLTextAreaElement | null): boolean {
  if (!(target instanceof HTMLElement) || target === box) return false;
  return Boolean(target.closest("input, textarea, select, [contenteditable=true], [contenteditable=''], [role=dialog], [role=menu], [role=listbox]"));
}

function keepSent(next: SentMessage | null): void {
  if (lastSent && lastSent.files !== next?.files) releaseHeldFiles(lastSent.files);
  lastSent = next;
}

/** The event seq a user item was built from (`u-<seq>`), or 0. */
function itemSeq(item: UserItem): number {
  const seq = Number(item.id.slice(2));
  return Number.isFinite(seq) ? seq : 0;
}

/**
 * The user item `sent` became, when Escape may still take it back: the one
 * message that arrived in its thread after the send, with nothing after it
 * but the reply still running and the notices around it. While that reply
 * shows no work the message comes back however long the agent takes to
 * connect; once it reasons or writes, only inside RECALL_WINDOW_MS; once it
 * ran a tool, never — that work may have touched files.
 *
 * Matched by position, never by text: what the backend stores is not always
 * byte for byte what the box held (a dictated transcript can come back with
 * other Unicode forms), and one changed character must not leave the person
 * with nothing but the Stop button.
 */
function recallableItem(timeline: Timeline, sent: SentMessage, sessionId: string | null, now: number): UserItem | null {
  if (!sessionId || (sent.sessionId !== null && sent.sessionId !== sessionId)) return null;
  const fresh = timeline.items.filter((item): item is UserItem => item.type === "user" && itemSeq(item) > sent.afterSeq);
  if (fresh.length !== 1) return null;
  const asked = fresh[0];
  const turn = runningTurn(timeline);
  const after = timeline.items.slice(timeline.items.indexOf(asked) + 1);
  if (after.some((item) => item.type === "user" || (item.type === "turn" && item !== turn))) return null;
  if (!turn) return asked;
  if (turn.blocks.some((block) => block.kind === "tool")) return null;
  const working = turn.blocks.some((block) => block.kind !== "text" || block.text.trim());
  return !working || now - sent.sentMs <= RECALL_WINDOW_MS ? asked : null;
}

const PLAN_PROSE = cn(
  "prose prose-neutral max-w-none text-sm leading-6 text-foreground dark:prose-invert dark:text-foreground [overflow-wrap:anywhere]",
  "prose-p:my-1.5 prose-p:text-foreground prose-li:text-foreground prose-headings:text-foreground-strong prose-strong:text-foreground-strong",
  // A plan is read inside a small card: its headings stay at reading size.
  "prose-headings:mb-1 prose-headings:mt-3 prose-h1:text-base prose-h2:text-sm prose-h3:text-sm",
  "[&>div>:first-child]:mt-0 [&>div>:last-child]:mb-0",
);

/** The oldest approval the agent waits on, shown at the top of the composer. */
function ApprovalPanel({ timeline }: { timeline: Timeline }) {
  const pending = timeline.pendingApprovals[0];
  if (!pending) return null;
  // Keyed by the card: a new card starts with fresh buttons and no old error.
  return <ApprovalCard key={pending.approvalId} pending={pending} count={timeline.pendingApprovals.length} />;
}

function ApprovalCard({ pending, count }: { pending: PendingApproval; count: number }) {
  const t = useT();
  const chat = useThreadChat();
  const [sending, setSending] = useState<ApprovalDecision | null>(null);
  const [error, setError] = useState("");
  const [typed, setTyped] = useState("");
  const input = pending.input && typeof pending.input === "object" ? pending.input as Record<string, unknown> : {};
  // Claude Code's finished plan asks here too, and the plan itself is what gets approved.
  const isPlan = pending.name === "ExitPlanMode";
  const plan = isPlan ? String(input.plan ?? "").trim() : "";
  const detail = isPlan ? "" : String(input.command ?? input.file_path ?? input.path ?? input.url ?? input.detail ?? input.repository ?? "");
  const showAlways = !isPlan && input.allow_always !== false;
  // What the person did to the plan in its review window: their text, their
  // comments, and the note this card's own field writes too.
  const review = usePlanDraft(pending.approvalId);
  const reviewSupported = chat((state) => Boolean(state.catalog?.plan_review));
  // The card stands behind the review window while the person types there:
  // it follows their text when the page has time, never per keystroke.
  const shownPlan = useDeferredValue(review.plan ?? plan);
  const feedback = isPlan ? review.note : typed;
  const setFeedback = (value: string) => {
    if (isPlan) usePlanDrafts.getState().patch(pending.approvalId, { note: value });
    else setTyped(value);
  };
  // The draft goes with the card, once it is answered.
  const answered = useRef(false);
  useEffect(() => () => {
    if (answered.current) usePlanDrafts.getState().clear(pending.approvalId);
  }, [pending.approvalId]);
  // One answer per card: a second click while the first is on its way would
  // land on a card that is already closed.
  const decide = async (decision: ApprovalDecision) => {
    if (sending) return;
    setSending(decision);
    setError("");
    try {
      if (isPlan && (decision === "allow" || decision === "deny")) {
        const answer = planAnswer(pending.approvalId, decision);
        await chat.getState().decide(pending.approvalId, decision, undefined, answer.feedback, undefined, answer.review);
        answered.current = true;
      } else if (decision === "deny" && feedback.trim()) await chat.getState().decide(pending.approvalId, decision, undefined, feedback);
      else await chat.getState().decide(pending.approvalId, decision);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setSending(null);
    }
  };
  const spinner = (decision: ApprovalDecision) => sending === decision && <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />;
  return <div data-testid="thread-approval" aria-busy={sending !== null} className="border-b border-border px-4 py-3">
    <div className="flex items-start gap-2.5">
      {isPlan
        ? <ListChecks aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
        : <ShieldAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-warning" />}
      <div className="min-w-0 flex-1">
        <p className="flex items-baseline gap-2 text-sm font-medium text-foreground-strong">
          <span className="min-w-0 flex-1">{isPlan ? t("ide_threads.plan_ready") : t("ide_threads.approval_needed")}</span>
          {count > 1 && <span data-testid="thread-approval-count" className="shrink-0 text-xs font-normal tabular-nums text-muted-foreground">{fill(t("ide_threads.one_of"), { count })}</span>}
        </p>
        <p className="mt-0.5 text-sm text-muted-foreground">{isPlan ? t("ide_threads.plan_hint") : pending.summary || pending.name}</p>
        {plan && <div data-testid="thread-approval-plan" className={cn("mt-2 max-h-72 overflow-auto rounded-md bg-secondary px-3 py-2 scrollbar-jarvis", PLAN_PROSE)}><ChatMarkdown text={shownPlan} /></div>}
        {detail && <pre className="mt-2 max-h-32 overflow-auto whitespace-pre-wrap rounded-md bg-secondary px-2.5 py-1.5 font-mono text-xs text-foreground scrollbar-jarvis">{detail}</pre>}
        <input type="text" data-testid="thread-approval-feedback" value={feedback} disabled={sending !== null}
          onChange={(e) => setFeedback(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && feedback.trim()) { e.preventDefault(); void decide("deny"); } }}
          aria-label={t("ide_threads.deny_feedback")} placeholder={t("ide_threads.deny_feedback")}
          className="mt-2 w-full rounded-md border border-border bg-transparent px-2.5 py-1.5 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50" />
        {error && <p role="alert" className="mt-2 text-xs text-destructive">{error}</p>}
      </div>
    </div>
    <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
      {plan && <div className="mr-auto flex min-w-0 flex-wrap items-center gap-2.5">
        <PlanReviewButton cardId={pending.approvalId} plan={plan} supported={reviewSupported} error={error}
          pending={sending === "allow" ? "build" : sending === "deny" ? "keep" : null}
          onAnswer={(answer) => void decide(answer === "build" ? "allow" : "deny")} />
        <PlanDraftMarks cardId={pending.approvalId} />
      </div>}
      <button type="button" disabled={sending !== null} onClick={() => void decide("deny")}
        className="flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{spinner("deny")}{isPlan ? t("ide_threads.keep_planning") : t("ide_threads.decline")}</button>
      {showAlways && <button type="button" disabled={sending !== null} onClick={() => void decide("allow_always")}
        title={t("ide_threads.always_allow_title")}
        className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm text-foreground hover:bg-secondary disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{spinner("allow_always")}{t("ide_threads.always_allow")}</button>}
      <button type="button" data-testid="thread-approve" disabled={sending !== null} onClick={() => void decide("allow")}
        className="flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-foreground hover:opacity-90 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{spinner("allow")}{isPlan ? t("ide_threads.build_it") : t("ide_threads.approve")}</button>
    </div>
  </div>;
}

/** What a turn wrote: for a coding agent that plans in its reply, this text is the plan. */
function replyText(turn: TurnItem): string {
  return turn.blocks
    .flatMap((block) => (block.kind === "text" && !block.id.startsWith("steer-") && block.text.trim() ? [block.text] : []))
    .join("\n\n");
}

/** The newest turn, when it is the timeline's last item and its plan card still waits. */
function waitingPlan(timeline: Timeline): TurnItem | null {
  const last = timeline.items[timeline.items.length - 1];
  return last && last.type === "turn" && last.plan && last.plan.decision === null ? last : null;
}

/**
 * Any coding agent's finished plan (dodaios/agent_chat/turn_prompts.py): build
 * it in the runner's build mode, or keep planning and type what to change.
 */
function PlanPanel({ timeline, provider, draft }: { timeline: Timeline; provider: ProviderOption | null; draft: ComposerDraft }) {
  const t = useT();
  const chat = useThreadChat();
  const turn = waitingPlan(timeline);
  const reviewSupported = chat((state) => Boolean(state.catalog?.plan_review));
  const [sending, setSending] = useState<PlanDecision | null>(null);
  const [error, setError] = useState("");
  const cardId = turn ? `plan:${turn.id}` : "";
  // The draft goes with the card, once it is answered.
  const answered = useRef(false);
  useEffect(() => () => {
    if (answered.current && cardId) usePlanDrafts.getState().clear(cardId);
  }, [cardId]);
  if (!turn?.plan) return null;
  const plan = replyText(turn);
  // Build goes to the mode the permission pill shows now; the card's own mode
  // is what it showed when the plan was finished.
  const buildMode = (draft.permissionMode === "plan" ? planReturnMode(draft, provider) : draft.permissionMode) || turn.plan.buildMode;
  const mode = [...(provider?.permission_modes ?? []), ...(provider?.other_modes ?? [])].find((row) => row.id === buildMode);
  const buildHint = mode ? fill(t("ide_threads.build_switches"), { mode: mode.label }) : t("ide_threads.build_starts");
  const decide = async (decision: PlanDecision) => {
    if (sending) return;
    setSending(decision);
    setError("");
    try {
      // Build goes on in the mode the button names, not one the server guesses.
      // The person's edits and comments from the review window go with either answer.
      await chat.getState().resolvePlan(turn.id, decision, decision === "build" ? buildMode : undefined, reviewOf(planDraftOf(cardId), true));
      answered.current = true;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(null);
    }
  };
  return <div data-testid="thread-plan" className="border-b border-border px-4 py-3">
    <div className="flex items-start gap-2.5">
      <ListChecks aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-foreground-strong">{t("ide_threads.plan_ready")}</p>
        <p className="mt-0.5 text-sm text-muted-foreground">
          {buildHint} {t("ide_threads.or_keep_planning")}
        </p>
        {error && <p role="alert" className="mt-1 text-xs text-destructive">{error}</p>}
      </div>
    </div>
    <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
      {plan && <div className="mr-auto flex min-w-0 flex-wrap items-center gap-2.5">
        <PlanReviewButton cardId={cardId} plan={plan} supported={reviewSupported} error={error} pending={sending} buildHint={buildHint}
          onAnswer={(answer) => void decide(answer)} />
        <PlanDraftMarks cardId={cardId} />
      </div>}
      <button type="button" disabled={sending !== null} onClick={() => void decide("keep")}
        className="rounded-lg px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{t("ide_threads.keep_planning")}</button>
      <button type="button" data-testid="thread-plan-build" disabled={sending !== null} onClick={() => void decide("build")}
        className="flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-sm font-medium text-accent-foreground hover:opacity-90 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        <Hammer aria-hidden className="h-3.5 w-3.5" />{t("ide_threads.build_it")}
      </button>
    </div>
  </div>;
}

/**
 * Quiet strip at the top of the composer when the thread switched agent/model
 * or armed a fresh handover: the next message carries the conversation context,
 * or one click on Continue lets the new agent pick up right away. The handover
 * control beside the mic has its own Continue; `onContinue` is passed only when
 * the composer is shown without that control.
 */
function HandoverPanel({
  handover,
  busy,
  onContinue,
}: {
  handover: PendingHandover;
  busy: boolean;
  onContinue?: () => void;
}) {
  const t = useT();
  const title = handover.kind === "provider_switch" && handover.fromLabel !== handover.toLabel
    ? fill(t("ide_threads.handover.banner_switch"), { from: handover.fromLabel, to: handover.toLabel })
    : fill(t("ide_threads.handover.banner_fresh"), { to: handover.toLabel });
  return <div data-testid="thread-handover-ready" className="flex flex-wrap items-center gap-2 border-b border-border bg-secondary/40 px-4 py-2 text-xs">
    <ArrowLeftRight aria-hidden className="h-3.5 w-3.5 shrink-0 text-accent" />
    <div className="min-w-0 flex-1">
      <span className="font-medium text-foreground-strong">{title}</span>
      <span className="ml-1.5 text-muted-foreground">{t("ide_threads.handover.banner_hint")}</span>
    </div>
    {onContinue && <button type="button" data-testid="thread-handover-continue" disabled={busy} onClick={onContinue}
      className="shrink-0 rounded-md bg-accent/15 px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/25 disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      {t("ide_threads.handover.continue_now")}
    </button>}
  </div>;
}

/**
 * The thread's composer: a rounded card with the text box, the files that
 * will go with the message, and one row of picks — agent and model, effort,
 * access — beside the dictation mic and the send button. Files still come in
 * by paste or drop onto the card. An approval or a
 * question the agent is waiting on opens at the top of the card, where the
 * person's eyes already are.
 *
 * `prepareDraft` runs before a NEW thread's first message and says which
 * folder the thread starts in (its project, or a fresh worktree of it);
 * returning null cancels the send.
 */
export function ThreadComposer({
  threadKey,
  prepareDraft,
  onSessionCreated,
  placeholder,
  autoFocusNonce,
  strip,
  tray,
  subagentModel = "",
  handover,
  onScreen = true, fanOut,
}: {
  /** Which thread the box is typing for — the session id, or `draft:<project>`. */
  threadKey: string;
  prepareDraft: () => Promise<string | null>;
  onSessionCreated?: (session: AgentChatSession) => void;
  placeholder?: string;
  autoFocusNonce: number;
  /** The strip that hangs under the card — where the agent works and on which branch. */
  strip?: ReactNode;
  /** The tray that sits on the card's top edge — the thread's sub-agents. */
  tray?: ReactNode;
  /** The model of the sub-agent open on screen, shown in place of the main agent's pick. */
  subagentModel?: string;
  /** False while the IDE section is hidden: its keys belong to whatever is on screen. */
  onScreen?: boolean;
  /** Context Handover control placed beside the dictation mic and send button. */
  handover?: ReactNode;
  fanOut?: FanOut;
}) {
  const chat = useThreadChat();
  const draft = chat((state) => state.draft);
  const timeline = chat((state) => state.timeline);
  const activeSessionId = chat((state) => state.activeSessionId);
  const activeSession = chat((state) => state.activeSession);
  const catalog = chat((state) => state.catalog);
  const connections = chat((state) => state.connections);
  const liveModels = chat((state) => state.liveModels);
  const busy = chat((state) => state.busy);
  const outbox = chat((state) => state.outbox);
  const lastError = chat((state) => state.lastError);
  const [value, setValueState] = useState(() => drafts.get(threadKey) ?? "");
  // Follow-ups waiting for the next turn live on the server (they survive a
  // reload); the timeline carries one waiting notice per message.
  const queue = useMemo(() => timeline.items.flatMap((item) => item.type === "notice" && item.kind === "message_queued"
    ? [{
      id: String(item.data.queue_id ?? item.id),
      text: item.text,
      typed: typeof item.data.typed === "string" ? item.data.typed : undefined,
      attachments: userAttachments(item.data.attachments),
    }] : []), [timeline.items]);
  // A follow-up stands in the tray from the keystroke on, not from the server's answer.
  const rows = useMemo(() => {
    const onTheirWay = (outbox ?? []).filter((entry) => entry.waits && entry.sessionId === activeSessionId);
    return onTheirWay.length
      ? [...queue, ...onTheirWay.map(({ id, item }) => ({ id, text: item.text, typed: item.text, attachments: item.attachments, sending: true }))]
      : queue;
  }, [queue, outbox, activeSessionId]);
  // After Stop the queue waits: the person halted the agent, it must not start the next job.
  const [paused, setPaused] = useState(false);
  const [problem, setProblem] = useState("");
  const [starting, setStarting] = useState(false);
  const [mentions, setMentionsState] = useState<ThreadMention[]>(() => draftMentions.get(threadKey) ?? []);
  const [fileMentions, setFileMentionsState] = useState<FileMention[]>(() => draftFileMentions.get(threadKey) ?? []);
  const [prMentions, setPrMentionsState] = useState<PullRequestMention[]>(() => draftPrMentions.get(threadKey) ?? []);
  const quotes = useComposerQuotesStore((state) => state.byTarget[threadKey] ?? NO_QUOTES);
  const quoteFocusNonce = useComposerQuotesStore((state) => state.focusNonce[threadKey] ?? 0);
  const lastQuoteFocus = useRef(quoteFocusNonce);
  const draggingThread = useDraggedThread();
  const draggingPr = useDraggedPullRequest();
  const carrying = draggingThread !== null || draggingPr !== null;
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const magicRef = useRef<HTMLDivElement | null>(null);
  const frameRef = useRef<HTMLDivElement | null>(null);
  const cardRef = useRef<HTMLDivElement | null>(null);
  const t = useT();

  useEffect(() => {
    const refresh = () => void chat.getState().loadCatalog();
    window.addEventListener("jarvis:devin-account-changed", refresh);
    return () => window.removeEventListener("jarvis:devin-account-changed", refresh);
  }, [chat]);

  const providers = useMemo(
    () => threadAgents(catalog ? joinProviderOptions(catalog.providers, connections) : []),
    [catalog, connections],
  );
  const provider = providers.find((option) => option.id === draft.provider) ?? null;
  const live = runningTurn(timeline);
  const running = live !== null || Boolean(activeSession?.running);
  const started = timeline.items.length > 0;
  // Claude Code and GLM take a waiting message into the running turn on Send
  // now; every other agent has that turn stopped for it.
  const steers = STEERABLE_RUNNERS.has(provider?.runner ?? "");
  // The agent answered and only waits for its background tasks (shells,
  // monitors, sub-agents): it has nothing to do, so the box is open the way
  // it is between turns. A message goes straight to the agent, never into
  // the queue; an empty box still shows Stop so the turn can always end.
  const free = running && steers && live !== null && waitsInBackground(live);
  const working = running && !free;
  // A thread moves to another coding agent between turns, and the new one is handed
  // its history. A running turn is refused by the app, and a team keeps each
  // member on the agent it planned with.
  const teamMember = chat((state) => Boolean(
    state.sessions.find((row) => row.session_id === state.activeSessionId)?.team_id ?? state.activeSession?.team_id));
  const agentLocked = Boolean(activeSessionId) && (running || teamMember);

  // Keep explicit harness picks even while offline. Never replace a local model on reload.
  useEffect(() => {
    if (chat.getState().activeSessionId || providers.length === 0) return; // The store: a side column opens its thread after this render.
    if (provider?.model_source_id === draft.provider) {
      const next = defaultHarness(providers, draft.provider);
      if (next?.connected) void chat.getState().setDraft({ provider: next.id, model: draft.model });
      return;
    }
    if (provider?.connected || provider?.harness) return;
    const seat = rememberedSeat();
    const remembered = seat && providers.find((option) => option.id === seat.provider && option.connected);
    if (remembered && seat) { void chat.getState().setDraft(seat); return; }
    const first = providers.find((option) => option.connected && !option.harness);
    if (first && first.id !== draft.provider) void chat.getState().setDraft({ provider: first.id });
  }, [chat, activeSessionId, providers, provider, draft.provider, draft.model]);

  // A model change can leave the picked effort off that model's ladder (Opus
  // 4.6 has no xhigh, Gemini 3.1 Pro no medium); fold it the way the backend
  // does, so the label always names the level the agent runs on. With a
  // thread open, only once the draft mirrors that thread — never onto a
  // session whose snapshot has not arrived yet.
  useEffect(() => {
    if (!provider) return;
    if (activeSessionId && (activeSession?.session_id !== activeSessionId
      || activeSession.model !== draft.model || activeSession.effort !== draft.effort)) return;
    const ladder = effortLadder(provider, modelsOf(provider, liveModels), draft.model);
    if (!ladder.some(Boolean)) return;
    const next = snapEffort(draft.effort, ladder, provider.default_effort);
    if (next !== draft.effort) void chat.getState().setDraft({ effort: next });
  }, [chat, provider, liveModels, draft.model, draft.effort, activeSessionId, activeSession]);

  // The thread the box types for now; a send that is still on its way compares against it.
  const keyRef = useRef(threadKey);
  keyRef.current = threadKey;

  const setValue = useCallback((next: string) => {
    setValueState(next);
    drafts.set(threadKey, next);
  }, [threadKey]);

  const setMentions = useCallback((next: ThreadMention[]) => {
    setMentionsState(next);
    if (next.length) draftMentions.set(threadKey, next);
    else draftMentions.delete(threadKey);
  }, [threadKey]);
  const setFileMentions = useCallback((next: FileMention[]) => {
    setFileMentionsState(next);
    if (next.length) draftFileMentions.set(threadKey, next);
    else draftFileMentions.delete(threadKey);
  }, [threadKey]);

  const setPrMentions = useCallback((next: PullRequestMention[]) => {
    setPrMentionsState(next);
    if (next.length) draftPrMentions.set(threadKey, next);
    else draftPrMentions.delete(threadKey);
  }, [threadKey]);

  // The dictated words append to whatever the box holds when they land — in
  // the one composer that owns the dictation, never in a hidden one.
  const setDictated = useCallback((next: string | ((current: string) => string)) => {
    if (!onScreen || (dictationOwner !== null && dictationOwner !== threadKey)) return;
    setValue(typeof next === "function" ? next(drafts.get(threadKey) ?? "") : next);
  }, [setValue, threadKey, onScreen]);
  const dictation = useComposerDictation(setDictated, () => void submit(), { ref: textareaRef, value, mirror: magicRef });

  // Another thread: its own half-written text, its own queue.
  useEffect(() => {
    setValueState(drafts.get(threadKey) ?? "");
    setMentionsState(draftMentions.get(threadKey) ?? []);
    setFileMentionsState(draftFileMentions.get(threadKey) ?? []);
    setPrMentionsState(draftPrMentions.get(threadKey) ?? []);
    setPaused(false);
    setProblem("");
    return subscribeThreadDraft((key, text) => { if (key === threadKey) setValueState(text); });
  }, [threadKey]);

  // The server owns the pause: a reloaded page shows a queue Stop paused as paused.
  const waiting = queue.length;
  useEffect(() => {
    if (!activeSessionId || waiting === 0) { setPaused(false); return; }
    let live = true;
    void fetchAgentChatQueue(activeSessionId).then((state) => { if (live) setPaused(state.paused); }, () => undefined);
    return () => { live = false; };
  }, [activeSessionId, waiting]);

  useEffect(() => {
    if (autoFocusNonce > 0) textareaRef.current?.focus();
  }, [autoFocusNonce]);

  useEffect(() => {
    lastQuoteFocus.current = useComposerQuotesStore.getState().focusNonce[threadKey] ?? 0;
    if (onScreen) rememberFocusedThreadComposer(threadKey);
  }, [threadKey, onScreen]);

  useEffect(() => {
    if (quoteFocusNonce === lastQuoteFocus.current) return;
    lastQuoteFocus.current = quoteFocusNonce;
    dictationOwner = threadKey;
    textareaRef.current?.focus();
  }, [quoteFocusNonce, threadKey]);

  // Grow with the text, up to a third of the window.
  useEffect(() => {
    const box = textareaRef.current;
    if (!box || globalThis.CSS?.supports?.("field-sizing", "content")) return;
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight, Math.max(160, window.innerHeight / 3))}px`;
  }, [value]);

  const files = useChatAttachments(
    { sessionId: activeSessionId, cwd: draft.cwd, provider: draft.provider, surface: "agent" },
    (message) => setProblem(message),
    { owner: chat, key: threadKey },
  );

  const {
    bundles: browserAnnotations,
    screenshotPreviews,
    visibleAttachments,
    visibleAnalyzing,
  } = useComposerBrowserAnnotations(threadKey, files, () => {
    dictationOwner = threadKey;
    textareaRef.current?.focus();
  });
  const fileComments = useComposerFileComments(threadKey, () => { dictationOwner = threadKey; textareaRef.current?.focus(); });
  const debugContext = useComposerDebugContext(threadKey, () => { dictationOwner = threadKey; textareaRef.current?.focus(); });
  const { typeahead, triggers, intercept, menu } = useThreadCommands(
    textareaRef, cardRef, value, setValue, draft, providers, threadKey, activeSessionId,
  );
  // "ultrathink" / "ultracode" change how Claude Code runs the turn: the
  // words show in its rainbow. A slash command the agent knows (and a known
  // $skill or a picked @file) shows in the command blue. Both are drawn by a
  // backdrop under a see-through text.
  const magicRunner = MAGIC_WORD_RUNNERS.has(provider?.runner ?? "");
  const commands = useMemo(() => typeahead.tokenSpans(value), [typeahead.tokenSpans, value]);
  const named = useMemo(() => mentionSpans(value, mentions), [value, mentions]);
  const namedFiles = useMemo(() => fileMentionSpans(value, fileMentions), [value, fileMentions]);
  const namedPrs = useMemo(() => prMentionSpans(value, prMentions), [value, prMentions]);
  const allNamed = useMemo(() => [...named, ...namedFiles, ...namedPrs], [named, namedFiles, namedPrs]);
  const agentOf = useMemo(() => {
    const map = new Map<string, { agent: string; label: string }>();
    for (const row of catalog?.providers ?? []) if (row.agent) map.set(row.id, { agent: row.agent, label: row.label });
    return (id: string) => map.get(id);
  }, [catalog]);
  const { dropCaret, mentionDrag, carriesInline: carriesThread, handlers: mentionDragHandlers } = useInlineMentionDrop({
    threadKey,
    keyRef,
    cwd: draft.cwd,
    value,
    setValue,
    mentions,
    setMentions,
    fileMentions,
    setFileMentions,
    setFileMentionsState,
    prMentions,
    setPrMentions,
    allNamed,
    textareaRef,
    magicRef,
    frameRef,
    onFocusDraft: () => { dictationOwner = threadKey; },
  });
  const liveInterim = dictation.dictating ? dictation.liveInterim : "";
  const interimAtEnd = liveInterim.length > 0 && value.endsWith(liveInterim);
  const ink = (magicRunner && hasMagicWord(value)) || commands.length > 0 || allNamed.length > 0 || interimAtEnd;
  // While a thread or chat file is dragged over the box, the backdrop also draws its text:
  // a drop point is measured against it.
  const mirrored = ink || mentionDrag;
  // The backdrop scrolls with the textarea, also when it first appears on a scrolled box.
  useLayoutEffect(() => {
    if (magicRef.current && textareaRef.current) magicRef.current.scrollTop = textareaRef.current.scrollTop;
  }, [mirrored, value]);

  /** Sends `text`; false when it did not reach the agent. `sent` learns the thread a first message creates. */
  const dispatch = useCallback(async (text: string, attachments: ChatAttachment[], sent?: SentMessage, delivery?: SendDelivery) => {
    const store = chat.getState();
    // A second message while the first one still creates the thread rides on
    // that creation (the store's send lane), never on a second worktree.
    if (!store.activeSessionId && !store.busy) {
      setStarting(true);
      // A fresh worktree takes seconds: the message is drawn before it is made.
      const drawn = outboxEntry(null, text, attachments, Date.now());
      chat.setState((state) => ({ outbox: [...(state.outbox ?? []), drawn] }));
      try {
        const cwd = await prepareDraft();
        if (cwd === null) return false;
        // The person opened another thread while the worktree was being made:
        // the folder and the message are this draft's, never that thread's.
        if (chat.getState().activeSessionId !== null) return false;
        if (cwd !== chat.getState().draft.cwd) await chat.getState().setDraft({ cwd });
      } catch (error) {
        setProblem(error instanceof Error ? error.message : String(error));
        return false;
      } finally {
        setStarting(false);
        // The send below draws its own copy in the same tick.
        chat.setState((state) => ({ outbox: (state.outbox ?? []).filter((entry) => entry.id !== drawn.id) }));
      }
    }
    const outcome = await chat.getState().send(text, attachments, [], (session) => {
      if (sent && sent.sessionId === null) sent.sessionId = session.session_id;
      onSessionCreated?.(session);
    }, delivery);
    return outcome !== "failed";
  }, [chat, prepareDraft, onSessionCreated]);

  /** A message that did not go comes back into its thread's box, ahead of anything typed since. */
  const giveBack = useCallback((
    key: string,
    sentText: string,
    sentQuotes: readonly ComposerQuote[] = [],
    sentAnnotations: readonly BrowserAnnotationBundle[] = [],
    sentFileComments: readonly FileReviewComment[] = [],
    sentDebugContext: readonly DebugAttachment[] = [],
  ) => {
    if (sentQuotes.length > 0) useComposerQuotesStore.getState().restoreQuotes(key, sentQuotes);
    if (sentAnnotations.length > 0) useBrowserAnnotationsStore.getState().restoreBundles(key, sentAnnotations);
    if (sentFileComments.length > 0) useFileCommentsStore.getState().restoreComments(key, sentFileComments);
    useDebugContextStore.getState().restore(key, sentDebugContext);
    if (!sentText) return;
    const back = asDraft(sentText);
    const current = drafts.get(key) ?? "";
    const restored = current.trim() ? `${back.text}\n${current}` : back.text;
    drafts.set(key, restored);
    const held = draftMentions.get(key) ?? [];
    const merged = [...held, ...back.mentions.filter((row) => !held.some((old) => old.label === row.label))];
    if (merged.length) draftMentions.set(key, merged);
    const heldFiles = draftFileMentions.get(key) ?? [];
    const mergedFiles = [...heldFiles, ...back.files.filter((row) => !heldFiles.some((old) => old.label === row.label))];
    if (mergedFiles.length) draftFileMentions.set(key, mergedFiles);
    const heldPrs = draftPrMentions.get(key) ?? [];
    const mergedPrs = [...heldPrs, ...back.prs.filter((row) => !heldPrs.some((old) => old.label === row.label))];
    if (mergedPrs.length) draftPrMentions.set(key, mergedPrs);
    if (key === keyRef.current) {
      setValueState(restored);
      setMentionsState(merged);
      setFileMentionsState(mergedFiles);
      setPrMentionsState(mergedPrs);
    }
  }, []);

  /** An edit of a waiting message that could not land comes back into this box. */
  const giveBackHere = useCallback((text: string) => giveBack(threadKey, text), [giveBack, threadKey]);

  const submit = async () => {
    // Send during a dictation ends it first; the message goes once the words land.
    if (dictation.awaitingText) {
      dictation.stopAndSend();
      return;
    }
    // The draft store is written with every change, the rendered `value` only
    // after the next render: a send right after dictated words landed must
    // not go out without them.
    // Every thread named in it goes as a thread link: the bubble shows it as
    // that thread's link, and the agent is told which thread it is.
    if (intercept(drafts.get(threadKey) ?? value)) return;
    const typedText = prMentionsToLinks(
      fileMentionsToLinks(
        mentionsToLinks((drafts.get(threadKey) ?? value).trim(), draftMentions.get(threadKey) ?? []),
        draftFileMentions.get(threadKey) ?? [],
      ),
      draftPrMentions.get(threadKey) ?? [],
    );
    const pendingQuotes = useComposerQuotesStore.getState().byTarget[threadKey] ?? NO_QUOTES;
    const pendingAnnotations = useBrowserAnnotationsStore.getState().byTarget[threadKey] ?? NO_BROWSER_ANNOTATIONS;
    const pendingFileComments = useFileCommentsStore.getState().byTarget[threadKey] ?? NO_FILE_COMMENTS;
    const pendingDebug = useDebugContextStore.getState().byTarget[threadKey] ?? NO_DEBUG_ATTACHMENTS;
    if (!typedText && pendingQuotes.length === 0 && pendingAnnotations.length === 0 && pendingFileComments.length === 0 && pendingDebug.length === 0 && files.attachments.length === 0) return;
    if (files.analyzing > 0 || starting) return;
    // "/clear" starts the thread's conversation over (the store and the
    // backend do it); a thread that does not exist yet has nothing to clear.
    const clears = files.attachments.length === 0 && pendingQuotes.length === 0 && pendingAnnotations.length === 0 && pendingFileComments.length === 0 && pendingDebug.length === 0 && isClearCommand(typedText);
    if (clears && !activeSessionId && !busy) {
      setValue("");
      setProblem("");
      return;
    }
    if (!clears && !canSubmitToProvider(provider)) {
      setProblem(t("ide_threads.choose_connected_agent"));
      return;
    }
    if (!clears && draft.provider === "devin" && !draft.cwd.trim()) {
      setProblem(t("devin.choose_folder"));
      return;
    }
    const key = threadKey;
    const held = files.take();
    rememberSentPreviews(held.attachments, held.previews);
    const takenQuotes = useComposerQuotesStore.getState().takeQuotes(key);
    const takenAnnotations = useBrowserAnnotationsStore.getState().takeBundles(key);
    const takenFileComments = useFileCommentsStore.getState().takeComments(key);
    const takenDebug = useDebugContextStore.getState().take(key);
    const text = formatDebugContextForPrompt(takenDebug, formatBrowserAnnotationsForPrompt(takenAnnotations, formatFileCommentsForPrompt(takenFileComments, formatQuotedMessage(takenQuotes, typedText))));
    const attachments = held.attachments;
    setValue("");
    setMentions([]);
    setFileMentions([]);
    setPrMentions([]);
    setProblem("");
    if (running || busy) {
      // A message typed while the agent works waits for its answer and runs as
      // the next turn; its row above the box sends it at once on request.
      // While it only waits on background tasks, the message reaches it now.
      releaseHeldFiles(held);
      const sent = await dispatch(text, attachments, undefined, free ? undefined : steers ? "after" : undefined);
      if (!sent) giveBack(key, typedText, takenQuotes, takenAnnotations, takenFileComments, takenDebug);
      return;
    }
    if (clears) {
      // No message is written for it, so there is none to take back with Escape.
      if (!(await dispatch(text, attachments))) giveBack(key, typedText, takenQuotes, takenAnnotations, takenFileComments, takenDebug);
      return;
    }
    const before = chat.getState();
    const message: SentMessage = { text: typedText, quotes: takenQuotes, browserAnnotations: takenAnnotations, fileComments: takenFileComments, debugContext: takenDebug, files: held, sentMs: Date.now(), sessionId: before.activeSessionId, afterSeq: before.timeline.lastSeq };
    keepSent(message);
    const others = fanOut?.take();
    const sent = await dispatch(text, attachments, message);
    if (others?.(sent, message.sessionId, text, attachments)) keepSent(null); // Escape cannot take it back from several agents.
    if (!sent) {
      // It never reached the agent: the words, quotes, annotations, and files come back, in
      // a new thread's draft and in an open thread alike.
      if (lastSent === message) lastSent = null;
      giveBack(key, typedText, takenQuotes, takenAnnotations, takenFileComments, takenDebug);
      if (key === keyRef.current) files.restore(held);
      else releaseHeldFiles(held);
    }
  };

  // Escape soon after sending stops the turn, takes the message out of the
  // thread and puts it, files included, back into the box to edit and send again.
  const recall = useRef<() => boolean>(() => false);
  const typeaheadOpen = useRef(false);
  typeaheadOpen.current = typeahead.open;
  recall.current = () => {
    const asked = lastSent && recallableItem(timeline, lastSent, activeSessionId, Date.now());
    if (!lastSent || !asked) return false;
    const { text, quotes: recalledQuotes, browserAnnotations: recalledAnnotations, fileComments: recalledFileComments, debugContext: recalledDebug, files: held } = lastSent;
    lastSent = null;
    setPaused(true);
    if (activeSessionId) useRecalledMessages.getState().hide(activeSessionId, asked.id);
    void chat.getState().cancel("thread-recall");
    giveBack(threadKey, text, recalledQuotes, recalledAnnotations, recalledFileComments, recalledDebug);
    files.restore(held);
    textareaRef.current?.focus();
    return true;
  };
  useEffect(() => {
    if (!onScreen) return;
    // Capture phase: a handler further down (the IDE's own key layers) must
    // not swallow the Escape first. It only takes the key in the seconds
    // after a send, when the message is still recallable.
    const onEscape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || event.isComposing) return;
      // A rename field, a picker or the open `/` and `@` list take their own Escape.
      if (escapeBelongsElsewhere(event.target, textareaRef.current) || typeaheadOpen.current) return;
      if (!recall.current()) return;
      event.preventDefault();
      event.stopPropagation();
    };
    window.addEventListener("keydown", onEscape, true);
    return () => window.removeEventListener("keydown", onEscape, true);
  }, [onScreen]);

  const hasOpenQuestion = useOpenQuestion(timeline) !== null;
  // The agent's guess at the next message, while the empty box waits for one.
  const awaitsMessage = !running && !busy && !starting && !carrying && !hasOpenQuestion
    && !dictation.dictating && !dictation.finishing && timeline.pendingApprovals.length === 0;
  const { suggestion, onSuggestionKey } = usePromptSuggestion(awaitsMessage ? timeline.promptSuggestion : undefined);
  const offered = value === "" ? suggestion : undefined;

  const onRecallKey = usePromptRecall(timeline.items, value, (prompt) => {
    const back = asDraft(prompt);
    setValue(back.text);
    setMentions(back.mentions);
    setFileMentions(back.files);
    setPrMentions(back.prs);
    return back.text;
  });

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (typeahead.onKeyDown(event)) return;
    if (onRecallKey(event)) return;
    if (offered && onSuggestionKey(event, setValue)) return;
    if (event.key === "Escape" && dictation.dictating) {
      event.preventDefault();
      dictation.cancel();
      return;
    }
    // Backspace right after a named thread takes the whole name, as one piece.
    const box = event.currentTarget;
    if (event.key === "Backspace" && box.selectionStart === box.selectionEnd) {
      const span = allNamed.find((row) => row.end === box.selectionStart);
      if (span) {
        event.preventDefault();
        setValue(value.slice(0, span.start) + value.slice(span.end));
        requestAnimationFrame(() => box.setSelectionRange(span.start, span.start));
        return;
      }
    }
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    }
  };

  // A pick the person made is the seat every new thread starts on.
  const pick = async (patch: Partial<Pick<ComposerDraft, "provider" | "model" | "effort" | "speed" | "permissionMode">>) => {
    const store = chat.getState();
    await store.setDraft(patch);
    rememberPick(chat.getState(), patch);
  };

  const canSend = (value.trim().length > 0 || quotes.length > 0 || browserAnnotations.length > 0 || fileComments.length > 0 || debugContext.length > 0 || files.attachments.length > 0 || dictation.awaitingText) && files.analyzing === 0 && !starting;
  const error = problem || lastError || "";
  const armedHandover = useMemo(
    () => (activeSession && !working && !starting ? pendingHandover(activeSession, timeline, providers, liveModels) : null),
    [activeSession, working, starting, timeline, providers, liveModels],
  );
  const continueHandover = () => {
    if (working || busy || starting) return;
    if (!provider || !provider.connected) {
      setProblem(t("ide_threads.choose_connected_agent"));
      return;
    }
    setProblem("");
    void dispatch(DEFAULT_HANDOVER_CONTINUE_PROMPT, []);
  };

  return <div className="selection-text-only mx-auto w-full max-w-[760px]">
    {error && <p role="alert" className="mb-2 px-4 text-xs text-destructive">{error}</p>}
    {!hasOpenQuestion && tray}
    <QueuedMessages sessionId={activeSessionId} entries={rows} paused={paused} running={running} steers={steers}
      onPausedChange={setPaused} onProblem={setProblem} onGiveBack={giveBackHere} />
    <QuestionPanel key={`q:${threadKey}`} timeline={timeline} />
    <div className="relative rounded-[20px]">
      <div ref={cardRef} data-thread-mention-drop=""
        onDragEnter={(event) => (carriesThread(event) ? mentionDragHandlers.onDragEnter(event) : files.dragHandlers.onDragEnter(event))}
        onDragOver={(event) => (carriesThread(event) ? mentionDragHandlers.onDragOver(event) : files.dragHandlers.onDragOver(event))}
        onDragLeave={(event) => { mentionDragHandlers.onDragLeave(event); files.dragHandlers.onDragLeave(event); }}
        onDrop={(event) => (carriesThread(event) ? mentionDragHandlers.onDrop(event) : files.dragHandlers.onDrop(event))}
        className={cn(
          "selection-text-only relative z-10 overflow-hidden rounded-[20px] border border-border-strong/75 bg-card shadow-[0_12px_32px_-12px_rgb(var(--scrim-rgb)/0.55)] transition-[border-color,box-shadow,background-color] focus-within:border-border-strong",
          files.dragging && "border-accent ring-2 ring-accent/40",
          // While a thread is dragged anywhere, the card shows it takes it; over the card, more so.
          carrying && "border-accent ring-2 ring-accent/25",
          carrying && mentionDrag && "bg-accent/[0.05] ring-accent/50",
        )}>
      <ApprovalPanel timeline={timeline} />
      {!running && <PlanPanel key={`p:${threadKey}`} timeline={timeline} provider={provider} draft={draft} />}
      {armedHandover && <HandoverPanel handover={armedHandover} busy={busy || starting} onContinue={handover ? undefined : continueHandover} />}
      {browserAnnotations.length > 0 && <ComposerBrowserAnnotationsStrip
        bundles={browserAnnotations}
        screenshotPreviews={screenshotPreviews}
        onRemoveBundle={(bundleId) => useBrowserAnnotationsStore.getState().removeBundle(threadKey, bundleId)}
        onRemoveAnnotation={(bundleId, annotationId) => useBrowserAnnotationsStore.getState().removeAnnotation(threadKey, bundleId, annotationId)}
        className="px-3 pt-3 sm:px-4" />}
      {fileComments.length > 0 && <ComposerFileCommentsStrip comments={fileComments} onRemove={(id) => useFileCommentsStore.getState().removeComment(threadKey, id)} onClearAll={() => useFileCommentsStore.getState().clearTarget(threadKey)} className="px-3 pt-3 sm:px-4" />}
      <ComposerDebugStrip threadKey={threadKey} items={debugContext} className="px-3 pt-3 sm:px-4" />
      {quotes.length > 0 && <ComposerQuoteStrip quotes={quotes} onRemove={(id) => useComposerQuotesStore.getState().removeQuote(threadKey, id)} className="px-3 pt-3 sm:px-4" />}
      {(visibleAttachments.length > 0 || files.pending.length > 0 || visibleAnalyzing > 0) && <div className="px-3 pt-3 sm:px-4">
        <ChatAttachmentStrip attachments={visibleAttachments} pending={files.pending} analyzing={visibleAnalyzing}
          onRemove={files.remove} onRemovePending={files.removePending} previews={files.previews} look="thumbnail" />
      </div>}
      <div ref={frameRef} className="relative">
      {carrying && <div aria-hidden data-testid="thread-mention-hint"
        className={cn("pointer-events-none absolute right-3 top-2 z-20 flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs shadow-sm transition-colors",
          mentionDrag ? "border-accent bg-accent text-accent-foreground" : "border-accent/40 bg-card text-accent")}>
        <AtSign className="h-3.5 w-3.5" />{t("ide_threads.drop_mention")}
      </div>}
      {mirrored && <div ref={magicRef} aria-hidden data-testid="thread-composer-magic"
        className={cn("pointer-events-none absolute inset-0 overflow-y-auto whitespace-pre-wrap break-words px-5 pb-2.5 pt-4 text-[15px] leading-6 text-foreground",
          !ink && "text-transparent")}>
        {interimAtEnd ? (
          <>
            <MagicWordText text={value.slice(0, value.length - liveInterim.length)} magic={magicRunner} commands={commands} mentions={named} fileMentions={namedFiles} prMentions={namedPrs} agentOf={agentOf} />
            <span className="text-muted-foreground" data-testid="dictation-interim">{liveInterim}</span>
          </>
        ) : (
          <MagicWordText text={value} magic={magicRunner} commands={commands} mentions={named} fileMentions={namedFiles} prMentions={namedPrs} agentOf={agentOf} />
        )}{"​"}
      </div>}
      {dropCaret && <span aria-hidden data-testid="thread-mention-caret"
        className="pointer-events-none absolute z-10 w-0.5 rounded-full bg-accent"
        style={{ left: dropCaret.left - 1, top: dropCaret.top, height: dropCaret.height }} />}
      {/* Over the box: a placeholder cannot carry the key hint. The hint is also a button, for a screen without keys. */}
      {offered && <div data-testid="thread-suggestion" className="pointer-events-none absolute inset-x-0 top-0 z-10 whitespace-pre-wrap break-words px-5 pt-4 text-[15px] leading-6 text-faint-foreground">
        <span aria-hidden>{offered}</span>
        <button type="button" tabIndex={-1} aria-label={t("ide_threads.use_suggestion")} onMouseDown={(event) => event.preventDefault()}
          onClick={() => { setValue(offered); textareaRef.current?.focus(); }}
          className="pointer-events-auto ms-2 inline-flex h-5 items-center rounded border border-border-strong px-1.5 align-[1px] text-[11px] font-medium leading-none text-muted-foreground hover:text-foreground">
          {t("agent_chat.suggestion_hint")}
        </button>
      </div>}
      <textarea ref={textareaRef} value={value} rows={2} data-testid="thread-composer-input"
        aria-label={t("ide_threads.message_agent")}
        placeholder={carrying ? "" : offered ? `${offered} (${t("agent_chat.suggestion_hint")})` : working ? t("ide_threads.queue_placeholder") : placeholder ?? composerPlaceholder(triggers, t)}
        onChange={(event) => { setValue(event.target.value); typeahead.refresh(); }}
        onKeyDown={onKeyDown}
        onFocus={() => { dictationOwner = threadKey; rememberFocusedThreadComposer(threadKey); }}
        onKeyUp={() => typeahead.refresh()}
        onClick={() => typeahead.refresh()}
        onBlur={() => typeahead.blur()}
        onPaste={files.onPaste}
        onScroll={(event) => { if (magicRef.current) magicRef.current.scrollTop = event.currentTarget.scrollTop; }}
        className={cn("block [field-sizing:content] max-h-[min(42vh,max(160px,33.333vh))] min-h-[104px] w-full resize-none bg-transparent px-5 pb-2.5 pt-4 text-[15px] leading-6 text-foreground outline-none placeholder:text-faint-foreground",
          offered && "placeholder:text-transparent",
          ink && "relative text-transparent caret-foreground")} />
      </div>
      <div className="flex min-w-0 items-center justify-between gap-2 px-4 pb-3.5 pt-1 [container-type:inline-size]">
        {dictation.dictating || dictation.finishing ? (
          <>
            <DictationBar dictating={dictation.dictating} transcribing={dictation.finishing} sendQueued={dictation.sendQueued}
              onStop={dictation.stop} onCancel={dictation.cancel} stopLabel={t("chats_view.dictation_stop")} />
            <div className="flex shrink-0 items-center gap-1.5">
              <button type="button" aria-label={working ? t("ide_threads.queue_message") : t("ide_threads.send_message")} title={working ? t("ide_threads.queue_title") : t("agent_chat.send")}
              data-testid="thread-send" disabled={!canSend} onClick={() => void submit()}
              className="flex h-8 w-8 items-center justify-center rounded-full bg-accent text-accent-foreground shadow-[0_1px_2px_rgb(var(--accent-rgb)/0.3)] transition-[opacity,transform] duration-150 hover:scale-105 hover:opacity-95 disabled:opacity-40 disabled:hover:scale-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {starting || busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
            </button>
            </div>
          </>
        ) : (
          <>
            {/* The pickers keep their width: a narrow column (side by side) scrolls the row instead of stacking them. */}
            <div className="-ms-1 flex min-w-0 flex-1 items-center gap-1 overflow-x-auto [scrollbar-width:none] [&>*]:shrink-0">
            <AgentModelPicker providers={providers} liveModels={liveModels} draft={draft}
              lockedProvider={agentLocked ? draft.provider : null}
              lockedHint={teamMember ? (running ? t("ide_threads.hint_turn_running") : undefined) : t("ide_threads.hint_after_turn")}
              handoverFrom={started && activeSessionId && !working && !teamMember ? draft.provider : null}
              subagentModel={subagentModel}
              onOpen={() => chat.getState().refreshCatalog()}
              onPick={(nextProvider, model) => {
                if (started && activeSessionId && !working && nextProvider !== draft.provider) {
                  void chat.getState().switchRunner(nextProvider, model).then(() => rememberPick(chat.getState(), {}));
                } else {
                  void pick(nextProvider !== draft.provider ? { provider: nextProvider, model } : { model });
                }
              }} />
            {fanOut?.add}
            <DevinInstallOffer providers={providers} onInstalled={() => void chat.getState().loadCatalog()} />
            <EffortPicker provider={provider} draft={draft} liveModels={liveModels} separated
              onPick={(effort) => void pick({ effort })} onPickSpeed={(speed) => void pick({ speed })} />
            <AccessPicker provider={provider} draft={draft} separated
              onPick={(permissionMode) => void (draft.permissionMode === "plan"
                ? chat.getState().setDraft({ buildMode: permissionMode })
                : pick({ permissionMode }))}
              onPlan={(on) => void chat.getState().setPlan(on)} />
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <ThreadCloudShortcut />
              {handover}
              <ComposerDebugAttach threadKey={threadKey} />
              <DictationButton dictating={dictation.dictating} transcribing={dictation.finishing} sendQueued={dictation.sendQueued}
                onToggle={() => { dictationOwner = threadKey; dictation.toggle(); }} onCancel={dictation.cancel} disabled={dictation.micHeld}
                startLabel={t("chats_view.dictation_start")} stopLabel={t("chats_view.dictation_stop")} shape="round" />
              {running && !canSend
                ? <button type="button" aria-label={t("ide_threads.stop_agent")} title={t("ide_threads.stop")} data-testid="thread-stop"
                  onClick={() => { setPaused(true); void chat.getState().cancel("thread-stop-button"); }}
                  className="flex h-8 w-8 items-center justify-center rounded-full bg-foreground text-background transition-transform duration-150 hover:scale-105 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                  <Square className="h-3 w-3 fill-current" />
                </button>
                : <button type="button" aria-label={working ? t("ide_threads.queue_message") : t("ide_threads.send_message")} title={working ? t("ide_threads.queue_title") : t("agent_chat.send")}
                  data-testid="thread-send" disabled={!canSend} onClick={() => void submit()}
                  className="flex h-8 w-8 items-center justify-center rounded-full bg-accent text-accent-foreground shadow-[0_1px_2px_rgb(var(--accent-rgb)/0.3)] transition-[opacity,transform] duration-150 hover:scale-105 hover:opacity-95 disabled:opacity-40 disabled:hover:scale-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                  {starting || busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
                </button>}
            </div>
          </>
        )}
      </div>
      </div>
    </div>
    {strip}
    {menu}
  </div>;
}
