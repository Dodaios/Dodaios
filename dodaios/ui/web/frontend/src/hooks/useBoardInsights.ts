import { useQuery } from "@tanstack/react-query";

import type { BoardCategories } from "@/hooks/useBoard";

// ----------------------------------------------------------------------
// Types (mirror the InsightsResponse schema in dodaios/ui/web/board_routes.py)
// ----------------------------------------------------------------------

export interface InsightsDay {
  date: string; // local YYYY-MM-DD
  dictations: number;
  dictation_words: number;
  voice_sessions: number;
  voice_words: number;
  chat_messages: number;
  agent_sessions: number;
  agent_turns: number;
}

export interface InsightsAgent {
  agent: string;
  sessions: number;
  sessions_30d: number;
  turns: number;
  turns_30d: number;
  tokens: number;
  last_ms: number;
}

export interface InsightsChatProvider {
  provider: string;
  sessions: number;
  messages: number;
  jarvis_sessions: number;
}

export interface InsightsRecord {
  date: string;
  value: number;
}

export interface BoardInsights {
  generated_at: string;
  reference: { typing_wpm: number; novel_words: number };
  dictation: { available: boolean; words: number; dictations: number; seconds: number };
  voice: {
    available: boolean;
    sessions: number;
    turns: number;
    user_words: number;
    jarvis_words: number;
    /** Time voice sessions were OPEN (wake to hang-up), not time spent speaking. */
    seconds: number;
  };
  chats: {
    available: boolean;
    sessions: number;
    messages: number;
    providers: InsightsChatProvider[];
  };
  agents: {
    available: boolean;
    sessions: number;
    turns: number;
    tokens: number;
    items: InsightsAgent[];
  };
  days: InsightsDay[];
  /** 7 rows, Monday first, x 24 local hours. */
  punch_card: number[][];
  trend: { words_30d: number; words_prev_30d: number };
  streak: {
    current_days: number;
    longest_days: number;
    active_days: number;
    first_day: string | null;
  };
  records: {
    best_words_day: InsightsRecord | null;
    best_agent_day: InsightsRecord | null;
  };
  categories: BoardCategories;
}

const INSIGHTS_CACHE_KEY = "dodaios.board.insights.v1";

function readCachedInsights(): BoardInsights | undefined {
  try {
    const raw = window.localStorage.getItem(INSIGHTS_CACHE_KEY);
    if (!raw) return undefined;
    const parsed = JSON.parse(raw) as Partial<BoardInsights> | null;
    if (!parsed || !Array.isArray(parsed.days) || !parsed.agents || !parsed.streak) {
      return undefined;
    }
    return parsed as BoardInsights;
  } catch {
    return undefined;
  }
}

function writeCachedInsights(data: BoardInsights): void {
  try {
    window.localStorage.setItem(INSIGHTS_CACHE_KEY, JSON.stringify(data));
  } catch {
    // Ignore storage quota / private-mode errors; network remains the source of truth.
  }
}

async function fetchInsights(): Promise<BoardInsights> {
  const res = await fetch("/api/board/insights");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data: BoardInsights = await res.json();
  writeCachedInsights(data);
  return data;
}

export const boardInsightsQuery = {
  queryKey: ["board", "insights"] as const,
  queryFn: fetchInsights,
  // Show the last known picture on frame 0 and silently revalidate in the
  // background so opening Profile never stalls on skeletons.
  initialData: readCachedInsights,
  initialDataUpdatedAt: 0,
  // The backend reuses one picture for 30 s; polling faster only re-reads it.
  refetchInterval: 30_000,
  staleTime: 15_000,
};

export function useBoardInsights() {
  return useQuery(boardInsightsQuery);
}
