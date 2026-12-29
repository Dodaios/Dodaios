/**
 * A thread as a Markdown file in the person's Downloads folder.
 *
 * The file is built from the thread's whole stored conversation, read from
 * the backend at the click, never from what the window holds at that moment:
 * a thread that is still opening, or one whose socket fell behind, exports
 * the same file as one read to the end. The stored events go through the
 * reducer the thread itself is drawn from, so the file holds what the thread
 * shows, for every coding agent alike. Secrets, home paths, and email
 * addresses are redacted by default unless the caller disables redaction.
 */
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import { loadCapabilities } from "@/hooks/useCapabilities";
import { fill, translate } from "@/i18n";
import { fetchAgentChatSession, type AgentChatEvent } from "@/lib/agentChatApi";
import { mimeFor, saveOrDownload } from "@/lib/clipboard";
import { conversationMarkdown, conversationMessages, markdownFilename } from "@/lib/conversationMarkdown";
import { useRecalledMessages, withoutRecalled } from "./recalledMessages";
import { redactShareText, type RedactionCounts } from "./shareRunSummary";

export interface ThreadExport {
  filename: string;
  /** Where the desktop app wrote the file; null when the browser took the download. */
  savedPath: string | null;
  /** Whether secrets, home paths, and emails were redacted. */
  redacted: boolean;
  /** Counts of items redacted (zero when redaction was disabled). */
  redaction: RedactionCounts;
}

export interface BuiltThreadMarkdown {
  filename: string;
  text: string;
  rawText: string;
  redacted: boolean;
  redaction: RedactionCounts;
  detectedSensitive: RedactionCounts;
}

/**
 * Format a thread's events as Markdown, with privacy redaction ON by default.
 */
export function formatThreadMarkdown(input: {
  sessionId: string;
  title: string;
  agentLabel: string;
  events: readonly AgentChatEvent[];
  /** Redact secrets, home paths, and email addresses (defaults to true). */
  redact?: boolean;
}): BuiltThreadMarkdown {
  const redact = input.redact ?? true;
  const timeline = reduceEvents(EMPTY_TIMELINE, [...input.events]);
  // A message the person took back is hidden in the thread, and stays out here.
  const items = withoutRecalled(timeline.items, useRecalledMessages.getState().bySession[input.sessionId]);
  const rawText = conversationMarkdown({
    title: input.title,
    messages: conversationMessages(items),
    labels: {
      person: translate("ide_threads.export.you"),
      agent: input.agentLabel || translate("ide_threads.export.agent"),
      attached: (files) => fill(translate("ide_threads.export.attached"), { files }),
    },
  });
  const redactedResult = redactShareText(rawText);
  const safeTitle = redact ? redactShareText(input.title).text : input.title;
  const filename = markdownFilename(safeTitle, translate("ide_threads.export.file_fallback"));
  return {
    filename,
    text: redact ? redactedResult.text : rawText,
    rawText,
    redacted: redact,
    redaction: redact ? redactedResult.counts : { secrets: 0, paths: 0, emails: 0, total: 0 },
    detectedSensitive: redactedResult.counts,
  };
}

/**
 * Save the thread as `<title>.md`. Rejects when the conversation cannot be
 * read or the desktop app cannot write the file; nothing is saved then.
 */
export async function exportThreadMarkdown(input: {
  sessionId: string;
  /** The thread's name as its header shows it. */
  title: string;
  /** What the thread's agent is called ("Claude Code"); a plain word when unknown. */
  agentLabel: string;
  /** Redact secrets, home paths, and email addresses before saving (defaults to true). */
  redact?: boolean;
}): Promise<ThreadExport> {
  // No `tail`: every stored event, however long the thread is.
  const { events } = await fetchAgentChatSession(input.sessionId);
  const built = formatThreadMarkdown({
    sessionId: input.sessionId,
    title: input.title,
    agentLabel: input.agentLabel,
    events,
    redact: input.redact,
  });
  // The desktop window drops a browser download without a word, so where the
  // backend writes the file it is the only way, and its failure is reported.
  const native = await loadCapabilities().then((caps) => caps.native_file_actions, () => false);
  const savedPath = await saveOrDownload({
    filename: built.filename,
    text: built.text,
    mime: mimeFor("markdown"),
    native,
    strict: true,
  });
  return {
    filename: built.filename,
    savedPath,
    redacted: built.redacted,
    redaction: built.redaction,
  };
}
