import { linksToFileMentions } from "./fileMentions";
import { linksToPullRequestMentions } from "./prMentions";
import { linksToMentions } from "./threadMentions";
import { useThreadChatStore } from "./threadModel";

/** The chat provider of a thread the sidebar lists, for a mention's logo. */
function providerOfThread(sessionId: string): string {
  return useThreadChatStore.getState().sessions.find((row) => row.session_id === sessionId)?.provider ?? "";
}

/** A sent message as the box shows it: its thread, file and PR links stand as inline mentions again. */
export function asDraft(sent: string) {
  const threads = linksToMentions(sent, providerOfThread);
  const files = linksToFileMentions(threads.text);
  const prs = linksToPullRequestMentions(files.text);
  return { text: prs.text, mentions: threads.mentions, files: files.files, prs: prs.prs };
}
