/** Explicit navigation or selection needs older rows immediately. */
export function completeChatHistory(root: ParentNode = document): void {
  for (const column of root.querySelectorAll("[data-history-pending]")) {
    column.dispatchEvent(new Event("complete-chat-history"));
  }
}
