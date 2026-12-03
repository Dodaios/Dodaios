/**
 * A thread as a Markdown file in the person's Downloads folder.
 *
 * The file is built from the thread's whole stored conversation, read from
 * the backend at the click, never from what the window holds at that moment:
 * a thread that is still opening, or one whose socket fell behind, exports
 * the same file as one read to the end. The stored events go through the
 * reducer the thread itself is drawn from, so the file holds what the thread
 * shows, for every coding agent alike.
 */
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import { loadCapabilities } from "@/hooks/useCapabilities";
import { fill, translate } from "@/i18n";
import { fetchAgentChatSession } from "@/lib/agentChatApi";
import { mimeFor, saveOrDownload } from "@/lib/clipboard";
import { conversationMarkdown, conversationMessages, markdownFilename } from "@/lib/conversationMarkdown";
import { useRecalledMessages, withoutRecalled } from "./recalledMessages";

export interface ThreadExport {
  filename: string;
  /** Where the desktop app wrote the file; null when the browser took the download. */
  savedPath: string | null;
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
}): Promise<ThreadExport> {
  const { sessionId, title } = input;
  // No `tail`: every stored event, however long the thread is.
  const { events } = await fetchAgentChatSession(sessionId);
  const timeline = reduceEvents(EMPTY_TIMELINE, events);
  // A message the person took back is hidden in the thread, and stays out here.
  const items = withoutRecalled(timeline.items, useRecalledMessages.getState().bySession[sessionId]);
  const text = conversationMarkdown({
    title,
    messages: conversationMessages(items),
    labels: {
      person: translate("ide_threads.export.you"),
      agent: input.agentLabel || translate("ide_threads.export.agent"),
      attached: (files) => fill(translate("ide_threads.export.attached"), { files }),
    },
  });
  const filename = markdownFilename(title, translate("ide_threads.export.file_fallback"));
  // The desktop window drops a browser download without a word, so where the
  // backend writes the file it is the only way, and its failure is reported.
  const native = await loadCapabilities().then((caps) => caps.native_file_actions, () => false);
  const savedPath = await saveOrDownload({ filename, text, mime: mimeFor("markdown"), native, strict: true });
  return { filename, savedPath };
}
