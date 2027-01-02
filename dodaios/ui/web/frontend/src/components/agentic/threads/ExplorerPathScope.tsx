import { useCallback, type ReactNode } from "react";
import { ChatPathOpener } from "@/components/agentchat/chatPaths";
import { openChatPathInExplorer } from "./openChatPathInExplorer";

/**
 * For a chat with no thread beside it: a file or folder an answer names opens
 * in the coding view's Explorer instead of leaving the app, resolved against
 * the chat's working folder.
 */
export function ExplorerPathScope({ cwd, children }: { cwd: string; children: ReactNode }) {
  const open = useCallback((path: string) => {
    void openChatPathInExplorer(path, cwd);
  }, [cwd]);
  return <ChatPathOpener.Provider value={open}>{children}</ChatPathOpener.Provider>;
}
