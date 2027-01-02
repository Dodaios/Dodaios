import { useEffect, useState } from "react";
import { Code2 } from "lucide-react";
import { AgentMark } from "@/components/agentic/AgentMark";
import { useStatusLightStore, type StatusRow } from "@/components/layout/statusLightStore";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { fetchThreadLink, type ThreadLinkInfo, type ThreadLinkState } from "@/lib/threadLinkApi";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { openCodingThread } from "./openCodingThread";
import { useThreadChatStore } from "./threadModel";

/** Live status rendered inside an inline `thread:<id>` coding-agent chip. */
export type CodingThreadChipStatus = ThreadLinkState;

const STATUS_LABEL_KEY: Record<CodingThreadChipStatus, string> = {
  starting: "ide_threads.agent_link.status_starting",
  busy: "ide_threads.agent_link.status_busy",
  idle: "ide_threads.agent_link.status_idle",
  needs_input: "ide_threads.agent_link.status_needs_input",
  needs_attention: "ide_threads.agent_link.status_needs_attention",
};

/** Normalize raw backend/store state labels into the chip's five canonical states. */
export function normalizeThreadChipStatus(raw: string | null | undefined): CodingThreadChipStatus | null {
  switch ((raw ?? "").trim().toLowerCase()) {
    case "starting":
    case "pending":
      return "starting";
    case "busy":
    case "working":
    case "running":
      return "busy";
    case "needs_input":
    case "waiting":
    case "question":
    case "approval":
      return "needs_input";
    case "needs_attention":
    case "failed":
    case "error":
    case "stopped":
    case "cancelled":
    case "exited":
      return "needs_attention";
    case "idle":
    case "done":
    case "empty":
      return "idle";
    default:
      return null;
  }
}

/** Derive the chip's live status from a coding-thread session row. */
export function statusFromThreadSession(
  session: Pick<
    AgentChatSession,
    "running" | "pending_questions" | "pending_approvals" | "needs" | "outcome" | "message_count" | "title_pending"
  >,
): CodingThreadChipStatus {
  if (
    (session.pending_questions && session.pending_questions.length > 0) ||
    (session.pending_approvals && session.pending_approvals.length > 0) ||
    session.needs === "question" ||
    session.needs === "plan" ||
    session.needs === "credential" ||
    session.needs === "reply"
  ) {
    return "needs_input";
  }
  if (session.running) {
    return session.message_count === 0 || (session.message_count <= 1 && session.title_pending === true)
      ? "starting"
      : "busy";
  }
  if (session.needs === "failed" || session.outcome === "error" || session.outcome === "cancelled") {
    return "needs_attention";
  }
  return "idle";
}

/**
 * Resolve a thread chip's live status from the freshest available source:
 * 1. The live coding-thread session in `useThreadChatStore` (kept fresh by the sidebar & WS).
 * 2. The global `useStatusLightStore` (updated on `AgentAttentionChanged` pushes).
 * 3. The resolved `ThreadLinkInfo` snapshot from `GET /thread-links/{ref}`.
 */
export function resolveCodingThreadChipStatus({
  session,
  statusLightState,
  info,
}: {
  session?: AgentChatSession | null;
  statusLightState?: string | null;
  info?: ThreadLinkInfo | null;
}): CodingThreadChipStatus | null {
  if (session) return statusFromThreadSession(session);
  const fromLight = normalizeThreadChipStatus(statusLightState);
  if (fromLight) return fromLight;
  if (info && info.found) {
    const fromInfo = normalizeThreadChipStatus(info.state);
    if (fromInfo) return fromInfo;
    if (
      (info.pending_questions && info.pending_questions.length > 0) ||
      (info.pending_approvals && info.pending_approvals.length > 0) ||
      info.needs === "question" ||
      info.needs === "plan" ||
      info.needs === "credential" ||
      info.needs === "reply"
    ) {
      return "needs_input";
    }
    if (info.running) return "busy";
    if (info.needs === "failed" || info.outcome === "error" || info.outcome === "cancelled") {
      return "needs_attention";
    }
    return "idle";
  }
  return null;
}

