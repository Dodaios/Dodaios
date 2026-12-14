import { useLayoutEffect, useRef, useState } from "react";

import { useThreadChatStore } from "@/components/agentic/threads/threadModel";
import type { AgentChatSession } from "@/lib/agentChatApi";

function isThread(row: AgentChatSession): boolean {
  return (row.surface === undefined || row.surface === "agent") &&
    typeof row.session_id === "string" && row.session_id.length > 0;
}

async function threadDigest(id: string): Promise<string | null> {
  try {
    const data = new TextEncoder().encode(`canopy/thread/${id}`);
    const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  } catch {
    // A WebView without working Web Crypto cannot safely offer a thread link.
    return null;
  }
}

/** Match only loaded coding threads. No session data travels back to the frame. */
export function useCanopyDesk(origin: string | null, url: string | null) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [resolve, setResolve] = useState<(() => string | null) | null>(null);

  useLayoutEffect(() => {
    const element = frame.current;
    const source = element?.contentWindow;
    setResolve(null);
    if (!origin || !url || !element || !source || !globalThis.crypto?.subtle) return;

    // Keep hashes local to this one iframe and discard evicted sessions.
    const hashes = new Map<string, Promise<string | null>>();
    let selected: string | null = null;
    let revision = 0;
    const connected = () => element.isConnected && element === frame.current &&
      element.contentWindow === source && element.src === url;

    const refresh = () => {
      const current = ++revision;
      const digest = selected;
      setResolve(null);
      if (!digest || !connected()) {
        hashes.clear();
        return;
      }

      const sessions = useThreadChatStore.getState().sessions;
      const ids = new Set(sessions.filter(isThread).map((row) => row.session_id));
      for (const id of hashes.keys()) if (!ids.has(id)) hashes.delete(id);
      const candidates = Array.from(ids, async (id) => {
        if (!hashes.has(id)) hashes.set(id, threadDigest(id));
        return (await hashes.get(id)) === digest ? id : null;
      });
      void Promise.all(candidates).then((matches) => {
        if (revision !== current || !connected()) return;
        const found = matches.filter((id): id is string => id !== null);
        if (found.length !== 1) return;
        const [id] = found;
        // Check again on the actual click. A store update, frame reload or
        // selection change can precede React replacing the previous button.
        setResolve(() => () => {
          if (revision !== current || !connected()) return null;
          return useThreadChatStore.getState().sessions.some((row) => isThread(row) && row.session_id === id)
            ? id : null;
        });
      });
    };

    const reset = () => {
      selected = null;
      refresh();
    };
    const receive = (event: MessageEvent) => {
      if (event.origin !== origin || event.source !== source || !connected()) return;
      const data = event.data;
      if (!data || typeof data !== "object" || Array.isArray(data) || data.type !== "canopy:desk") return;
      const digest = data.digest;
      if (digest !== null && (typeof digest !== "string" || !/^[0-9a-f]{64}$/.test(digest))) return;
      if (digest === selected) return;
      selected = digest;
      refresh();
    };
    const unsubscribe = useThreadChatStore.subscribe((next, prev) => {
      if (!selected || next.sessions === prev.sessions) return;
      // Streaming title and progress changes should not steal button focus.
      if (next.sessions.length !== prev.sessions.length || next.sessions.some((row, i) =>
        row.session_id !== prev.sessions[i].session_id || row.surface !== prev.sessions[i].surface
      )) refresh();
    });
    window.addEventListener("message", receive);
    element.addEventListener("load", reset);
    return () => {
      ++revision;
      hashes.clear();
      unsubscribe();
      window.removeEventListener("message", receive);
      element.removeEventListener("load", reset);
    };
  }, [origin, url]);

  return { frame, resolve };
}