function ThreadChipStatusDot({ status, label }: { status: CodingThreadChipStatus; label: string }) {
  if (status === "busy" || status === "starting") {
    return (
      <span
        role="img"
        aria-label={label}
        title={label}
        data-testid="coding-agent-link-status"
        data-status={status}
        className="relative inline-flex h-2 w-2 shrink-0 items-center justify-center"
      >
        <span
          aria-hidden
          className="absolute inline-flex h-full w-full animate-ping rounded-full bg-accent/75 motion-reduce:animate-none"
        />
        <span aria-hidden className="relative inline-flex h-1.5 w-1.5 rounded-full bg-accent" />
      </span>
    );
  }
  const tone =
    status === "idle"
      ? "bg-success"
      : status === "needs_input"
        ? "bg-warning animate-pulse motion-reduce:animate-none"
        : "bg-destructive";
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      data-testid="coding-agent-link-status"
      data-status={status}
      className={cn("inline-flex h-2 w-2 shrink-0 rounded-full", tone)}
    />
  );
}

/** How long a thread's title and agent are taken as read before asking again. */
const FRESH_MS = 30_000;

interface Entry {
  info?: ThreadLinkInfo;
  at: number;
  pending?: Promise<ThreadLinkInfo>;
}

const entries = new Map<string, Entry>();

/** Read one thread link, sharing the request between every chip that shows it. */
function readThreadLink(ref: string): Promise<ThreadLinkInfo> {
  const entry = entries.get(ref) ?? { at: 0 };
  if (entry.pending) return entry.pending;
  if (entry.info && Date.now() - entry.at < FRESH_MS) return Promise.resolve(entry.info);
  const pending = fetchThreadLink(ref)
    .then((info) => {
      entries.set(ref, { info, at: Date.now() });
      return info;
    })
    .catch((error: unknown) => {
      // Keep what was known: a failed refresh must not turn a link into text.
      entries.set(ref, { info: entry.info, at: 0 });
      throw error;
    });
  entries.set(ref, { ...entry, pending });
  return pending;
}

export function resetThreadLinksForTests(): void {
  entries.clear();
}

/** Link words that only repeat an address: a code (`#3f9a2c`), a session id or `thread:…`. */
export function onlyAnAddress(words: string): boolean {
  const text = words.trim();
  return !text || /^#?[0-9a-f]{4,64}$/i.test(text) || /^thread:/i.test(text);
}

/**
 * A coding agent named in a chat answer, with the coding agent's logo and live
 * status indicator behind the words. A click opens the thread in the Agentic
 * IDE; resting the pointer on it names the thread, its current state and the
 * access mode it runs in.
 *
 * `threadRef` is the thread's session id or its code. `words` are what the
 * answer wrote inside its sentence ("A [Claude Code agent](thread:…) is on
 * it"): they stay as written, so the link reads as part of the sentence.
 * Without words of its own (a bare code, or the link the chat adds under an
 * answer that did not link the agent) it shows the thread's current title,
 * and `label` until that is known. A thread that no longer exists leaves
 * plain text. A link whose words are only the code ("#bddece", see
 * `linkBareThreadCodes`) stays plain text until the thread is found: such a
 * code may name no thread at all.
 */
export function CodingAgentLink({ threadRef, label, words = "" }: { threadRef: string; label: string; words?: string }) {
  const t = useT();
  const [info, setInfo] = useState<ThreadLinkInfo | undefined>(() => entries.get(threadRef)?.info);
  useEffect(() => {
    let live = true;
    setInfo(entries.get(threadRef)?.info);
    readThreadLink(threadRef).then((next) => { if (live) setInfo(next); }).catch(() => undefined);
    return () => { live = false; };
  }, [threadRef]);

  const normalizedRef = threadRef.trim().toLowerCase().replace(/^#/, "");
  const resolvedId = info?.session_id ?? "";

  const liveSession = useThreadChatStore((state) => {
    const matches = (row: AgentChatSession | null | undefined): boolean => {
      if (!row) return false;
      if (resolvedId && row.session_id === resolvedId) return true;
      if (row.session_id === threadRef || row.session_id.toLowerCase() === normalizedRef) return true;
      if (row.code && row.code.toLowerCase() === normalizedRef) return true;
      return false;
    };
    return state.sessions.find(matches) ?? (matches(state.activeSession) ? state.activeSession : undefined);
  });

  const statusLightState = useStatusLightStore((state) => {
    const light = state.light;
    if (!light) return null;
    const matches = (row: StatusRow): boolean => {
      const sid = row.link?.session_id;
      if (sid && ((resolvedId && sid === resolvedId) || sid === threadRef || sid.toLowerCase() === normalizedRef)) return true;
      if (resolvedId && (row.id === resolvedId || row.id === `thread:${resolvedId}`)) return true;
      if (row.id === threadRef || row.id === `thread:${threadRef}`) return true;
      return false;
    };
    const need = light.needs_you.find(matches);
    if (need) return need.state;
    const run = light.running.find(matches);
    if (run) return run.state;
    return null;
  });

  if (info && !info.found) return <span data-testid="coding-agent-link-gone">{words || label}</span>;
  if (!info && !liveSession && label.trim().toLowerCase() === `#${threadRef}`) {
    return <span data-testid="coding-agent-link-pending">{label}</span>;
  }
  const title = info?.title || liveSession?.cli_title?.trim() || liveSession?.title?.trim() || label || t("ide_threads.new_thread");
  const shown = onlyAnAddress(words) ? title : words.trim();
  const status = resolveCodingThreadChipStatus({ session: liveSession, statusLightState, info });
  const statusLabel = status ? t(STATUS_LABEL_KEY[status]) : null;
  const open = () => {
    const targetId = info?.session_id || liveSession?.session_id;
    if (targetId) { openCodingThread(targetId); return; }
    // Clicked before the answer came: a code still has to become a session id.
    void readThreadLink(threadRef).then((next) => { if (next.session_id) openCodingThread(next.session_id); }).catch(() => undefined);
  };
  const baseHint = fill(t("ide_threads.agent_link.open"), { thread: title, agent: info?.agent_label || t("ide_threads.agent_link.agent") });
  const access = info?.access ? `${t("agent_chat.pick_permission")}: ${info.access}` : "";
  const hint = [baseHint, statusLabel, access].filter(Boolean).join(" · ");
  return <button type="button" onClick={open} title={hint} aria-label={hint} data-testid="coding-agent-link"
    data-thread-status={status ?? undefined}
    className={cn(
      // A tint of the text colour, not a surface token: the link sits on a
      // message bubble in one place and on the page in another. No outer
      // horizontal margin so wrapped chips stay flush with the left text edge.
      "inline-flex max-w-[min(100%,24rem)] items-center gap-1.5 rounded-md border border-foreground/15 bg-foreground/[0.06] px-1.5 py-px align-baseline text-[0.94em] font-medium leading-snug text-foreground transition-colors",
      "hover:border-foreground/30 hover:bg-foreground/[0.12] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
    )}>
    <span className="min-w-0 truncate">{shown}</span>
    {info?.agent
      ? <AgentMark agent={info.agent} label={info.agent_label || info.agent} variant="plain" size="sm" className="shrink-0" />
      : info?.provider
        ? <ProviderLogo providerId={info.provider} label={info.agent_label || info.provider} size="sm" className="shrink-0" />
        : <Code2 aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
    {status && statusLabel ? <ThreadChipStatusDot status={status} label={statusLabel} /> : null}
  </button>;
}
